package com.xinwei.kurumistock.service;

import com.xinwei.kurumistock.model.PendingOrder;
import com.xinwei.kurumistock.model.Side;
import com.xinwei.kurumistock.model.UserAsset;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * 资金冻结和资金流水（docs/cases/funds-integrity.md）：
 * 挂着的买单加起来不会超过用户的钱；每次余额变动都有流水，余额列和流水合计对得上。
 */
class FundsIntegrityIT extends IntegrationTest {

    private static final String STOCK = "TESTFD";

    @Autowired TestData data;
    @Autowired PendingOrderService pendingOrderService;
    @Autowired TradeOrderService tradeOrderService;
    @Autowired AssetService assetService;
    @Autowired FundsService funds;
    @Autowired FundsReconciler reconciler;
    @Autowired JdbcTemplate jdbc;

    int userId;

    @BeforeEach
    void setUp() {
        userId = data.newUser().getUserId();
    }

    @Test
    void limitBuyFreezesLimitPriceTimesQuantity() {
        data.asset(userId, "10000.00");

        PendingOrder order = order("buy", "10.00", "100");
        // 请求体可以带这个字段，但冻结多少由服务端算
        order.setFrozenAmount(new BigDecimal("1.00"));
        pendingOrderService.createPendingOrder(order);

        assertThat(balance()).isEqualByComparingTo("9000.00");
        assertThat(frozen()).isEqualByComparingTo("1000.00");
        assertThat(jdbc.queryForObject("SELECT frozen_amount FROM pending_orders WHERE pending_order_id = ?",
                BigDecimal.class, order.getPendingOrderId())).isEqualByComparingTo("1000.00");
        assertThat(ledgerTypes()).containsExactly("opening", "freeze");
        assertThat(assetService.getAssetByUserId(userId).getTotalAssets())
                .as("冻结的钱还是用户的，总资产不变").isEqualByComparingTo("10000.00");
        assertThat(mismatches()).isEmpty();
    }

    @Test
    void secondBuyOrderCannotUseMoneyAlreadyFrozen() {
        data.asset(userId, "1500.00");
        newOrder("buy", "10.00", "100");

        assertThatThrownBy(() -> newOrder("buy", "10.00", "100"))
                .isInstanceOfSatisfying(TradeOrderService.OrderRejectedException.class,
                        e -> assertThat(e.result()).isEqualTo(SettlementService.Result.INSUFFICIENT_BALANCE));

        assertThat(balance()).isEqualByComparingTo("500.00");
        assertThat(frozen()).isEqualByComparingTo("1000.00");
    }

    @Test
    void marketBuyCannotUseFrozenMoneyEither() {
        data.asset(userId, "1500.00");
        data.quote(STOCK, "10.00");
        newOrder("buy", "10.00", "100");

        assertThatThrownBy(() -> tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("100"), Side.BUY))
                .isInstanceOf(TradeOrderService.OrderRejectedException.class);
    }

    @Test
    void sellOrdersFreezeNothing() {
        data.asset(userId, "100.00");
        data.position(userId, STOCK, "100", "8.00");

        int order = newOrder("sell", "12.00", "100");

        assertThat(balance()).isEqualByComparingTo("100.00");
        assertThat(frozen()).isEqualByComparingTo("0");
        assertThat(jdbc.queryForObject("SELECT frozen_amount FROM pending_orders WHERE pending_order_id = ?",
                BigDecimal.class, order)).isNull();
    }

    @Test
    void fillBelowLimitReturnsTheDifference() {
        data.asset(userId, "10000.00");
        data.quote(STOCK, "9.80");
        newOrder("buy", "10.00", "100");

        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);

        assertThat(balance()).as("冻结 1000，成交 980，退回 20").isEqualByComparingTo("9020.00");
        assertThat(frozen()).isEqualByComparingTo("0");
        assertThat(ledgerTypes()).containsExactly("opening", "freeze", "unfreeze", "buy");
        assertThat(mismatches()).isEmpty();
    }

    @Test
    void cancelAndDeleteReleaseFrozenMoneyOnce() {
        data.asset(userId, "10000.00");
        int cancelled = newOrder("buy", "10.00", "100");
        int deleted = newOrder("buy", "20.00", "100");
        assertThat(frozen()).isEqualByComparingTo("3000.00");

        pendingOrderService.updatePendingOrderStatus(cancelled, userId, "cancelled");
        pendingOrderService.deletePendingOrder(deleted, userId);
        // 已经撤掉的再撤、再删，都不会多解冻一次
        assertThatThrownBy(() -> pendingOrderService.updatePendingOrderStatus(cancelled, userId, "cancelled"))
                .hasMessageContaining("挂单已成交或已撤销");
        pendingOrderService.deletePendingOrder(cancelled, userId);

        assertThat(balance()).isEqualByComparingTo("10000.00");
        assertThat(frozen()).isEqualByComparingTo("0");
        assertThat(mismatches()).isEmpty();
    }

    @Test
    void ordersPlacedBeforeFreezingStillSettleFromAvailableBalance() {
        // 迁移之前下的买单没有冻结金额：成交时才扣可用余额，和以前一样
        data.asset(userId, "10000.00");
        data.quote(STOCK, "9.80");
        jdbc.update("INSERT INTO pending_orders (user_id, stock_number, side, quantity, limit_price, status, create_time) "
                + "VALUES (?, ?, 'buy', 100, 10.00, 'pending', now())", userId, STOCK);

        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(1);

        assertThat(balance()).isEqualByComparingTo("9020.00");
        assertThat(ledgerTypes()).containsExactly("opening", "buy");
        assertThat(mismatches()).isEmpty();
    }

    @Test
    void everyBalanceChangeHasALedgerEntry() {
        data.asset(userId, "10000.00");
        data.quote(STOCK, "10.00");
        tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("200"), Side.BUY);
        tradeOrderService.handleMarketOrder(userId, STOCK, new BigDecimal("50"), Side.SELL);
        tradeOrderService.handleLimitOrder(userId, STOCK, new BigDecimal("100"), Side.BUY, new BigDecimal("10.50"));
        tradeOrderService.handleLimitOrder(userId, STOCK, new BigDecimal("100"), Side.SELL, new BigDecimal("9.00"));
        int cancelled = newOrder("buy", "5.00", "10");
        assertThat(pendingOrderService.executePendingOrders()).isEqualTo(2);
        pendingOrderService.updatePendingOrderStatus(cancelled, userId, "cancelled");

        // 10000 - 2000 + 500 - 1000 + 1000 = 8500
        assertThat(balance()).isEqualByComparingTo("8500.00");
        assertThat(frozen()).isEqualByComparingTo("0");
        assertThat(mismatches()).isEmpty();
        // 流水里的买卖金额和成交记录也对得上
        assertThat(jdbc.queryForObject("SELECT -sum(amount) FROM account_ledger WHERE user_id = ? AND entry_type = 'buy'",
                BigDecimal.class, userId))
                .isEqualByComparingTo(jdbc.queryForObject("SELECT sum(total_value) FROM trade_records "
                        + "WHERE user_id = ? AND trade_type = 'buy' AND status = 'EXECUTED'", BigDecimal.class, userId));
        assertThat(jdbc.queryForObject("SELECT sum(amount) FROM account_ledger WHERE user_id = ? AND entry_type = 'sell'",
                BigDecimal.class, userId))
                .isEqualByComparingTo(jdbc.queryForObject("SELECT sum(total_value) FROM trade_records "
                        + "WHERE user_id = ? AND trade_type = 'sell' AND status = 'EXECUTED'", BigDecimal.class, userId));
        // 每行流水记的余额就是这一行写完之后的余额
        assertThat(jdbc.queryForObject("""
                SELECT count(*) FROM (
                    SELECT balance_after, sum(amount) OVER (ORDER BY ledger_id) AS running
                    FROM account_ledger WHERE user_id = ?) t
                WHERE balance_after <> running""", Integer.class, userId)).isZero();
    }

    @Test
    void reconcileReportsBalanceChangedWithoutLedgerEntry() {
        data.asset(userId, "10000.00");
        assertThat(mismatches()).isEmpty();
        int before = reconciler.run();

        jdbc.update("UPDATE user_assets SET account_balance = account_balance + 1 WHERE user_id = ?", userId);

        assertThat(reconciler.run()).as("定时对账报出来的账户数多一个").isEqualTo(before + 1);

        assertThat(mismatches()).singleElement().satisfies(m -> {
            assertThat(m.balance()).isEqualByComparingTo("10001.00");
            assertThat(m.ledgerBalance()).isEqualByComparingTo("10000.00");
        });
    }

    @Test
    void adminEditsAndDeletesGoThroughTheLedger() {
        data.asset(userId, "10000.00");
        newOrder("buy", "10.00", "100");
        UserAsset edit = new UserAsset();
        edit.setUserId(userId);
        edit.setAccountBalance(new BigDecimal("500.00"));

        assetService.updateAsset(edit);

        assertThat(balance()).isEqualByComparingTo("500.00");
        assertThat(frozen()).as("改可用余额不动冻结金额").isEqualByComparingTo("1000.00");
        assertThat(ledgerTypes()).containsExactly("opening", "freeze", "adjust");
        assertThat(mismatches()).isEmpty();

        assetService.deleteAssetByUserId(userId);

        assertThat(mismatches()).as("账户删了，流水合计也冲到 0").isEmpty();
    }

    /**
     * 同一个用户同时下多张买单，钱只够一张：数据必须提交后别的线程才看得见，所以不在测试事务里，结束时自己清理。
     */
    @Test
    @Transactional(propagation = Propagation.NOT_SUPPORTED)
    void concurrentBuyOrdersCannotFreezeTheSameMoney() throws Exception {
        int threads = 8;
        try {
            data.asset(userId, "1000.00");
            ExecutorService pool = Executors.newFixedThreadPool(threads);
            int accepted = 0;
            try {
                CountDownLatch start = new CountDownLatch(1);
                List<CompletableFuture<Boolean>> attempts = new ArrayList<>();
                for (int i = 0; i < threads; i++) {
                    attempts.add(CompletableFuture.supplyAsync(() -> {
                        try {
                            start.await();
                            pendingOrderService.createPendingOrder(order("buy", "10.00", "60"));
                            return true;
                        } catch (TradeOrderService.OrderRejectedException e) {
                            return false;
                        } catch (InterruptedException e) {
                            throw new IllegalStateException(e);
                        }
                    }, pool));
                }
                start.countDown();
                for (CompletableFuture<Boolean> attempt : attempts) {
                    accepted += attempt.get() ? 1 : 0;
                }
            } finally {
                pool.shutdown();
            }

            assertThat(accepted).as("600 一张，1000 块只够一张").isEqualTo(1);
            assertThat(jdbc.queryForObject("SELECT count(*) FROM pending_orders WHERE user_id = ?", Integer.class, userId))
                    .as("被拒绝的挂单随事务回滚").isEqualTo(1);
            assertThat(balance()).isEqualByComparingTo("400.00");
            assertThat(frozen()).isEqualByComparingTo("600.00");
            assertThat(mismatches()).isEmpty();
        } finally {
            jdbc.update("DELETE FROM pending_orders WHERE user_id = ?", userId);
            jdbc.update("DELETE FROM account_ledger WHERE user_id = ?", userId);
            jdbc.update("DELETE FROM user_assets WHERE user_id = ?", userId);
            jdbc.update("DELETE FROM users WHERE user_id = ?", userId);
        }
    }

    private PendingOrder order(String side, String limitPrice, String quantity) {
        PendingOrder order = new PendingOrder();
        order.setUserId(userId);
        order.setStockNumber(STOCK);
        order.setSide(side);
        order.setQuantity(new BigDecimal(quantity));
        order.setLimitPrice(new BigDecimal(limitPrice));
        return order;
    }

    private int newOrder(String side, String limitPrice, String quantity) {
        PendingOrder order = order(side, limitPrice, quantity);
        pendingOrderService.createPendingOrder(order);
        return order.getPendingOrderId();
    }

    private BigDecimal balance() {
        return jdbc.queryForObject("SELECT account_balance FROM user_assets WHERE user_id = ?", BigDecimal.class, userId);
    }

    private BigDecimal frozen() {
        return jdbc.queryForObject("SELECT frozen_balance FROM user_assets WHERE user_id = ?", BigDecimal.class, userId);
    }

    private List<String> ledgerTypes() {
        return jdbc.queryForList("SELECT entry_type FROM account_ledger WHERE user_id = ? ORDER BY ledger_id",
                String.class, userId);
    }

    /** 只看这个用例自己的用户：别的用例会直接改余额来造数据。 */
    private List<FundsService.Mismatch> mismatches() {
        return funds.reconcile().stream().filter(m -> m.userId() == userId).toList();
    }
}
