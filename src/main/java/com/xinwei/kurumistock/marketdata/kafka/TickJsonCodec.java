package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.marketdata.Tick;
import tools.jackson.databind.json.JsonMapper;

import java.math.BigDecimal;
import java.time.Instant;

/**
 * Kafka 消息里一笔行情的 JSON 编解码，发布端和消费端共用。
 * <p>
 * 字段：{@code symbol}、{@code ts}（ISO-8601 Instant 字符串）、{@code seq}、{@code price}、{@code size}、
 * {@code side}（可空）。price、size 用十进制字符串（{@link BigDecimal#toPlainString()}）传输：保留原始精度和
 * scale，不用科学计数法，也不依赖某个 Jackson 版本的小数序列化开关。
 * <p>
 * 和项目其它新代码一样用 Boot 管理的 Jackson 3（{@code tools.jackson}），不要混用 Jackson 2，
 * 两套默认配置不同，跨进程契约容易出现不一致。
 */
final class TickJsonCodec {

    private static final JsonMapper MAPPER = JsonMapper.builder().build();

    private TickJsonCodec() {
    }

    static String encode(Tick tick) {
        // Jackson 3 的异常是 RuntimeException，发布端会把它当作发送失败处理
        return MAPPER.writeValueAsString(new Payload(tick.symbol(), tick.ts().toString(), tick.seq(),
                tick.price().toPlainString(), tick.size().toPlainString(), tick.side()));
    }

    /**
     * @throws IllegalArgumentException 不是合法的行情 JSON，或反序列化后 {@link Tick} 的字段校验不过
     */
    static Tick decode(String json) {
        try {
            Payload payload = MAPPER.readValue(json, Payload.class);
            return new Tick(payload.symbol(), Instant.parse(payload.ts()), payload.seq(),
                    new BigDecimal(payload.price()), new BigDecimal(payload.size()), payload.side());
        } catch (RuntimeException e) {
            throw new IllegalArgumentException("Kafka 行情消息不是合法的 JSON：" + e.getMessage(), e);
        }
    }

    private record Payload(String symbol, String ts, long seq, String price, String size, String side) {
    }
}
