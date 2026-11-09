package com.xinwei.kurumistock.marketdata.kafka;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

import java.time.Duration;

/**
 * {@code app.messaging.kafka.*}，说明见 ADR 0021 与 application.properties「消息」段。
 * <p>
 * Kafka 是可选的：{@code enabled=false} 时 {@link KafkaTickConfiguration} 整个不生效，进程里没有 Kafka
 * 客户端 bean，也不会连接 broker。打开之后还可以按进程角色只启用发布端（回放发布）或只启用消费端（写库）。
 *
 * @param enabled          是否启用 Kafka。关闭时下面几项都不生效
 * @param bootstrapServers broker 地址，例如 {@code localhost:9092}
 * @param topic            行情 Tick 的 topic
 * @param consumerGroup    写库消费者的消费组；同一个组里一个分区只会有一个实例在消费
 * @param producerEnabled  是否装配发布端；回放发布模式需要
 * @param consumerEnabled  是否装配消费端；写库实例需要
 * @param maxPollRecords   一次 poll 最多取多少条，一批写一个事务
 * @param sendTimeout      单笔发送等待的上界：生产者的 max.block.ms 和发布器等确认的超时都用它
 * @param shutdownTimeout  关闭发布器时等待剩余发送完成的上界
 * @param deadLetterEnabled 解析不了的行情消息（毒丸）是否转发到死信 topic 后再提交 offset；
 *                          {@code false} 时退回旧行为：只记 error 日志并跳过
 * @param deadLetterTopic   死信 topic 名；只写死信、不自动建 topic，需要提前建好
 */
@ConfigurationProperties("app.messaging.kafka")
public record KafkaTickProperties(@DefaultValue("false") boolean enabled,
                                  @DefaultValue("localhost:9092") String bootstrapServers,
                                  @DefaultValue("market.tick.v1") String topic,
                                  @DefaultValue("kurumi-market-writer") String consumerGroup,
                                  @DefaultValue("true") boolean producerEnabled,
                                  @DefaultValue("true") boolean consumerEnabled,
                                  @DefaultValue("5000") int maxPollRecords,
                                  @DefaultValue("30s") Duration sendTimeout,
                                  @DefaultValue("30s") Duration shutdownTimeout,
                                  @DefaultValue("true") boolean deadLetterEnabled,
                                  @DefaultValue("market.tick.v1.dlq") String deadLetterTopic) {
}
