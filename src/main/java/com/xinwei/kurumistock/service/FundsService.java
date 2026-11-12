package com.xinwei.kurumistock.service;

import org.jooq.DSLContext;
import org.jooq.impl.DSL;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.util.List;

import static com.xinwei.kurumistock.jooq.Tables.ACCOUNT_LEDGER;
import static com.xinwei.kurumistock.jooq.Tables.USER_ASSETS;

/**
 * 资金的唯一写入口：改可用余额（{@code account_balance}）和冻结金额（{@code frozen_balance}）的同时，
 * 在同一个事务里往 {@code account_ledger} 写一行流水。
 * <p>
 * 不变量（docs/cases/funds-integrity.md）：对任何账户，流水的 Σ amount 等于可用余额，Σ frozen_delta 等于冻结金额。
 * 它成立的前提是所有改余额的代码都走这里；{@link #reconcile()} 用来检查有没有绕过去的。
 * <p>
 * 余额用带条件的单条 UPDATE 修改，条件不满足（账户不存在、可用或冻结不够）时影响 0 行、返回 false，
 * 这时流水也不写。并发的两笔扣款由行锁排队，后一笔看到的是前一笔提交后的余额。
 * 所有方法都必须在调用方的事务里执行（{@code MANDATORY}）：余额和流水要么都写，要么都不写。
 */
@Service
public class FundsService {

    /** 流水类型，小写后写进 {@code account_ledger.entry_type}。 */
    public enum Entry { OPENING, BUY, SELL, FREEZE, UNFREEZE, ADJUST }

    /** 对不上账的账户：余额列和流水合计。 */
    public record Mismatch(int userId, BigDecimal balance, BigDecimal ledgerBalance,
                           BigDecimal frozen, BigDecimal ledgerFrozen) {
    }

    private final DSLContext dsl;

    public FundsService(DSLContext dsl) {
        this.dsl = dsl;
    }

    /** 买入扣款。可用余额不够或没有账户时返回 false。 */
    @Transactional(propagation = Propagation.MANDATORY)
    public boolean debit(int userId, BigDecimal amount, String symbol, Integer pendingOrderId) {
        return move(userId, Entry.BUY, requireAmount(amount).negate(), BigDecimal.ZERO, symbol, pendingOrderId);
    }

    /** 卖出入账。没有账户时返回 false。 */
    @Transactional(propagation = Propagation.MANDATORY)
    public boolean credit(int userId, BigDecimal amount, String symbol, Integer pendingOrderId) {
        return move(userId, Entry.SELL, requireAmount(amount), BigDecimal.ZERO, symbol, pendingOrderId);
    }

    /** 把钱从可用划到冻结。可用余额不够或没有账户时返回 false。 */
    @Transactional(propagation = Propagation.MANDATORY)
    public boolean freeze(int userId, BigDecimal amount, String symbol, Integer pendingOrderId) {
        requireAmount(amount);
        return move(userId, Entry.FREEZE, amount.negate(), amount, symbol, pendingOrderId);
    }

    /** 把钱从冻结划回可用。冻结金额不够或没有账户时返回 false。 */
    @Transactional(propagation = Propagation.MANDATORY)
    public boolean unfreeze(int userId, BigDecimal amount, String symbol, Integer pendingOrderId) {
        requireAmount(amount);
        return move(userId, Entry.UNFREEZE, amount, amount.negate(), symbol, pendingOrderId);
    }

    /** 开户之后调用：只记期初流水，余额由开户的 INSERT 写好了。 */
    @Transactional(propagation = Propagation.MANDATORY)
    public void recordOpening(int userId, BigDecimal balance) {
        BigDecimal opening = balance == null ? BigDecimal.ZERO : balance;
        insertEntry(userId, Entry.OPENING, opening, BigDecimal.ZERO, opening, BigDecimal.ZERO, null, null);
    }

    /**
     * 管理员把可用余额改成指定的数：记一行差额。冻结金额不动。
     *
     * @return 账户不存在时为 false
     */
    @Transactional(propagation = Propagation.MANDATORY)
    public boolean adjustTo(int userId, BigDecimal newBalance) {
        if (newBalance == null || newBalance.signum() < 0) {
            throw new IllegalArgumentException("余额不能为空或负数：" + newBalance);
        }
        BigDecimal current = lockBalance(userId);
        if (current == null) {
            return false;
        }
        BigDecimal delta = newBalance.subtract(current);
        // 差额为 0 也记一行，管理员改过余额这件事要留痕
        return move(userId, Entry.ADJUST, delta, BigDecimal.ZERO, null, null);
    }

    /** 删除账户之前调用：把可用和冻结都冲到 0，流水合计和「没有账户」保持一致。 */
    @Transactional(propagation = Propagation.MANDATORY)
    public void recordClosing(int userId) {
        var row = dsl.select(DSL.coalesce(USER_ASSETS.ACCOUNT_BALANCE, BigDecimal.ZERO), USER_ASSETS.FROZEN_BALANCE)
                .from(USER_ASSETS).where(USER_ASSETS.USER_ID.eq(userId)).forUpdate().fetchOne();
        if (row == null) {
            return;
        }
        insertEntry(userId, Entry.ADJUST, row.value1().negate(), row.value2().negate(),
                BigDecimal.ZERO, BigDecimal.ZERO, null, null);
    }

    /**
     * 对账：找出余额列和流水合计不一致的账户，包括有流水但账户已经不在的。结果为空表示全部对得上。
     * 只读，可以在任何时候跑；和正在进行的结算并发时读到的是同一个快照，不会误报。
     */
    @Transactional(readOnly = true)
    public List<Mismatch> reconcile() {
        return dsl.resultQuery("""
                SELECT COALESCE(a.user_id, l.user_id)::int       AS user_id,
                       COALESCE(a.account_balance, 0)             AS balance,
                       COALESCE(l.balance, 0)                     AS ledger_balance,
                       COALESCE(a.frozen_balance, 0)              AS frozen,
                       COALESCE(l.frozen, 0)                      AS ledger_frozen
                FROM user_assets a
                FULL JOIN (SELECT user_id, sum(amount) AS balance, sum(frozen_delta) AS frozen
                           FROM account_ledger GROUP BY user_id) l ON l.user_id = a.user_id
                WHERE COALESCE(a.account_balance, 0) <> COALESCE(l.balance, 0)
                   OR COALESCE(a.frozen_balance, 0) <> COALESCE(l.frozen, 0)
                ORDER BY 1""")
                .fetch(r -> new Mismatch(r.get("user_id", Integer.class), r.get("balance", BigDecimal.class),
                        r.get("ledger_balance", BigDecimal.class), r.get("frozen", BigDecimal.class),
                        r.get("ledger_frozen", BigDecimal.class)));
    }

    private boolean move(int userId, Entry type, BigDecimal amount, BigDecimal frozenDelta,
                         String symbol, Integer pendingOrderId) {
        var balance = DSL.coalesce(USER_ASSETS.ACCOUNT_BALANCE, BigDecimal.ZERO).plus(amount);
        var frozen = USER_ASSETS.FROZEN_BALANCE.plus(frozenDelta);
        // 只拦「减到负数」：往上加的一侧不设条件，历史上余额为负的账户也能入账
        var after = dsl.update(USER_ASSETS)
                .set(USER_ASSETS.ACCOUNT_BALANCE, balance)
                .set(USER_ASSETS.FROZEN_BALANCE, frozen)
                .set(USER_ASSETS.TOTAL_ASSETS,
                        balance.plus(frozen).plus(DSL.coalesce(USER_ASSETS.POSITION_VALUE, BigDecimal.ZERO)))
                .set(USER_ASSETS.UPDATE_TIME, DSL.currentLocalDateTime())
                .where(USER_ASSETS.USER_ID.eq(userId))
                .and(amount.signum() >= 0 ? DSL.noCondition() : balance.ge(BigDecimal.ZERO))
                .and(frozenDelta.signum() >= 0 ? DSL.noCondition() : frozen.ge(BigDecimal.ZERO))
                .returningResult(USER_ASSETS.ACCOUNT_BALANCE, USER_ASSETS.FROZEN_BALANCE)
                .fetchOne();
        if (after == null) {
            return false;
        }
        insertEntry(userId, type, amount, frozenDelta, after.value1(), after.value2(), symbol, pendingOrderId);
        return true;
    }

    private void insertEntry(int userId, Entry type, BigDecimal amount, BigDecimal frozenDelta,
                             BigDecimal balanceAfter, BigDecimal frozenAfter, String symbol, Integer pendingOrderId) {
        dsl.insertInto(ACCOUNT_LEDGER)
                .set(ACCOUNT_LEDGER.USER_ID, userId)
                .set(ACCOUNT_LEDGER.ENTRY_TYPE, type.name().toLowerCase())
                .set(ACCOUNT_LEDGER.AMOUNT, amount)
                .set(ACCOUNT_LEDGER.FROZEN_DELTA, frozenDelta)
                .set(ACCOUNT_LEDGER.BALANCE_AFTER, balanceAfter)
                .set(ACCOUNT_LEDGER.FROZEN_AFTER, frozenAfter)
                .set(ACCOUNT_LEDGER.SYMBOL, symbol)
                .set(ACCOUNT_LEDGER.PENDING_ORDER_ID, pendingOrderId)
                .execute();
    }

    private BigDecimal lockBalance(int userId) {
        return dsl.select(DSL.coalesce(USER_ASSETS.ACCOUNT_BALANCE, BigDecimal.ZERO))
                .from(USER_ASSETS).where(USER_ASSETS.USER_ID.eq(userId)).forUpdate()
                .fetchOne(r -> r.value1());
    }

    /** 0 是合法的：很小的数量乘很低的价格，取整到分之后可以是 0.00。 */
    private static BigDecimal requireAmount(BigDecimal amount) {
        if (amount == null || amount.signum() < 0) {
            throw new IllegalArgumentException("金额不能为空或负数：" + amount);
        }
        return amount;
    }
}
