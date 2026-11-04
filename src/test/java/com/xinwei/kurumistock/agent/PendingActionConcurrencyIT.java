package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.agent.AgentModels.PlaceOrderRequest;
import com.xinwei.kurumistock.agent.PendingActionService.Origin;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.TestPropertySource;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 并发创建（p4-write-plan D9）。数据要真正提交，别的连接才能看到，所以不用基类的回滚事务，结束时自己清理。
 */
@TestPropertySource(properties = "app.agent.writes.enabled=true")
@Transactional(propagation = Propagation.NOT_SUPPORTED)
class PendingActionConcurrencyIT extends IntegrationTest {

    private static final String STOCK = "910003";

    @Autowired PendingActionService service;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;

    @Test
    void concurrentCreationsCannotExceedTheCapOrReuseAKey() throws Exception {
        int user = data.newUser().getUserId();
        try {
            jdbc.update("INSERT INTO stock_info (stock_number, stock_name, exchange_place) VALUES (?, '并发', 'SSE')", STOCK);
            jdbc.update("INSERT INTO latest_quote (symbol, ts, seq, price, size, source) VALUES (?, now(), 1, 10, 1, 'test')", STOCK);
            data.asset(user, "10000.00");
            PlaceOrderRequest request = new PlaceOrderRequest(STOCK, "buy", BigDecimal.ONE, null);

            List<String> keys = new ArrayList<>();
            for (int i = 0; i < 12; i++) {
                keys.add("k" + i);
            }
            assertThat(run(user, keys, request)).as("成功的不超过上限").isEqualTo(PendingActionService.MAX_ACTIVE);
            assertThat(rows(user)).isEqualTo(PendingActionService.MAX_ACTIVE);

            jdbc.update("DELETE FROM agent_pending_action WHERE user_id = ?", user);
            assertThat(run(user, List.of("same", "same", "same", "same"), request)).as("同一个键都成功").isEqualTo(4);
            assertThat(rows(user)).as("但只有一条").isOne();
        } finally {
            jdbc.update("DELETE FROM agent_audit_log WHERE user_id = ?", user);
            jdbc.update("DELETE FROM user_assets WHERE user_id = ?", user);
            jdbc.update("DELETE FROM users WHERE user_id = ?", user);
            jdbc.update("DELETE FROM latest_quote WHERE symbol = ?", STOCK);
            jdbc.update("DELETE FROM stock_info WHERE stock_number = ?", STOCK);
        }
    }

    private int rows(int user) {
        return jdbc.queryForObject("SELECT count(*) FROM agent_pending_action WHERE user_id = ?", Integer.class, user);
    }

    private int run(int user, List<String> keys, PlaceOrderRequest request) throws Exception {
        ExecutorService pool = Executors.newFixedThreadPool(keys.size());
        CountDownLatch start = new CountDownLatch(1);
        try {
            List<Future<Boolean>> results = new ArrayList<>();
            for (String key : keys) {
                results.add(pool.submit(() -> {
                    start.await();
                    try {
                        service.placeOrder(user, new Origin(key, null, null), request);
                        return true;
                    } catch (AgentApiException e) {
                        assertThat(e.error()).isEqualTo(AgentError.TOO_MANY_PENDING_ACTIONS);
                        return false;
                    }
                }));
            }
            start.countDown();
            int succeeded = 0;
            for (Future<Boolean> result : results) {
                succeeded += result.get(30, TimeUnit.SECONDS) ? 1 : 0;
            }
            return succeeded;
        } finally {
            pool.shutdownNow();
        }
    }
}
