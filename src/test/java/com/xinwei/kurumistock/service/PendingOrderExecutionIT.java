package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.model.PendingOrder;
import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.IllegalTransactionStateException;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.context.WebApplicationContext;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * 挂单撮合：直接调用定时任务的方法（test profile 不跑定时任务）。
 * 没有行情不成交，按最新价成交且扣款和持仓成本用同一个价格，一张挂单最多成交一次。
 */
class PendingOrderExecutionIT extends IntegrationTest {

    private static final String STOCK = "TEST02";

    @Autowired TestData data;
    @Autowired PendingOrderService pendingOrderService;
    @Autowired SettlementService settlementService;
    @Autowired JdbcTemplate jdbc;
    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;

    int userId;

    @BeforeEach
    void setUp() {
        userId = data.newUser().getUserId();
    }

    @Test
    void buyFillsAtLatestPriceAndChargesTheSamePrice() {
        data.asset(userId, "10000.00");
        data.quote(STOCK, "9.80");
        int order = newOrder("buy", "10.00", "100");

        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);

        assertThat(orderStatus(order)).isEqualTo("executed");
        Map<String, Object> position = position();
        assertThat((BigDecimal) position.get("quantity")).isEqualByComparingTo("100");
        assertThat((BigDecimal) position.get("entry_price")).as("按最新价成交").isEqualByComparingTo("9.80");
        assertThat(balance()).as("扣款也按成交价，不按限价").isEqualByComparingTo("9020.00");
    }

    @Test
    void invalidLegacyOrdersAreCancelledWithoutMovingMoneyOrPositions() {
        // 下单校验加上之前写进库的脏挂单：负数数量的买单会变成加钱，卖单会变成加持仓
        data.asset(userId, "10000.00");
        data.quote(STOCK, "9.80");
        int negativeBuy = legacyOrder("buy", "10.00", "-100");
        int negativeSell = legacyOrder("sell", "9.00", "-100");
        int zeroLimit = legacyOrder("buy", "0", "100");
        int withoutQuote = legacyOrder("NOQUOTE", "buy", "10.00", "-100");

        assertThat(pendingOrderService.executePendingOrders()).isZero();

        assertThat(orderStatus(negativeBuy)).isEqualTo("cancelled");
        assertThat(orderStatus(negativeSell)).isEqualTo("cancelled");
        assertThat(orderStatus(zeroLimit)).isEqualTo("cancelled");
        assertThat(orderStatus(withoutQuote)).as("数量不合法时，即使没有行情也作废（合法挂单没有行情时保持 pending，见 staysPendingWithoutQuote）").isEqualTo("cancelled");
        assertThat(balance()).isEqualByComparingTo("10000.00");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_positions WHERE user_id = ?", Integer.class, userId)).isZero();
    }

    @Test
    void sellAcrossSeveralPositionRowsMergesThemFirst() {
        // 以前直接新增持仓的接口会给同一只股票留下多行；两行各 50 股时卖 80 股也应该成交
        data.asset(userId, "10000.00");
        data.quote(STOCK, "9.80");
        legacyPosition("50", "9.00");
        legacyPosition("50", "11.00");
        int order = newOrder("sell", "9.00", "80");

        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);

        assertThat(orderStatus(order)).isEqualTo("executed");
        Map<String, Object> position = position();
        assertThat((BigDecimal) position.get("quantity")).isEqualByComparingTo("20");
        assertThat((BigDecimal) position.get("entry_price")).as("合并后按数量加权").isEqualByComparingTo("10.000");
        assertThat(balance()).isEqualByComparingTo("10784.00");
    }

    @Test
    void buyIntoSeveralPositionRowsKeepsOneWeightedRow() {
        data.asset(userId, "10000.00");
        data.quote(STOCK, "12.00");
        legacyPosition("50", "9.00");
        legacyPosition("50", "11.00");
        newOrder("buy", "12.00", "100");

        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);

        Map<String, Object> position = position();
        assertThat((BigDecimal) position.get("quantity")).isEqualByComparingTo("200");
        assertThat((BigDecimal) position.get("entry_price")).isEqualByComparingTo("11.000");
    }

    @Test
    @Transactional(propagation = Propagation.NOT_SUPPORTED)
    void settlementRefusesToRunOutsideATransaction() {
        assertThatThrownBy(() -> settlementService.settle(userId, STOCK, Side.BUY, BigDecimal.ONE, BigDecimal.TEN))
                .isInstanceOf(IllegalTransactionStateException.class);
    }

    @Test
    void filledOrderNeverFillsAgain() {
        data.asset(userId, "10000.00");
        data.quote(STOCK, "9.80");
        newOrder("buy", "10.00", "100");

        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);
        assertThat(pendingOrderService.executePendingOrders()).isZero();

        assertThat((BigDecimal) position().get("quantity")).isEqualByComparingTo("100");
        assertThat(balance()).isEqualByComparingTo("9020.00");
    }

    @Test
    void sellFillsAtLatestPrice() {
        data.asset(userId, "1000.00");
        data.position(userId, STOCK, "100", "8.00");
        data.quote(STOCK, "12.50");
        int order = newOrder("sell", "12.00", "100");

        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);

        assertThat(orderStatus(order)).isEqualTo("executed");
        assertThat(balance()).isEqualByComparingTo("2250.00");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_positions WHERE user_id = ?", Integer.class, userId))
                .as("卖光的持仓被删除").isZero();
    }

    @Test
    void staysPendingWithoutQuote() {
        data.asset(userId, "10000.00");
        int buy = newOrder("buy", "10.00", "100");
        int sell = newOrder("sell", "0.01", "100");

        assertThat(pendingOrderService.executePendingOrders()).isZero();

        assertThat(orderStatus(buy)).isEqualTo("pending");
        assertThat(orderStatus(sell)).isEqualTo("pending");
        assertThat(balance()).as("买单冻结的 1000 一直冻结着").isEqualByComparingTo("9000.00");
    }

    @Test
    void staysPendingWhenPriceHasNotCrossedLimit() {
        data.asset(userId, "10000.00");
        data.position(userId, STOCK, "100", "8.00");
        data.quote(STOCK, "10.20");
        int buy = newOrder("buy", "10.00", "100");
        int sell = newOrder("sell", "10.50", "100");

        assertThat(pendingOrderService.executePendingOrders()).isZero();

        assertThat(orderStatus(buy)).isEqualTo("pending");
        assertThat(orderStatus(sell)).isEqualTo("pending");
    }

    @Test
    void staysPendingWhenBalanceOrPositionIsInsufficient() {
        data.asset(userId, "500.00");
        data.quote(STOCK, "9.80");
        // 现在买单下单时就冻结资金，钱不够根本挂不上；这里用迁移之前留下的、没有冻结的买单走到撮合这一步
        int buy = legacyOrder("buy", "10.00", "100");
        int sell = newOrder("sell", "9.00", "100");

        assertThat(pendingOrderService.executePendingOrders()).isZero();

        assertThat(orderStatus(buy)).as("抢占在保存点里回滚").isEqualTo("pending");
        assertThat(orderStatus(sell)).isEqualTo("pending");
        assertThat(balance()).isEqualByComparingTo("500.00");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_positions WHERE user_id = ?", Integer.class, userId)).isZero();
    }

    @Test
    void cancelledOrderDoesNotFill() {
        data.asset(userId, "10000.00");
        data.quote(STOCK, "9.80");
        int order = newOrder("buy", "10.00", "100");
        pendingOrderService.updatePendingOrderStatus(order, userId, "cancelled");

        assertThat(pendingOrderService.executePendingOrders()).isZero();

        assertThat(orderStatus(order)).isEqualTo("cancelled");
        assertThat(balance()).isEqualByComparingTo("10000.00");
    }

    @Test
    void ownerCanOnlyCancelPendingOrders() throws Exception {
        MockMvc mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        String token = tokenService.issue(userId, "trader", false);
        data.asset(userId, "10000.00");
        data.quote(STOCK, "9.80");
        int order = newOrder("buy", "10.00", "100");

        mvc.perform(put("/api/pending-orders/" + order + "/status").param("status", "executed")
                .header("Authorization", "Bearer " + token)).andExpect(status().isBadRequest());
        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);
        // 成交后不能改回 pending 再成交一次，也不能再撤
        mvc.perform(put("/api/pending-orders/" + order + "/status").param("status", "pending")
                .header("Authorization", "Bearer " + token)).andExpect(status().isBadRequest());
        mvc.perform(put("/api/pending-orders/" + order + "/status").param("status", "cancelled")
                .header("Authorization", "Bearer " + token)).andExpect(status().isConflict());

        assertThat(orderStatus(order)).isEqualTo("executed");
        assertThat(pendingOrderService.executePendingOrders()).isZero();
        assertThat(balance()).isEqualByComparingTo("9020.00");
    }

    /**
     * 两个撮合任务同时运行（例如两个实例）：数据必须提交后对方才看得见，所以这个用例不在测试事务里，
     * 结束时自己清理。
     */
    @Test
    @Transactional(propagation = Propagation.NOT_SUPPORTED)
    void concurrentRunnersFillEachOrderOnce() throws Exception {
        String stock = "TESTCC";
        int orders = 20;
        try {
            data.asset(userId, "100000.00");
            data.quote(stock, "10.00");
            for (int i = 0; i < orders; i++) {
                PendingOrder order = order(stock, "buy", "10.00", "10");
                pendingOrderService.createPendingOrder(order);
            }

            ExecutorService pool = Executors.newFixedThreadPool(2);
            try {
                CountDownLatch start = new CountDownLatch(1);
                List<CompletableFuture<Integer>> runs = new ArrayList<>();
                for (int i = 0; i < 2; i++) {
                    runs.add(CompletableFuture.supplyAsync(() -> {
                        try {
                            start.await();
                        } catch (InterruptedException e) {
                            throw new IllegalStateException(e);
                        }
                        return pendingOrderService.executePendingOrders();
                    }, pool));
                }
                start.countDown();
                int filled = 0;
                for (CompletableFuture<Integer> run : runs) {
                    filled += run.get();
                }

                assertThat(filled).isEqualTo(orders);
            } finally {
                pool.shutdown();
            }
            assertThat(jdbc.queryForObject("SELECT count(*) FROM pending_orders WHERE user_id = ? AND status = 'executed'",
                    Integer.class, userId)).isEqualTo(orders);
            assertThat(jdbc.queryForObject("SELECT sum(quantity) FROM user_positions WHERE user_id = ? AND symbol = ?",
                    BigDecimal.class, userId, stock)).isEqualByComparingTo("200");
            assertThat(balance()).isEqualByComparingTo("98000.00");
        } finally {
            jdbc.update("DELETE FROM pending_orders WHERE user_id = ?", userId);
            jdbc.update("DELETE FROM user_positions WHERE user_id = ?", userId);
            jdbc.update("DELETE FROM account_ledger WHERE user_id = ?", userId);
            jdbc.update("DELETE FROM user_assets WHERE user_id = ?", userId);
            jdbc.update("DELETE FROM latest_quote WHERE symbol = ?", stock);
            jdbc.update("DELETE FROM users WHERE user_id = ?", userId);
        }
    }

    private PendingOrder order(String stock, String side, String limitPrice, String quantity) {
        PendingOrder order = new PendingOrder();
        order.setUserId(userId);
        order.setStockNumber(stock);
        order.setSide(side);
        order.setQuantity(new BigDecimal(quantity));
        order.setLimitPrice(new BigDecimal(limitPrice));
        return order;
    }

    private int newOrder(String side, String limitPrice, String quantity) {
        PendingOrder order = order(STOCK, side, limitPrice, quantity);
        pendingOrderService.createPendingOrder(order);
        return order.getPendingOrderId();
    }

    private void legacyPosition(String quantity, String entryPrice) {
        jdbc.update("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, entry_time, status) VALUES (?, ?, ?, ?, now(), 'open')",
                userId, STOCK, new BigDecimal(quantity), new BigDecimal(entryPrice));
    }

    /** 绕过下单校验，直接写库，模拟历史数据。 */
    private int legacyOrder(String side, String limitPrice, String quantity) {
        return legacyOrder(STOCK, side, limitPrice, quantity);
    }

    private int legacyOrder(String stock, String side, String limitPrice, String quantity) {
        return jdbc.queryForObject("INSERT INTO pending_orders (user_id, stock_number, side, quantity, limit_price, status, create_time) "
                        + "VALUES (?, ?, ?, ?, ?, 'pending', now()) RETURNING pending_order_id",
                Integer.class, userId, stock, side, new BigDecimal(quantity), new BigDecimal(limitPrice));
    }

    private String orderStatus(int pendingOrderId) {
        return jdbc.queryForObject("SELECT status FROM pending_orders WHERE pending_order_id = ?", String.class, pendingOrderId);
    }

    private Map<String, Object> position() {
        return jdbc.queryForMap("SELECT quantity, entry_price FROM user_positions WHERE user_id = ? AND symbol = ?",
                userId, STOCK);
    }

    private BigDecimal balance() {
        return jdbc.queryForObject("SELECT account_balance FROM user_assets WHERE user_id = ?", BigDecimal.class, userId);
    }
}
