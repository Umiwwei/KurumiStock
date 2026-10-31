package com.xinwei.kurumistock.marketdata;

import lombok.extern.slf4j.Slf4j;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

/**
 * 数据源和 {@link TickWriter} 之间的有界队列，加上一个写入线程。
 * <p>
 * 攒够 batchSize 笔，或者距本批第一笔超过 flushInterval，就写一批。队列满时 {@link #accept} 阻塞，
 * 背压传回数据源。写入失败时退避重试同一批（写入是幂等的），数据库恢复后接着写；
 * 只有在关闭过程中才放弃重试，并在日志里记下丢掉的笔数。
 */
@Slf4j
public final class TickIngestor implements TickReplayer.TickSink, AutoCloseable {

    private static final Duration MAX_BACKOFF = Duration.ofSeconds(30);

    private final TickWriter writer;
    private final String source;
    private final int batchSize;
    private final Duration flushInterval;
    private final BlockingQueue<Tick> queue;
    private final Thread thread;
    private volatile boolean closing;

    private final AtomicLong received = new AtomicLong();
    private final AtomicLong inserted = new AtomicLong();
    private final AtomicLong batches = new AtomicLong();
    private final AtomicLong failures = new AtomicLong();
    private final AtomicLong dropped = new AtomicLong();

    public TickIngestor(TickWriter writer, String source, int batchSize, Duration flushInterval, int queueCapacity) {
        if (batchSize <= 0 || queueCapacity <= 0 || flushInterval.isNegative() || flushInterval.isZero()) {
            throw new IllegalArgumentException("batchSize、queueCapacity、flushInterval 必须为正");
        }
        this.writer = writer;
        this.source = source;
        this.batchSize = batchSize;
        this.flushInterval = flushInterval;
        this.queue = new ArrayBlockingQueue<>(queueCapacity);
        this.thread = Thread.ofPlatform().name("tick-writer-" + source).daemon().unstarted(this::run);
    }

    public TickIngestor start() {
        thread.start();
        return this;
    }

    @Override
    public void accept(Tick tick) throws InterruptedException {
        if (closing) {
            throw new IllegalStateException("TickIngestor 已关闭");
        }
        queue.put(tick);
    }

    /** 不再接收新数据，写完队列里剩下的再返回；超时后放弃剩下的。 */
    public void close(Duration timeout) throws InterruptedException {
        closing = true;
        thread.join(timeout);
        if (thread.isAlive()) {
            thread.interrupt();
            thread.join(Duration.ofSeconds(5));
        }
        int left = queue.size();
        if (left > 0) {
            dropped.addAndGet(left);
            queue.clear();
        }
        if (dropped.get() > 0) {
            log.warn("行情写入线程已关闭，{} 笔未写入", dropped.get());
        }
    }

    @Override
    public void close() throws InterruptedException {
        close(Duration.ofSeconds(30));
    }

    public Stats stats() {
        return new Stats(received.get(), inserted.get(), batches.get(), failures.get(), dropped.get(), queue.size());
    }

    /** received：已写入数据库的笔数（含重复）；inserted：其中新写入的；queued：还在队列里的。 */
    public record Stats(long received, long inserted, long batches, long failures, long dropped, int queued) {
        public long duplicates() {
            return received - inserted;
        }
    }

    private void run() {
        List<Tick> batch = new ArrayList<>(batchSize);
        try {
            while (true) {
                Tick first = queue.poll(flushInterval.toNanos(), TimeUnit.NANOSECONDS);
                if (first == null) {
                    if (closing && queue.isEmpty()) {
                        return;
                    }
                    continue;
                }
                batch.add(first);
                fill(batch);
                if (!writeWithRetry(batch)) {
                    return;
                }
                batch.clear();
            }
        } catch (InterruptedException e) {
            dropped.addAndGet(batch.size());
            Thread.currentThread().interrupt();
        }
    }

    /** 在 flushInterval 内尽量攒满一批。 */
    private void fill(List<Tick> batch) throws InterruptedException {
        long deadline = System.nanoTime() + flushInterval.toNanos();
        while (batch.size() < batchSize) {
            if (queue.drainTo(batch, batchSize - batch.size()) > 0) {
                continue;
            }
            long remaining = deadline - System.nanoTime();
            if (remaining <= 0 || closing) {
                return;
            }
            Tick tick = queue.poll(remaining, TimeUnit.NANOSECONDS);
            if (tick == null) {
                return;
            }
            batch.add(tick);
        }
    }

    /** 写成功返回 true；关闭过程中仍然失败则放弃这一批，返回 false。 */
    private boolean writeWithRetry(List<Tick> batch) throws InterruptedException {
        Duration backoff = Duration.ofMillis(200);
        while (true) {
            try {
                TickWriter.Result result = writer.write(batch, source);
                received.addAndGet(result.received());
                inserted.addAndGet(result.inserted());
                batches.incrementAndGet();
                return true;
            } catch (RuntimeException e) {
                failures.incrementAndGet();
                if (closing) {
                    dropped.addAndGet(batch.size());
                    log.error("关闭过程中写入失败，放弃 {} 笔：{}", batch.size(), e.getMessage());
                    return false;
                }
                log.warn("写入 {} 笔失败，{} 后重试：{}", batch.size(), backoff, e.getMessage());
                Thread.sleep(backoff);
                backoff = backoff.multipliedBy(2).compareTo(MAX_BACKOFF) > 0 ? MAX_BACKOFF : backoff.multipliedBy(2);
            }
        }
    }
}
