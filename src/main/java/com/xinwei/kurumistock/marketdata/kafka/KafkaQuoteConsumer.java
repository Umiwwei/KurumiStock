package com.xinwei.kurumistock.marketdata.kafka;

import com.xinwei.kurumistock.marketdata.Tick;
import com.xinwei.kurumistock.marketdata.stream.QuoteStreamService;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.support.Acknowledgment;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;

/** 独立报价组只更新 SSE 有界缓冲；不调用 TickWriter、不修改写库组的 offset。 */
@Component
@ConditionalOnProperty(name = {"app.messaging.kafka.enabled", "app.messaging.kafka.quote-consumer-enabled"}, havingValue = "true")
@ConditionalOnProperty(name = "app.messaging.kafka.consumer-enabled", havingValue = "true", matchIfMissing = true)
public class KafkaQuoteConsumer {
    private final QuoteStreamService stream;
    public KafkaQuoteConsumer(QuoteStreamService stream) { this.stream = stream; }

    @KafkaListener(id = "marketQuotes", topics = "${app.messaging.kafka.topic}",
            groupId = "${app.messaging.kafka.quote-consumer-group:kurumi-market-quotes}",
            containerFactory = "kafkaQuoteListenerContainerFactory")
    public void onBatch(List<ConsumerRecord<String, String>> records, Acknowledgment acknowledgment) {
        List<Tick> ticks = new ArrayList<>(records.size());
        for (var record : records) {
            try { ticks.add(TickJsonCodec.decode(record.value())); }
            catch (IllegalArgumentException ignored) {
                // 最新报价忽略坏样本；完整写库组负责原记录进 DLQ，不在两个组重复转发。
            }
        }
        stream.publish(ticks);
        acknowledgment.acknowledge();
    }
}
