package com.xinwei.kurumistock.marketdata.kafka;

import org.apache.kafka.clients.admin.Admin;
import org.apache.kafka.common.KafkaFuture;
import org.apache.kafka.common.errors.UnknownTopicOrPartitionException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.SmartInitializingSingleton;

import java.time.Duration;
import java.util.List;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Supplier;

/**
 * 启动时确认死信 topic 已经建好（ADR 0023）。
 * <p>
 * 死信 topic 不自动创建。没建的话，第一条毒丸一来，转发就一直失败、整批一直重投，行情写库进度停住，
 * 而且只有翻日志才看得出来。所以写库实例在开始消费之前先查一次：
 * <ul>
 *   <li>broker 明确回答「没有这个 topic」：配置错误，直接启动失败，报错里带上建 topic 的命令；</li>
 *   <li>broker 连不上、超时、建 Admin 客户端时就出错：只记 WARN 继续启动。broker 可能比后端晚起来，这不是配置错误，
 *       也不能因为一个可选组件让整个应用起不来。</li>
 * </ul>
 * 用 {@link SmartInitializingSingleton}：它在所有单例装配完之后、监听容器（SmartLifecycle）启动之前执行，
 * 查不过就不会开始消费。
 */
final class KafkaTickDeadLetterTopicCheck implements SmartInitializingSingleton {

    private static final Logger log = LoggerFactory.getLogger(KafkaTickDeadLetterTopicCheck.class);

    private final Supplier<Admin> adminFactory;
    private final String topic;
    private final Duration timeout;

    KafkaTickDeadLetterTopicCheck(Supplier<Admin> adminFactory, String topic, Duration timeout) {
        this.adminFactory = adminFactory;
        this.topic = topic;
        this.timeout = timeout;
    }

    @Override
    public void afterSingletonsInstantiated() {
        Admin admin;
        try {
            admin = adminFactory.get();
        } catch (RuntimeException e) {
            // 比如 bootstrap 地址此刻还解析不出来（broker 比后端晚起来）：和连不上一样，只告警
            warnUnchecked(e);
            return;
        }
        try (admin) {
            check(admin);
        }
    }

    /**
     * @throws IllegalStateException broker 明确回答死信 topic 不存在
     */
    void check(Admin admin) {
        KafkaFuture<?> answer;
        try {
            answer = admin.describeTopics(List.of(topic)).allTopicNames();
        } catch (RuntimeException e) {
            warnUnchecked(e);
            return;
        }
        try {
            answer.get(timeout.toMillis(), TimeUnit.MILLISECONDS);
            log.info("Kafka 死信 topic {} 已就绪", topic);
        } catch (ExecutionException e) {
            if (e.getCause() instanceof UnknownTopicOrPartitionException) {
                throw new IllegalStateException("Kafka 死信 topic " + topic + " 不存在。它不会自动创建，"
                        + "没有它的话第一条解析失败的行情就会让整批一直重投、写库停住。先建好再启动，例如："
                        + "kafka-topics.sh --bootstrap-server <broker> --create --topic " + topic
                        + " --partitions 1 --replication-factor 1；不需要死信时设置 "
                        + "app.messaging.kafka.dead-letter-enabled=false", e.getCause());
            }
            warnUnchecked(e.getCause() == null ? e : e.getCause());
        } catch (TimeoutException e) {
            log.warn("启动时在 {} 内没能连上 Kafka 确认死信 topic {} 是否存在，继续启动；topic 不存在的话，"
                    + "遇到解析失败的行情时写库会停住", timeout, topic);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            log.warn("确认 Kafka 死信 topic {} 时线程被中断，跳过检查", topic);
        }
    }

    /** 只有 broker 明确回答「不存在」才让启动失败；别的原因都是「没查成」，告警后继续启动。 */
    private void warnUnchecked(Throwable cause) {
        log.warn("启动时没能确认 Kafka 死信 topic {} 是否存在（{}），继续启动；topic 不存在的话，"
                + "遇到解析失败的行情时写库会停住", topic, cause.toString());
    }
}
