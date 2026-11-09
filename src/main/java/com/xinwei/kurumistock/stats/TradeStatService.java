package com.xinwei.kurumistock.stats;

import com.xinwei.kurumistock.marketdata.MarketDataProperties;
import com.xinwei.kurumistock.messaging.BusinessEvent;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.List;
import java.util.Map;

/**
 * 个人交易统计（ADR 0021，workflow ②）：把业务事件累加到 user_trade_stat。
 * <p>
 * 只统计本人：{@code userId}、{@code symbol} 都从事件 payload 里取，接口只查当前登录用户的行，
 * 不做任何跨用户排行。
 * <p>
 * 幂等两层：先往 consumed_event 插一条 {@code (统计消费组, event_id)}，插入冲突（返回 0）说明这个消费组
 * 已经处理过，直接返回；累加本身就是 {@code INSERT ... ON CONFLICT DO UPDATE}，不会重复计数。
 * 账本和累加在同一个事务里，事务回滚时消息会被重新投递。
 * <p>
 * 落哪个统计日由事件的 {@code occurredAt} 按 A 股时区（{@code app.marketdata.zone}，默认 Asia/Shanghai）
 * 换算成日期得到，和行情/交易日口径保持一致。
 */
@Service
public class TradeStatService {

    private static final Logger log = LoggerFactory.getLogger(TradeStatService.class);

    /** 默认返回最近 7 天（含今天）。 */
    static final int DEFAULT_DAYS = 7;

    /** user_trade_stat.symbol 是 VARCHAR(16)，超长的 symbol 直接写库会整批重投，先在这里挡掉。 */
    static final int MAX_SYMBOL_LENGTH = 16;

    private final TradeStatRepository repository;
    private final String consumerGroup;
    private final ZoneId zone;

    public TradeStatService(TradeStatRepository repository, MarketDataProperties marketDataProperties,
                            @Value("${app.messaging.rocketmq.stats-consumer-group:kurumi-stats-consumer}")
                            String consumerGroup) {
        this.repository = repository;
        this.zone = marketDataProperties.zone();
        this.consumerGroup = consumerGroup;
    }

    /** 这个服务记 consumed_event 用的消费组名；对应 handler 的 {@code consumerGroup()} 也取这个值。 */
    public String consumerGroup() {
        return consumerGroup;
    }

    /** 消费一条事件：已经消费过就跳过，否则把增量累加进当天的统计行。 */
    @Transactional
    public void handle(BusinessEvent event) {
        if (event == null || event.eventId() == null || event.eventType() == null) {
            log.warn("收到不完整的事件，忽略：{}", event);
            return;
        }
        Map<String, Object> payload = event.payload();
        if (payload == null) {
            log.warn("事件 {} 没有 payload，忽略", event.eventId());
            return;
        }
        // 先在内存里校验并算好增量，再写 consumed_event：否则缺字段的事件会被永久标记为「已消费」，
        // 以后补上数据也无法重放（和 NotificationService 一个思路）。
        TradeStatDelta delta;
        switch (event.eventType()) {
            case BusinessEvent.ORDER_PLACED -> delta = TradeStatDelta.placed();
            case BusinessEvent.ORDER_CANCELLED -> delta = TradeStatDelta.cancelled();
            case BusinessEvent.ORDER_FILLED -> {
                BigDecimal quantity = decimal(payload.get("quantity"));
                BigDecimal price = decimal(payload.get("price"));
                if (quantity == null || price == null) {
                    log.warn("成交事件 {} 缺少 quantity 或 price，无法统计，不记 consumed_event", event.eventId());
                    return;
                }
                delta = TradeStatDelta.filled(quantity, price);
            }
            default -> {
                log.debug("事件 {} 的类型 {} 不计入统计，跳过", event.eventId(), event.eventType());
                return;
            }
        }
        Integer userId = integer(payload.get("userId"));
        if (userId == null) {
            log.warn("事件 {} 缺少 userId，无法统计，不记 consumed_event", event.eventId());
            return;
        }
        String symbol = symbol(payload.get("symbol"));
        if (symbol == null) {
            log.warn("事件 {} 的 symbol 为空或超过 {} 个字符，无法统计，不记 consumed_event",
                    event.eventId(), MAX_SYMBOL_LENGTH);
            return;
        }
        Instant occurredAt = event.occurredAt();
        if (occurredAt == null) {
            log.warn("事件 {} 缺少 occurredAt，无法确定统计日期，不记 consumed_event", event.eventId());
            return;
        }
        LocalDate statDate = occurredAt.atZone(zone).toLocalDate();
        if (repository.insertConsumed(consumerGroup, event.eventId()) == 0) {
            log.debug("事件 {} 已由消费组 {} 消费过，跳过", event.eventId(), consumerGroup);
            return;
        }
        repository.accumulate(userId, statDate, symbol, delta);
        log.debug("事件 {} 已累加到 {} 的 {} 统计：{}", event.eventId(), userId, statDate, delta);
    }

    /**
     * 本人的每日统计。日期区间含两端，默认最近 7 天（含今天）；{@code from} 晚于 {@code to} 时返回空列表。
     * 未来的日期只是查不到行，不算错误。
     */
    public List<TradeStatDto> list(int userId, LocalDate from, LocalDate to) {
        LocalDate end = to != null ? to : LocalDate.now(zone);
        LocalDate start = from != null ? from : end.minusDays(DEFAULT_DAYS - 1L);
        if (start.isAfter(end)) {
            return List.of();
        }
        return repository.findByUser(userId, start, end).stream().map(TradeStatDto::of).toList();
    }

    private static String symbol(Object value) {
        if (!(value instanceof String string)) {
            return null;
        }
        String trimmed = string.trim();
        return trimmed.isEmpty() || trimmed.length() > MAX_SYMBOL_LENGTH ? null : trimmed;
    }

    // 解析失败一律返回 null，交给调用方按「字段缺失」处理：payload 里的脏数据不该让整批消息一直重投，
    // 卡住统计组后面的所有事件。返回 null 时调用方不会写 consumed_event，但会被记成一条 warn。

    private static BigDecimal decimal(Object value) {
        if (value instanceof BigDecimal bigDecimal) {
            return bigDecimal;
        }
        if (value instanceof Number number) {
            return new BigDecimal(number.toString());
        }
        if (value instanceof String string && !string.isBlank()) {
            try {
                return new BigDecimal(string.trim());
            } catch (NumberFormatException e) {
                return null;
            }
        }
        return null;
    }

    private static Integer integer(Object value) {
        if (value instanceof Number number) {
            return number.intValue();
        }
        if (value instanceof String string && !string.isBlank()) {
            try {
                return Integer.valueOf(string.trim());
            } catch (NumberFormatException e) {
                return null;
            }
        }
        return null;
    }
}
