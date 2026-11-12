package com.xinwei.kurumistock.messaging;

import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.service.TradeOrderService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.time.Duration;

import static org.assertj.core.api.Assertions.assertThat;

/** 只恢复 test profile 关闭的调度，消息配置全部保持默认；不手动调用分发器。 */
@SpringBootTest(properties = {"app.scheduling.enabled=true", "app.rss.fetch-initial-delay-ms=3600000"})
@DirtiesContext(classMode = DirtiesContext.ClassMode.AFTER_CLASS)
class DefaultEventSchedulingIT extends IntegrationTest {
    @Autowired TestData data;
    @Autowired TradeOrderService orders;
    @Autowired JdbcTemplate jdbc;

    @Test
    @Transactional(propagation = Propagation.NOT_SUPPORTED)
    void aCommittedOrderAutomaticallyProducesNotificationAndStatsWithoutBroker() throws Exception {
        int user = data.newUser().getUserId();
        data.asset(user, "10000");
        data.quote("EVSCHED", "12.34");
        try {
            orders.handleMarketOrder(user, "EVSCHED", BigDecimal.TEN, Side.BUY);
            long deadline = System.nanoTime() + Duration.ofSeconds(10).toNanos();
            while (System.nanoTime() < deadline && !complete(user)) {
                Thread.sleep(50);
            }
            assertThat(complete(user)).as("默认调度自动生成通知和统计，并标记事件已分发").isTrue();
        } finally {
            jdbc.update("DELETE FROM consumed_event WHERE event_id IN "
                    + "(SELECT event_id FROM outbox_event WHERE payload->'payload'->>'userId' = ?)", "" + user);
            jdbc.update("DELETE FROM outbox_event WHERE payload->'payload'->>'userId' = ?", "" + user);
            jdbc.update("DELETE FROM user_notification WHERE user_id = ?", user);
            jdbc.update("DELETE FROM user_trade_stat WHERE user_id = ?", user);
        }
    }

    private boolean complete(int user) {
        return Boolean.TRUE.equals(jdbc.queryForObject("SELECT "
                + "(SELECT count(*) FROM user_notification WHERE user_id = ?) = 1 AND "
                + "(SELECT count(*) FROM user_trade_stat WHERE user_id = ? AND filled_count = 1 "
                + "AND filled_amount = 123.400) = 1 AND "
                + "(SELECT count(*) FROM outbox_event WHERE payload->'payload'->>'userId' = ? "
                + "AND status = 'published') = 1", Boolean.class, user, user, "" + user));
    }
}
