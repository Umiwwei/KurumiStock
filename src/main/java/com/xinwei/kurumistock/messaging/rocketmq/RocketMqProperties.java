package com.xinwei.kurumistock.messaging.rocketmq;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

import java.time.Duration;

/**
 * {@code app.messaging.rocketmq.*}（ADR 0021），默认值对齐 application.properties「消息」段。
 * <p>
 * 不用 rocketmq-spring-boot-starter：它绑 Spring Boot 2.7 / Spring 5.3，和本项目的 Boot 4.1 不兼容，
 * 所以客户端、发布器、消费者全部手写装配。
 *
 * @param enabled            是否创建 RocketMQ 客户端（transport/发布器/消费者）；默认关闭
 * @param nameServer         namesrv 地址，host:port
 * @param topic              业务事件 topic
 * @param producerGroup      发布者组
 * @param consumerGroup      通知消费者组，同时写进 consumed_event.consumer_group
 * @param consumerEnabled    是否启动消费者（只发布事件、不消费时可以关）
 * @param publisherBatchSize 发布器每轮最多取多少条
 * @param maxAttempts        发送失败的最大自动重试次数；超过后只记错误日志，等人工处理
 * @param publishDelayMs     发布器两轮之间的间隔（毫秒），也作为 @Scheduled 的 fixedDelay
 * @param publishedRetention 已发布事件保留多久（排障用），过期由发布器顺手清理
 */
@ConfigurationProperties("app.messaging.rocketmq")
public record RocketMqProperties(@DefaultValue("false") boolean enabled,
                                 @DefaultValue("localhost:9876") String nameServer,
                                 @DefaultValue("business.event.v1") String topic,
                                 @DefaultValue("kurumi-business-event-producer") String producerGroup,
                                 @DefaultValue("kurumi-notification-consumer") String consumerGroup,
                                 @DefaultValue("true") boolean consumerEnabled,
                                 @DefaultValue("100") int publisherBatchSize,
                                 @DefaultValue("8") int maxAttempts,
                                 @DefaultValue("1000") long publishDelayMs,
                                 @DefaultValue("7d") Duration publishedRetention) {
}
