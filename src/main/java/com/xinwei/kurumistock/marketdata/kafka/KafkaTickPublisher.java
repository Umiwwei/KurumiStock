package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.config.TracePropagation;
import com.xinwei.kurumistock.marketdata.Tick;
import com.xinwei.kurumistock.marketdata.TickReplayer;
import lombok.extern.slf4j.Slf4j;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.SendResult;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentLinkedDeque;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

/**
 * 把回放的成交发到 Kafka 的 {@code market.tick.v1}（ADR 0021），实现 {@link TickReplayer.TickSink}，
 * 由回放线程直接调用。
 * <p>
 * 发送是异步的，未完成的 future 放进有界队列：队列到 {@link #MAX_PENDING_SENDS} 笔时，
 * {@link #accept} 会等最早的一笔发完再继续，把背压传回回放线程。发送失败（或等超时）抛
 * {@link IllegalStateException}，回放随之停下，不会悄悄丢数据。
 * <p>
 * key 是 symbol，同一个 symbol 落在同一个分区，消费端按分区顺序写库。value 见 {@link TickJsonCodec}。
 * <p>
 * 每条消息的 header 里带当前 span 的 W3C {@code traceparent}（没有当前 span 时不写）：publish 模式下回放线程
 * 上有一个 PRODUCER span，所以同一轮回放的所有 Tick 共用一个 trace，消费端接续它写库、打日志。
 */
@Slf4j
public final class KafkaTickPublisher implements TickReplayer.TickSink, AutoCloseable {

    /** 未完成发送的上界；到顶后 {@link #accept} 等最早的一笔，把背压传给回放线程。 */
    static final int MAX_PENDING_SENDS = 4096;

    private final KafkaTemplate<String, String> template;
    private final TracePropagation tracePropagation;
    private final String topic;
    private final Duration sendTimeout;
    private final Duration shutdownTimeout;
    private final ConcurrentLinkedDeque<CompletableFuture<SendResult<String, String>>> pending =
            new ConcurrentLinkedDeque<>();
    /** 未完成发送的条数。ConcurrentLinkedDeque.size() 是 O(n)，逐笔 Tick 的热点里不能用。 */
    private final AtomicInteger pendingCount = new AtomicInteger();
    private final AtomicLong sent = new AtomicLong();
    private final AtomicLong failed = new AtomicLong();
    private final AtomicBoolean closed = new AtomicBoolean();

    public KafkaTickPublisher(KafkaTemplate<String, String> template, TracePropagation tracePropagation, String topic,
                              Duration sendTimeout, Duration shutdownTimeout) {
        if (topic == null || topic.isBlank()) {
            throw new IllegalArgumentException("app.messaging.kafka.topic 不能为空");
        }
        if (sendTimeout == null || sendTimeout.isNegative() || sendTimeout.isZero()) {
            throw new IllegalArgumentException("app.messaging.kafka.send-timeout 必须为正：" + sendTimeout);
        }
        if (shutdownTimeout == null || shutdownTimeout.isNegative() || shutdownTimeout.isZero()) {
            throw new IllegalArgumentException("app.messaging.kafka.shutdown-timeout 必须为正：" + shutdownTimeout);
        }
        this.template = template;
        this.tracePropagation = tracePropagation;
        this.topic = topic;
        this.sendTimeout = sendTimeout;
        this.shutdownTimeout = shutdownTimeout;
    }

    @Override
    public void accept(Tick tick) throws InterruptedException {
        if (closed.get()) {
            throw new IllegalStateException("KafkaTickPublisher 已关闭，不再接收行情");
        }
        if (pendingCount.get() >= MAX_PENDING_SENDS) {
            awaitOldest("未完成发送已达 " + MAX_PENDING_SENDS + " 笔");
        }
        CompletableFuture<SendResult<String, String>> future;
        try {
            future = template.send(record(tick));
        } catch (RuntimeException e) {
            throw new IllegalStateException("发送行情到 Kafka 失败：symbol=" + tick.symbol() + "，" + e.getMessage(), e);
        }
        pending.addLast(future);
        pendingCount.incrementAndGet();
        future.whenComplete((result, error) -> {
            pending.remove(future); // 完成后立刻出队，pending 只统计还没确认的发送
            pendingCount.decrementAndGet();
            if (error == null) {
                sent.incrementAndGet();
            } else {
                failed.incrementAndGet();
            }
        });
    }

    /** 构造一条待发送消息：key 是 symbol，value 是 JSON，当前 span 存在时在 header 里带 traceparent。 */
    ProducerRecord<String, String> record(Tick tick) {
        ProducerRecord<String, String> record = new ProducerRecord<>(topic, tick.symbol(), TickJsonCodec.encode(tick));
        String traceParent = tracePropagation.currentTraceParent();
        if (traceParent != null) {
            record.headers().add(TracePropagation.TRACEPARENT, traceParent.getBytes(StandardCharsets.UTF_8));
        }
        return record;
    }

    /** 等队列里最早的一笔发送完成；失败或超时都让回放停下来。 */
    private void awaitOldest(String when) throws InterruptedException {
        CompletableFuture<SendResult<String, String>> future = pending.pollFirst();
        if (future == null) {
            return;
        }
        try {
            future.get(sendTimeout.toMillis(), TimeUnit.MILLISECONDS);
        } catch (ExecutionException e) {
            throw new IllegalStateException("发送行情到 Kafka 失败（" + when + "）：" + reason(e), e.getCause());
        } catch (TimeoutException e) {
            throw new IllegalStateException("发送行情到 Kafka 超时（" + when + "，等待 " + sendTimeout + "）", e);
        }
    }

    /** 停止接收新行情，等未完成的发送收尾；超过 shutdownTimeout 就不再等，只记日志。 */
    @Override
    public void close() {
        if (!closed.compareAndSet(false, true)) {
            return;
        }
        long deadline = System.nanoTime() + shutdownTimeout.toNanos();
        boolean timedOut = false;
        while (true) {
            CompletableFuture<SendResult<String, String>> future = pending.pollFirst();
            if (future == null) {
                break;
            }
            long remaining = deadline - System.nanoTime();
            if (remaining <= 0) {
                timedOut = true;
                continue;
            }
            try {
                future.get(remaining, TimeUnit.NANOSECONDS);
            } catch (ExecutionException e) {
                log.warn("关闭时 Kafka 发送失败：{}", reason(e));
            } catch (TimeoutException e) {
                timedOut = true;
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                timedOut = true;
                break;
            }
        }
        if (timedOut) {
            log.warn("Kafka 行情发布器关闭超时（{}），仍有发送未确认", shutdownTimeout);
        } else {
            try {
                template.flush();
            } catch (RuntimeException e) {
                log.warn("关闭时 flush Kafka 失败：{}", e.getMessage());
            }
        }
        log.info("Kafka 行情发布器已关闭：topic={}，已发送 {} 笔，失败 {} 次", topic, sent.get(), failed.get());
    }

    public Stats stats() {
        return new Stats(sent.get(), failed.get(), pendingCount.get());
    }

    public String topic() {
        return topic;
    }

    /** sent/failed 是已经完成（成功/失败）的发送数，pending 是还没确认的。 */
    public record Stats(long sent, long failed, int pending) {
    }

    private static String reason(ExecutionException e) {
        Throwable cause = e.getCause() == null ? e : e.getCause();
        return cause.getMessage() == null ? cause.toString() : cause.getMessage();
    }
}
