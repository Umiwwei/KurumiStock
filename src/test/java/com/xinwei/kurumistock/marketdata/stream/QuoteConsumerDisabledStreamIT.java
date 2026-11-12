package com.xinwei.kurumistock.marketdata.stream;

import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.kafka.test.context.EmbeddedKafka;
import org.springframework.test.annotation.DirtiesContext;

/** Kafka 写库仍开启而报价组关闭：复用真实 HTTP 用例，必须持续从库推送，而非只发心跳。 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "app.messaging.kafka.enabled=true", "app.messaging.kafka.consumer-enabled=true",
        "app.messaging.kafka.quote-consumer-enabled=false", "app.messaging.kafka.producer-enabled=false",
        "app.marketdata.stream.flush-ms=20"})
@EmbeddedKafka(partitions = 1, topics = {"market.tick.v1", "market.tick.v1.dlq"},
        bootstrapServersProperty = "app.messaging.kafka.bootstrap-servers")
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class QuoteConsumerDisabledStreamIT extends QuoteStreamIT { }
