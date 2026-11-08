package com.xinwei.kurumistock.marketdata;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

import java.nio.file.Path;
import java.time.Duration;
import java.time.ZoneId;

/**
 * {@code app.marketdata.*}，说明见 docs/development.md「行情回放」。
 *
 * @param zone 读接口把 UTC 时间换算成本地时间（不带时区）时用的时区；演示数据是 A 股，默认 Asia/Shanghai
 */
@ConfigurationProperties("app.marketdata")
public record MarketDataProperties(@DefaultValue Replay replay, @DefaultValue Ingest ingest,
                                   @DefaultValue("Asia/Shanghai") ZoneId zone) {

    /**
     * @param file  规范化逐笔文件，.csv 或 .csv.gz
     * @param speed 倍速；0 表示不等待、保留原始时间
     * @param loop  播完是否从头再来
     * @param mode  回放数据往哪写：{@code write} 进程内直接批量写库；{@code publish} 只发到 Kafka，
     *              由另一个开消费端的实例写库（ADR 0021）
     */
    public record Replay(@DefaultValue("false") boolean enabled,
                         Path file,
                         @DefaultValue("1.0") double speed,
                         @DefaultValue("false") boolean loop,
                         @DefaultValue("write") Mode mode) {

        /** 回放数据的去向。 */
        public enum Mode {
            /** 进程内直接批量写库，默认，不需要中间件。 */
            WRITE,
            /** 只发 Kafka 的 market.tick.v1，由消费端实例写库；要求 Kafka 生产端已启用。 */
            PUBLISH
        }
    }

    /**
     * @param retentionDays 除今天外保留几天的分区；0 表示不删除
     * @param statsInterval 多久打一条吞吐日志
     */
    public record Ingest(@DefaultValue("5000") int batchSize,
                         @DefaultValue("200ms") Duration flushInterval,
                         @DefaultValue("100000") int queueCapacity,
                         @DefaultValue("7") int retentionDays,
                         @DefaultValue("1h") Duration maintenanceInterval,
                         @DefaultValue("10s") Duration statsInterval) {
    }
}
