package com.xinwei.kurumistock.marketdata;

import lombok.extern.slf4j.Slf4j;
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
 * {@code app.marketdata.replay.enabled=true} 时，随应用启动回放逐笔文件，写入 market_tick。
 * <p>
 * 三个线程：回放线程读文件、按时间节奏推进队列；{@link TickIngestor} 的写入线程批量写库；
 * 一个定时线程做分区维护和吞吐日志。应用关闭时先停回放，再把队列里剩下的写完。
 * 没有用 {@code @Scheduled}：应用没有开启 {@code @EnableScheduling}，也不应该为了这里把它打开。
 */
@Slf4j
@Component
@ConditionalOnProperty(name = "app.marketdata.replay.enabled", havingValue = "true")
public class MarketDataReplayRunner implements SmartLifecycle {

    static final String SOURCE = "replay";

    private final MarketDataProperties.Replay replay;
    private final MarketDataProperties.Ingest ingest;
    private final TickWriter writer;
    private final TickPartitionMaintenance maintenance;
    private final TickReplayer.Progress progress = new TickReplayer.Progress();

    private volatile boolean running;
    private volatile boolean stopRequested;
    private TickIngestor ingestor;
    private Thread replayThread;
    private ScheduledExecutorService scheduler;
    private boolean ingestClosed;
    private long lastReceived;
    private long lastStatsNanos;

    public MarketDataReplayRunner(MarketDataProperties properties, TickWriter writer, TickPartitionMaintenance maintenance) {
        this.replay = properties.replay();
        this.ingest = properties.ingest();
        this.writer = writer;
        this.maintenance = maintenance;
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
        maintenance.run(ingest.retentionDays());
        ingestor = new TickIngestor(writer, SOURCE, ingest.batchSize(), ingest.flushInterval(), ingest.queueCapacity()).start();

        scheduler = Executors.newSingleThreadScheduledExecutor(Thread.ofPlatform().name("tick-maintenance").daemon().factory());
        long maintenanceMs = ingest.maintenanceInterval().toMillis();
        scheduler.scheduleWithFixedDelay(this::maintain, maintenanceMs, maintenanceMs, TimeUnit.MILLISECONDS);
        long statsMs = ingest.statsInterval().toMillis();
        lastStatsNanos = System.nanoTime();
        scheduler.scheduleAtFixedRate(this::logPeriodicStats, statsMs, statsMs, TimeUnit.MILLISECONDS);

        log.info("开始回放 {}：speed={}，loop={}，batchSize={}，retentionDays={}",
                file, replay.speed(), replay.loop(), ingest.batchSize(), ingest.retentionDays());
        replayThread = Thread.ofPlatform().name("tick-replay").start(this::runReplay);
        running = true;
    }

    private void runReplay() {
        try {
            TickReplayer.systemDefault().replay(replay.file(), replay.speed(), replay.loop(), ingestor,
                    () -> stopRequested, progress);
            if (!stopRequested) {
                log.info("回放文件播完：{} 笔，{} 轮", progress.emitted(), progress.rounds());
                closeIngest();
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch (Exception e) {
            log.error("回放失败，已停止：{}", e.getMessage(), e);
            closeIngest();
        }
    }

    @Override
    public void stop() {
        stopRequested = true;
        try {
            replayThread.join(Duration.ofSeconds(5));
            if (replayThread.isAlive()) {
                replayThread.interrupt(); // 卡在队列满的 put 上
                replayThread.join(Duration.ofSeconds(5));
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        closeIngest();
        running = false;
    }

    private synchronized void closeIngest() {
        if (ingestClosed) {
            return;
        }
        ingestClosed = true;
        try {
            ingestor.close(Duration.ofSeconds(30));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        scheduler.shutdownNow();
        logStats();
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
        if (!ingestClosed) { // 关闭时 closeIngest 已经打过最后一条
            logStats();
        }
    }

    private synchronized void logStats() {
        TickIngestor.Stats s = ingestor.stats();
        long now = System.nanoTime();
        double seconds = Math.max((now - lastStatsNanos) / 1e9, 1e-3);
        long rate = Math.round((s.received() - lastReceived) / seconds);
        lastReceived = s.received();
        lastStatsNanos = now;
        log.info("行情回放：已读 {} 笔，已写 {} 笔（新增 {}，重复 {}），{} 笔/秒，队列 {}，落后 {} ms，失败 {} 次，丢弃 {} 笔",
                progress.emitted(), s.received(), s.inserted(), s.duplicates(), rate, s.queued(),
                progress.lag().toMillis(), s.failures(), s.dropped());
    }
}
