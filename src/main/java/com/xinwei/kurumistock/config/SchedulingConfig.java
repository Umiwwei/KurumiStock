package com.xinwei.kurumistock.config;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * 启用 {@code @Scheduled} 定时任务：挂单撮合（PendingOrderService）和 RSS 抓取（RssFetchService）。
 * <p>
 * dev、prod 默认开启；{@code app.scheduling.enabled=false} 整体关闭。test profile 关闭，
 * 测试里需要时直接调用服务方法，不会在后台撮合或访问外网。
 */
@Configuration
@EnableScheduling
@ConditionalOnProperty(name = "app.scheduling.enabled", havingValue = "true", matchIfMissing = true)
public class SchedulingConfig {
}
