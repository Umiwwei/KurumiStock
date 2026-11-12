package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;

import java.math.BigDecimal;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * 限价单下单时写的订单（trade_orders）和成交记录（trade_records）随挂单同步：
 * 成交后改成实际成交价和 EXECUTED，撤单、作废、删除后改成 CANCELLED（ADR 0009「后续」第 2 条）。
 */
class LimitOrderRecordsIT extends IntegrationTest {

    private static final String STOCK = "TEST05";

    @Autowired TestData data;
    @Autowired TradeOrderService tradeOrderService;
    @Autowired PendingOrderService pendingOrderService;
    @Autowired JdbcTemplate jdbc;

    int userId;

    @BeforeEach
    void setUp() {
        userId = data.newUser().getUserId();
        data.asset(userId, "10000.00");
    }

    @Test
    void fillUpdatesOrderAndTradeRecordToTheFillPrice() {
        int pending = placeLimitBuy("10.00", "100");
        assertThat(order(pending)).containsEntry("status", "PENDING");
        assertThat(record(pending)).containsEntry("status", "PENDING");

        data.quote(STOCK, "9.80");
        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);

        Map<String, Object> order = order(pending);
        assertThat(order).containsEntry("status", "EXECUTED");
        assertThat((BigDecimal) order.get("price")).as("订单写入成交价").isEqualByComparingTo("9.80");
        assertThat((BigDecimal) order.get("limit_price")).as("限价保留").isEqualByComparingTo("10.00");

        Map<String, Object> record = record(pending);
        assertThat(record).containsEntry("status", "EXECUTED");
        assertThat((BigDecimal) record.get("price")).as("成交记录按成交价，不按限价").isEqualByComparingTo("9.80");
        assertThat((BigDecimal) record.get("total_value")).isEqualByComparingTo("980.00");
        assertThat(balance()).as("和扣款用的是同一个价格").isEqualByComparingTo("9020.00");

        // 再跑一轮不会改动已经成交的记录
        data.quote(STOCK, "5.00");
        assertThat(pendingOrderService.executePendingOrders()).isZero();
        assertThat((BigDecimal) record(pending).get("price")).isEqualByComparingTo("9.80");
    }

    @Test
    void unfilledOrderStaysPending() {
        // 最新价高于买入限价时保持 PENDING
        int tooHigh = placeLimitBuy("10.00", "100");
        data.quote(STOCK, "15.00");

        assertThat(pendingOrderService.executePendingOrders()).isZero();
        assertThat(order(tooHigh)).containsEntry("status", "PENDING");
        assertThat(record(tooHigh)).containsEntry("status", "PENDING");
    }

    @Test
    void orderThatCannotBeFundedIsRejected() {
        // 买单下单时冻结资金：钱不够时直接拒绝，不会留下一张永远成交不了的挂单。
        // 拒绝后整个事务回滚、不留记录，见 FundsIntegrityIT.concurrentBuyOrdersCannotFreezeTheSameMoney（那里不在测试事务里）
        assertThatThrownBy(() -> placeLimitBuy("20.00", "100000"))
                .isInstanceOfSatisfying(TradeOrderService.OrderRejectedException.class,
                        e -> assertThat(e.result()).isEqualTo(SettlementService.Result.INSUFFICIENT_BALANCE));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM trade_orders WHERE user_id = ?", Integer.class, userId))
                .as("冻结失败在写订单之前").isZero();
    }

    @Test
    void cancelMarksOrderAndTradeRecordCancelled() {
        int pending = placeLimitBuy("10.00", "100");

        pendingOrderService.updatePendingOrderStatus(pending, userId, "cancelled");

        assertThat(order(pending)).containsEntry("status", "CANCELLED");
        assertThat(record(pending)).containsEntry("status", "CANCELLED");
        data.quote(STOCK, "9.80");
        assertThat(pendingOrderService.executePendingOrders()).isZero();
        assertThat(record(pending)).containsEntry("status", "CANCELLED");
    }

    @Test
    void deleteCancelsUnfilledButKeepsFilledRecords() {
        int unfilled = placeLimitBuy("5.00", "10");
        int filled = placeLimitBuy("10.00", "10");
        data.quote(STOCK, "9.80");
        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);
        int unfilledTrade = tradeId(unfilled);
        int filledTrade = tradeId(filled);

        pendingOrderService.deletePendingOrder(unfilled, userId);
        pendingOrderService.deletePendingOrder(filled, userId);

        // 挂单删了，订单和成交记录保留，关联置空
        assertThat(jdbc.queryForMap("SELECT status, pending_order_id FROM trade_records WHERE trade_id = ?", unfilledTrade))
                .containsEntry("status", "CANCELLED").containsEntry("pending_order_id", null);
        assertThat(jdbc.queryForMap("SELECT status, price, pending_order_id FROM trade_records WHERE trade_id = ?", filledTrade))
                .containsEntry("status", "EXECUTED").containsEntry("pending_order_id", null);
    }

    @Test
    void deletingSomeoneElsesOrderLeavesTheirRecordsAlone() {
        // 服务层自己也按所有者限制：传入别人的挂单 ID 不会动到别人的订单和成交记录
        int pending = placeLimitBuy("10.00", "100");
        int other = data.newUser().getUserId();

        pendingOrderService.deletePendingOrder(pending, other);

        assertThat(order(pending)).containsEntry("status", "PENDING");
        assertThat(record(pending)).containsEntry("status", "PENDING");
        assertThat(jdbc.queryForObject("SELECT status FROM pending_orders WHERE pending_order_id = ?", String.class, pending))
                .isEqualTo("pending");
    }

    @Test
    void rejectedLegacyOrderCancelsLinkedRecords() {
        // 撮合时发现数据不合法（历史脏数据）而作废的挂单，关联的记录也作废
        int pending = jdbc.queryForObject("INSERT INTO pending_orders (user_id, stock_number, side, quantity, limit_price, status, create_time) "
                + "VALUES (?, ?, 'buy', -100, 10, 'pending', now()) RETURNING pending_order_id", Integer.class, userId, STOCK);
        jdbc.update("INSERT INTO trade_records (user_id, symbol, order_type, trade_type, quantity, price, status, pending_order_id) "
                + "VALUES (?, ?, 'limit', 'buy', -100, 10, 'PENDING', ?)", userId, STOCK, pending);
        data.quote(STOCK, "9.80");

        assertThat(pendingOrderService.executePendingOrders()).isZero();

        assertThat(record(pending)).containsEntry("status", "CANCELLED");
    }

    @Test
    void marketOrdersHaveNoPendingOrderLink() {
        data.quote(STOCK, "9.80");
        tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("10"), Side.BUY);

        assertThat(jdbc.queryForObject("SELECT count(*) FROM trade_records WHERE user_id = ? AND pending_order_id IS NULL "
                + "AND status = 'EXECUTED'", Integer.class, userId)).isOne();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM trade_orders WHERE user_id = ? AND pending_order_id IS NULL "
                + "AND status = 'EXECUTED'", Integer.class, userId)).isOne();
    }

    /** 走正常的限价单流程，返回挂单 ID。 */
    private int placeLimitBuy(String limitPrice, String quantity) {
        tradeOrderService.handleLimitOrder(userId, STOCK, new BigDecimal(quantity), Side.BUY, new BigDecimal(limitPrice));
        return jdbc.queryForObject("SELECT max(pending_order_id) FROM pending_orders WHERE user_id = ?", Integer.class, userId);
    }

    private Map<String, Object> order(int pendingOrderId) {
        return jdbc.queryForMap("SELECT status, price, limit_price FROM trade_orders WHERE pending_order_id = ?", pendingOrderId);
    }

    private Map<String, Object> record(int pendingOrderId) {
        return jdbc.queryForMap("SELECT status, price, total_value FROM trade_records WHERE pending_order_id = ?", pendingOrderId);
    }

    private int tradeId(int pendingOrderId) {
        return jdbc.queryForObject("SELECT trade_id FROM trade_records WHERE pending_order_id = ?", Integer.class, pendingOrderId);
    }

    private BigDecimal balance() {
        return jdbc.queryForObject("SELECT account_balance FROM user_assets WHERE user_id = ?", BigDecimal.class, userId);
    }
}
