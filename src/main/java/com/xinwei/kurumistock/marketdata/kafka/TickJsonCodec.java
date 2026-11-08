package com.xinwei.kurumistock.marketdata.kafka;

import com.fasterxml.jackson.databind.SerializationFeature;
import com.fasterxml.jackson.databind.json.JsonMapper;
import com.xinwei.kurumistock.marketdata.Tick;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.math.BigDecimal;
import java.time.Instant;

/**
 * Kafka 消息里一笔行情的 JSON 编解码，发布端和消费端共用。
 * <p>
 * 字段：{@code symbol}、{@code ts}（ISO-8601 Instant 字符串）、{@code seq}、{@code price}、{@code size}、
 * {@code side}（可空）。price、size 按十进制原样写出（不开科学计数法），避免精度和 scale 在往返中变化。
 */
final class TickJsonCodec {

    private static final JsonMapper MAPPER = JsonMapper.builder()
            .enable(SerializationFeature.WRITE_BIGDECIMAL_AS_PLAIN)
            .build();

    private TickJsonCodec() {
    }

    static String encode(Tick tick) {
        try {
            return MAPPER.writeValueAsString(new Payload(tick.symbol(), tick.ts().toString(), tick.seq(),
                    tick.price(), tick.size(), tick.side()));
        } catch (IOException e) {
            throw new UncheckedIOException("序列化行情 Tick 失败：" + tick, e);
        }
    }

    /**
     * @throws IllegalArgumentException 不是合法的行情 JSON，或反序列化后校验不过
     */
    static Tick decode(String json) {
        try {
            Payload payload = MAPPER.readValue(json, Payload.class);
            return new Tick(payload.symbol(), Instant.parse(payload.ts()), payload.seq(),
                    payload.price(), payload.size(), payload.side());
        } catch (IOException e) {
            throw new IllegalArgumentException("Kafka 行情消息不是合法的 JSON：" + e.getMessage(), e);
        }
    }

    private record Payload(String symbol, String ts, long seq, BigDecimal price, BigDecimal size, String side) {
    }
}
