package com.xinwei.kurumistock.marketdata.stream;

import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.annotation.DirtiesContext;

/** 只发布实例没有报价客户端，同样通过真实 HTTP 验证读库退路。 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "app.messaging.kafka.enabled=true", "app.messaging.kafka.consumer-enabled=false",
        "app.messaging.kafka.quote-consumer-enabled=true", "app.messaging.kafka.producer-enabled=false",
        "app.marketdata.stream.flush-ms=20"})
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class AllConsumersDisabledStreamIT extends QuoteStreamIT { }
