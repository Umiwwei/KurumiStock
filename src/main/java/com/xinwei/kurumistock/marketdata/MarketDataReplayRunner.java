package com.xinwei.kurumistock.marketdata;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.marketdata.kafka.KafkaTickPublisher;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.SmartLifecycle;
import org.springframework.stereotype.Component;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * {@code app.marketdata.replay.enabled=true} 时，随应用启动回放逐笔文件，按 {@code app.marketdata.replay.mode}
 * 写入 market_tick（write）或发到 Kafka 的 market.tick.v1（publish，ADR 0021）。
 * <p>
 * write 模式下三个线程：回放线程读文件、按时间节奏推进队列；{@link TickIngestor} 的写入线程批量写库；
 * 一个定时线程做分区维护和吞吐日志。应用关闭时先停回放，再把队列里剩下的写完。
 * <p>
 * publish 模式下回放线程直接调 {@link KafkaTickPublisher}，不创建 {@link TickIngestor}、不写库；
 * 分区维护和进度日志保留。关闭时先停回放，再关发布器（把未完成的发送收尾）。
 * 没有用 {@code @Scheduled}：应用没有开启 {@code @EnableScheduling}，也不应该为了这里把它打开。
 * <p>
 * publish 模式下回放线程上开一个 PRODUCER span：{@link KafkaTickPublisher} 的每条消息都注入它的 traceparent，
 * 消费端把整批写库接在同一个 trace 上。一次回放只有一个 span，不随 Tick 笔数增长；write 模式不开 span。
 */
@Slf4j
@Component
@ConditionalOnProperty(name = "app.marketdata.replay.enabled", havingValue = "true")
public class MarketDataReplayRunner implements SmartLifecycle {

    static final String SOURCE = "replay";
    /** publish 模式回放线程上的 PRODUCER span 名。 */
    static final String PUBLISH_SPAN_NAME = "market.tick.publish";

    private final MarketDataProperties.Replay replay;
    private final MarketDataProperties.Ingest ingest;
    private final TickWriter writer;
    private final TickPartitionMaintenance maintenance;
    private final ObjectProvider<KafkaTickPublisher> publisherProvider;
    private final TracePropagation tracePropagation;
    private final TickReplayer.Progress progress = new TickReplayer.Progress();

    private volatile boolean running;
    private volatile boolean stopRequested;
    private TickReplayer.TickSink sink;
    private TickIngestor ingestor;
    private KafkaTickPublisher publisher;
    private Thread replayThread;
    private ScheduledExecutorService scheduler;
    private boolean sinkClosed;
    private long lastReceived;
    private long lastSent;
    private long lastStatsNanos;

    public MarketDataReplayRunner(MarketDataProperties properties, TickWriter writer,
                                  TickPartitionMaintenance maintenance,
                                  ObjectProvider<KafkaTickPublisher> publisherProvider,
                                  TracePropagation tracePropagation) {
        this.replay = properties.replay();
        this.ingest = properties.ingest();
        this.writer = writer;
        this.maintenance = maintenance;
        this.publisherProvider = publisherProvider;
        this.tracePropagation = tracePropagation;
    }

    @Override
    public void start() {
        Path file = replay.file();
        if (file == null || !Files.isReadable(file)) {
            throw new IllegalStateException("app.marketdata.replay.file 未配置或不可读：" + file);
        }
        if (!(replay.speed() >= 0) || Double.isInfinite(replay.speed())) {
            throw new IllegalStateException("app.marketdata.replay.speed 必须是非负有限数：" + replay.speed());
        }
        if (replay.mode() == MarketDataProperties.Replay.Mode.PUBLISH) {
            publisher = publisherProvider.getIfAvailable();
            if (publisher == null) {
                throw new IllegalStateException("app.marketdata.replay.mode=publish 需要 Kafka 生产端："
                        + "请同时打开 app.messaging.kafka.enabled=true 和 app.messaging.kafka.producer-enabled=true");
            }
        }
        maintenance.run(ingest.retentionDays());
        if (publisher != null) {
            sink = publisher;
        } else {
            ingestor = new TickIngestor(writer, SOURCE, ingest.batchSize(), ingest.flushInterval(),
                    ingest.queueCapacity()).start();
            sink = ingestor;
        }

        scheduler = Executors.newSingleThreadScheduledExecutor(Thread.ofPlatform().name("tick-maintenance").daemon().factory());
        long maintenanceMs = ingest.maintenanceInterval().toMillis();
        scheduler.scheduleWithFixedDelay(this::maintain, maintenanceMs, maintenanceMs, TimeUnit.MILLISECONDS);
        long statsMs = ingest.statsInterval().toMillis();
        lastStatsNanos = System.nanoTime();
        scheduler.scheduleAtFixedRate(this::logPeriodicStats, statsMs, statsMs, TimeUnit.MILLISECONDS);

        if (publisher != null) {
            log.info("开始回放 {}：mode=publish，topic={}，speed={}，loop={}",
                    file, publisher.topic(), replay.speed(), replay.loop());
        } else {
            log.info("开始回放 {}：speed={}，loop={}，batchSize={}，retentionDays={}",
                    file, replay.speed(), replay.loop(), ingest.batchSize(), ingest.retentionDays());
        }
        replayThread = Thread.ofPlatform().name("tick-replay").start(this::runReplay);
        running = true;
    }

    private void runReplay() {
        if (publisher == null) {
            replay();
            return;
        }
        // publish 模式下整个回放过程都在一个 PRODUCER span 里，publisher 给每条消息注入同一个 traceparent
        try (TracePropagation.ProducerSpan span = tracePropagation.startProducerSpan(PUBLISH_SPAN_NAME)) {
            span.tag("marketdata.replay.mode", "publish");
            span.tag("marketdata.replay.file", String.valueOf(replay.file()));
            span.tag("marketdata.replay.speed", String.valueOf(replay.speed()));
            replay();
        }
    }

    private void replay() {
        try {
            TickReplayer.systemDefault().replay(replay.file(), replay.speed(), replay.loop(), sink,
                    () -> stopRequested, progress);
            if (!stopRequested) {
                log.info("回放文件播完：{} 笔，{} 轮", progress.emitted(), progress.rounds());
                closeSink();
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch (Exception e) {
            log.error("回放失败，已停止：{}", e.getMessage(), e);
            closeSink();
        }
    }

    @Override
    public void stop() {
        stopRequested = true;
        try {
            replayThread.join(Duration.ofSeconds(5));
            if (replayThread.isAlive()) {
                replayThread.interrupt(); // 卡在队列满的 put（write）或未完成发送的等待（publish）上
                replayThread.join(Duration.ofSeconds(5));
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        closeSink();
        running = false;
    }

    /** 关闭当前模式的数据出口：write 把队列里剩下的写完，publish 把未完成的发送收尾。 */
    private synchronized void closeSink() {
        if (sinkClosed) {
            return;
        }
        sinkClosed = true;
        try {
            if (publisher != null) {
                publisher.close();
            } else {
                try {
                    ingestor.close(Duration.ofSeconds(30));
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            }
        } finally {
            // start() 在创建 scheduler 之前失败时 stop() 也可能被调用，别让 NPE 盖住真正的启动错误
            if (scheduler != null) {
                scheduler.shutdownNow();
            }
            logStats();
        }
    }

    @Override
    public boolean isRunning() {
        return running;
    }

    private void maintain() {
        try {
            int dropped = maintenance.run(ingest.retentionDays());
            if (dropped > 0) {
                log.info("删除了 {} 个过期的 market_tick 分区", dropped);
            }
        } catch (RuntimeException e) {
            log.warn("market_tick 分区维护失败：{}", e.getMessage());
        }
    }

    private synchronized void logPeriodicStats() {
        if (!sinkClosed) { // 关闭时 closeSink 已经打过最后一条
            logStats();
        }
    }

    private synchronized void logStats() {
        long now = System.nanoTime();
        double seconds = Math.max((now - lastStatsNanos) / 1e9, 1e-3);
        if (publisher != null) {
            KafkaTickPublisher.Stats s = publisher.stats();
            long rate = Math.round((s.sent() - lastSent) / seconds);
            lastSent = s.sent();
            lastStatsNanos = now;
            log.info("行情回放（发布）：已读 {} 笔，已发送 {} 笔，失败 {} 次，{} 笔/秒，未确认 {} 笔，落后 {} ms",
                    progress.emitted(), s.sent(), s.failed(), rate, s.pending(), progress.lag().toMillis());
            return;
        }
        TickIngestor.Stats s = ingestor.stats();
        long rate = Math.round((s.received() - lastReceived) / seconds);
        lastReceived = s.received();
        lastStatsNanos = now;
        log.info("行情回放：已读 {} 笔，已写 {} 笔（新增 {}，重复 {}），{} 笔/秒，队列 {}，落后 {} ms，失败 {} 次，丢弃 {} 笔",
                progress.emitted(), s.received(), s.inserted(), s.duplicates(), rate, s.queued(),
                progress.lag().toMillis(), s.failures(), s.dropped());
    }
}
