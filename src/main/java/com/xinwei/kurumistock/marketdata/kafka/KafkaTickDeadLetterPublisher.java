package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.config.TracePropagation;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.header.Header;
import org.apache.kafka.common.header.internals.RecordHeaders;
import org.springframework.kafka.core.KafkaTemplate;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Kafka 行情毒丸消息的死信发布器（ADR 0023）：一条解析不了的原始消息，原样转发到死信 topic，
 * 转发被 broker 确认（{@link KafkaTemplate#send} 的 future 完成）后调用方再让整批 commit offset。
 *
 * <p>和 {@link KafkaTickPublisher} 一样遵守 ADR 0010/0021：逐条发送、不在写库事务里做远程调用，
 * 也绝不在这里 commit offset；offset 仍由监听容器在一批写库事务提交后统一 ack。
 * 发送失败（broker 未确认、超时、中断）抛 {@link IllegalStateException}，让 {@code onBatch} 整批失败、
 * 不 ack，由容器重投：宁可重复投递，也不静默丢消息。
 *
 * <p>原始 payload 和 key 原样保留（payload 是字符串，不做二次序列化），排障信息放在 header 里，
 * 这样死信 topic 上的消息可以用和行情 topic 一样的命令行工具直接看。业务 header 前缀统一用 {@code x-}
 * （Kafka 自身的 {@code traceparent} 除外，直接沿用原消息的值，死信也接在同一条 trace 上）。
 *
 * <p>本类不是 {@code @Component}：由 {@link KafkaTickConfiguration} 在
 * {@code app.messaging.kafka.enabled=true} 且 {@code app.messaging.kafka.dead-letter-enabled=true} 时装配。
 * 死信生产者是独立的一套 bean，不复用发布端的，所以「只消费不发布」的写库实例也能写死信。
 */
public final class KafkaTickDeadLetterPublisher {

    /** 原始消息所属 topic。 */
    public static final String HEADER_ORIGINAL_TOPIC = "x-original-topic";
    /** 原始消息所在分区。 */
    public static final String HEADER_ORIGINAL_PARTITION = "x-original-partition";
    /** 原始消息的 offset。 */
    public static final String HEADER_ORIGINAL_OFFSET = "x-original-offset";
    /** 解析失败抛出的异常类名。 */
    public static final String HEADER_ERROR_CLASS = "x-error-class";
    /** 异常消息（为空时退化成异常类名，header 不写 null 值）。 */
    public static final String HEADER_ERROR_MESSAGE = "x-error-message";
    /** 判定为毒丸的时间，ISO-8601（{@link Instant#toString()}）。 */
    public static final String HEADER_FAILED_AT = "x-failed-at";

    private final KafkaTemplate<String, String> template;
    private final String topic;
    private final Duration sendTimeout;
    private final AtomicLong published = new AtomicLong();
    private final AtomicLong failed = new AtomicLong();

    /**
     * @param template    死信专用模板，必须由 {@code KafkaTickConfiguration} 里那套独立的 producer 装配
     * @param topic       死信 topic 名
     * @param sendTimeout 单条死信从发送到 broker 确认的总上界（含 send() 本身的阻塞），超时按发送失败处理
     */
    public KafkaTickDeadLetterPublisher(KafkaTemplate<String, String> template, String topic, Duration sendTimeout) {
        if (topic == null || topic.isBlank()) {
            throw new IllegalArgumentException("死信 topic 不能为空");
        }
        if (sendTimeout == null || sendTimeout.isZero() || sendTimeout.isNegative()) {
            throw new IllegalArgumentException("死信发送超时必须是正数：" + sendTimeout);
        }
        this.template = template;
        this.topic = topic;
        this.sendTimeout = sendTimeout;
    }

    /**
     * 把一条解析失败的原始消息转发到死信 topic，并等 broker 确认。
     *
     * @param record 原始消息（value 是原始字符串 payload）
     * @param error  解析/校验失败的原因
     * @throws IllegalStateException broker 未确认（失败、超时或线程被中断）时抛出，调用方不能 ack
     */
    public void publish(ConsumerRecord<String, String> record, RuntimeException error) {
        ProducerRecord<String, String> dead = new ProducerRecord<>(topic, null, record.key(), record.value(),
                headers(record, error));
        // sendTimeout 是这一条死信的总上界：send() 自己可能先阻塞到 max.block.ms（也设成了 sendTimeout），
        // 等确认只能用剩下的时间，否则最坏要等两倍
        long deadline = System.nanoTime() + sendTimeout.toNanos();
        try {
            var future = template.send(dead);
            // 回调线程完成不算确认，必须拿到 future 的结果，否则 offset 会在 broker 真正落盘前提交
            future.get(Math.max(0, deadline - System.nanoTime()), TimeUnit.NANOSECONDS);
        } catch (InterruptedException e) {
            failed.incrementAndGet();
            Thread.currentThread().interrupt();
            throw new IllegalStateException("转发死信时线程被中断：" + describe(record), e);
        } catch (ExecutionException | TimeoutException e) {
            failed.incrementAndGet();
            throw new IllegalStateException("转发死信失败（等待上界 " + sendTimeout + "）：" + describe(record)
                    + "，原因：" + reason(e), e);
        } catch (RuntimeException e) {
            failed.incrementAndGet();
            throw new IllegalStateException("转发死信失败：" + describe(record) + "，原因：" + e, e);
        }
        published.incrementAndGet();
    }

    /** 死信 topic 名。 */
    public String topic() {
        return topic;
    }

    /** 累计计数，给日志和测试用。 */
    public Stats stats() {
        return new Stats(published.get(), failed.get());
    }

    /** published：broker 已确认的条数；failed：转发失败（调用方会整批重投）的条数。 */
    public record Stats(long published, long failed) {
    }

    private static RecordHeaders headers(ConsumerRecord<String, String> record, RuntimeException error) {
        RecordHeaders headers = new RecordHeaders();
        headers.add(HEADER_ORIGINAL_TOPIC, utf8(record.topic()));
        headers.add(HEADER_ORIGINAL_PARTITION, utf8(Integer.toString(record.partition())));
        headers.add(HEADER_ORIGINAL_OFFSET, utf8(Long.toString(record.offset())));
        headers.add(HEADER_ERROR_CLASS, utf8(error.getClass().getName()));
        headers.add(HEADER_ERROR_MESSAGE, utf8(message(error)));
        headers.add(HEADER_FAILED_AT, utf8(Instant.now().toString()));
        Header traceParent = record.headers().lastHeader(TracePropagation.TRACEPARENT);
        if (traceParent != null && traceParent.value() != null) {
            headers.add(TracePropagation.TRACEPARENT, traceParent.value());
        }
        return headers;
    }

    private static String message(RuntimeException error) {
        String message = error.getMessage();
        return message == null || message.isBlank() ? error.getClass().getName() : message;
    }

    private static String reason(Throwable e) {
        Throwable cause = e instanceof ExecutionException && e.getCause() != null ? e.getCause() : e;
        return cause.toString();
    }

    private static String describe(ConsumerRecord<String, String> record) {
        return "topic=" + record.topic() + "，partition=" + record.partition() + "，offset=" + record.offset();
    }

    private static byte[] utf8(String value) {
        return value.getBytes(StandardCharsets.UTF_8);
    }
}
