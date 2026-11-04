package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.jooq.tables.records.AgentPendingActionRecord;
import com.xinwei.kurumistock.jooq.tables.records.PendingOrdersRecord;
import org.jooq.Condition;
import org.jooq.DSLContext;
import org.jooq.Field;
import org.jooq.JSONB;
import org.springframework.stereotype.Repository;

import java.math.BigDecimal;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import static com.xinwei.kurumistock.jooq.Tables.AGENT_AUDIT_LOG;
import static com.xinwei.kurumistock.jooq.Tables.AGENT_PENDING_ACTION;
import static com.xinwei.kurumistock.jooq.Tables.PENDING_ORDERS;
import static com.xinwei.kurumistock.jooq.Tables.USER_PICK_STOCK;
import static org.jooq.impl.DSL.currentLocalDateTime;
import static org.jooq.impl.DSL.field;
import static org.jooq.impl.DSL.inline;
import static org.jooq.impl.DSL.val;

/** 待确认记录和审计日志（V8）。每个查询都只按调用方传入的 userId（来自 JWT）过滤。 */
@Repository
public class PendingActionRepository {

    /** advisory lock 的命名空间，和用户 ID 组成两段式的键，不和别的用途冲突。 */
    private static final int LOCK_NAMESPACE = 0x4B505041;
    /** 不用事务开始时间 now()：等锁的时间不能算进有效期。 */
    private static final Field<OffsetDateTime> CLOCK = field("clock_timestamp()", OffsetDateTime.class);

    private final DSLContext dsl;

    public PendingActionRepository(DSLContext dsl) {
        this.dsl = dsl;
    }

    /** 同一个人的创建串行执行，事务结束时自动释放。有效条数上限和幂等键检查都靠它，并发创建绕不过去（D9）。 */
    public void lockUser(int userId) {
        dsl.execute("SELECT pg_advisory_xact_lock(?, ?)", LOCK_NAMESPACE, userId);
    }

    public Optional<AgentPendingActionRecord> findByKey(int userId, String idempotencyKey) {
        var a = AGENT_PENDING_ACTION;
        return dsl.selectFrom(a).where(a.USER_ID.eq(userId).and(a.IDEMPOTENCY_KEY.eq(idempotencyKey))).fetchOptional();
    }

    /** 本人还有效的条数：已过期但定时任务还没改状态的不算。 */
    public int countActive(int userId) {
        var a = AGENT_PENDING_ACTION;
        return dsl.fetchCount(a, a.USER_ID.eq(userId).and(a.STATUS.eq(inline("pending"))).and(a.EXPIRES_AT.gt(CLOCK)));
    }

    /**
     * 过期时间由数据库时钟生成（D1）。用 clock_timestamp() 而不是事务开始时间 now()：等同一个人的锁不占有效期。
     */
    public AgentPendingActionRecord insert(int userId, String actionType, String args, String argsHash,
                                           BigDecimal referencePrice, String idempotencyKey, String conversationId,
                                           String promptRef, Duration ttl) {
        var a = AGENT_PENDING_ACTION;
        return dsl.insertInto(a)
                .set(a.USER_ID, userId)
                .set(a.ACTION_TYPE, actionType)
                .set(a.ARGS, JSONB.jsonb(args))
                .set(a.ARGS_HASH, argsHash)
                .set(a.REFERENCE_PRICE, referencePrice)
                .set(a.IDEMPOTENCY_KEY, idempotencyKey)
                .set(a.CONVERSATION_ID, conversationId)
                .set(a.PROMPT_REF, promptRef)
                .set(a.EXPIRES_AT, field("clock_timestamp() + make_interval(secs => {0})", OffsetDateTime.class,
                        inline(ttl.toSeconds())))
                .returning()
                .fetchOne();
    }

    /** 写一行审计，只有结构化字段（D13）。 */
    public void audit(AgentPendingActionRecord action, String event) {
        var l = AGENT_AUDIT_LOG;
        dsl.insertInto(l)
                .set(l.USER_ID, action.getUserId())
                .set(l.PENDING_ACTION_ID, action.getId())
                .set(l.ACTION_TYPE, action.getActionType())
                .set(l.EVENT, event)
                .set(l.ARGS, action.getArgs())
                .set(l.ARGS_HASH, action.getArgsHash())
                .set(l.PROMPT_REF, action.getPromptRef())
                .set(l.ERROR_CODE, action.getErrorCode())
                .execute();
    }

    // ---- 确认和拒绝（条件更新，影响 0 行就是没抢到）----

    /**
     * 抢占：只有本人、还是 pending、没过期、哈希相符才成功。直接写 executed，和执行在同一个事务里提交（D4、D5）。
     * 并发时这条语句会等对方的事务：对方提交了就影响 0 行，回滚了就由这次抢到。
     */
    public Optional<AgentPendingActionRecord> claim(int userId, UUID id, String argsHash) {
        var a = AGENT_PENDING_ACTION;
        return dsl.update(a).set(a.STATUS, "executed").set(a.UPDATED_AT, CLOCK)
                .where(mine(userId, id).and(a.STATUS.eq(inline("pending"))).and(a.EXPIRES_AT.gt(CLOCK))
                        .and(a.ARGS_HASH.eq(argsHash)))
                .returning().fetchOptional();
    }

    public AgentPendingActionRecord saveResult(int userId, UUID id, String result) {
        var a = AGENT_PENDING_ACTION;
        return dsl.update(a).set(a.RESULT, JSONB.jsonb(result)).set(a.UPDATED_AT, CLOCK).where(mine(userId, id)).returning().fetchOne();
    }

    public AgentPendingActionRecord markPriceChanged(int userId, UUID id) {
        var a = AGENT_PENDING_ACTION;
        return dsl.update(a).set(a.STATUS, "price_changed").set(a.UPDATED_AT, CLOCK).where(mine(userId, id)).returning().fetchOne();
    }

    /** 只改仍是 pending 的：不覆盖别的请求已经成交的结果。 */
    public Optional<AgentPendingActionRecord> markFailed(int userId, UUID id, String errorCode) {
        var a = AGENT_PENDING_ACTION;
        return dsl.update(a).set(a.STATUS, "failed").set(a.ERROR_CODE, errorCode).set(a.UPDATED_AT, CLOCK)
                .where(mine(userId, id).and(a.STATUS.eq(inline("pending"))))
                .returning().fetchOptional();
    }

    public Optional<AgentPendingActionRecord> reject(int userId, UUID id) {
        var a = AGENT_PENDING_ACTION;
        return dsl.update(a).set(a.STATUS, "rejected").set(a.UPDATED_AT, CLOCK)
                .where(mine(userId, id).and(a.STATUS.eq(inline("pending"))).and(a.EXPIRES_AT.gt(CLOCK)))
                .returning().fetchOptional();
    }

    // ---- 查询 ----

    public Optional<AgentPendingActionRecord> find(int userId, UUID id) {
        return dsl.selectFrom(AGENT_PENDING_ACTION).where(mine(userId, id)).fetchOptional();
    }

    /** 最新的在前。过期了但定时任务还没改状态的记录算 expired，不算 pending。 */
    public List<AgentPendingActionRecord> list(int userId, String status, int limit) {
        var a = AGENT_PENDING_ACTION;
        Condition condition = a.USER_ID.eq(userId);
        if ("pending".equals(status)) {
            condition = condition.and(a.STATUS.eq(inline("pending"))).and(a.EXPIRES_AT.gt(CLOCK));
        } else if ("expired".equals(status)) {
            condition = condition.and(a.STATUS.eq(inline("expired"))
                    .or(a.STATUS.eq(inline("pending")).and(a.EXPIRES_AT.le(CLOCK))));
        } else if (status != null) {
            condition = condition.and(a.STATUS.eq(status));
        }
        return dsl.selectFrom(a).where(condition).orderBy(a.CREATED_AT.desc(), a.ID).limit(limit).fetch();
    }

    /** 数据库的当前时间：过期判断用的是同一个时钟。 */
    public OffsetDateTime now() {
        return dsl.select(CLOCK).fetchOne(CLOCK);
    }

    public Optional<PendingOrdersRecord> findOrder(int userId, int pendingOrderId) {
        var p = PENDING_ORDERS;
        return dsl.selectFrom(p).where(p.PENDING_ORDER_ID.eq(pendingOrderId).and(p.USER_ID.eq(userId))).fetchOptional();
    }

    // ---- 自选（确认时用户可能已经在自选页改过，已是目标状态也算成功）----

    public void addToWatchlist(int userId, String stockNumber) {
        var w = USER_PICK_STOCK;
        dsl.insertInto(w, w.STOCK_NUMBER, w.USER_ID, w.PICK_TIME)
                .values(val(stockNumber), val(userId), currentLocalDateTime())
                .onConflictDoNothing()
                .execute();
    }

    public void removeFromWatchlist(int userId, String stockNumber) {
        var w = USER_PICK_STOCK;
        dsl.deleteFrom(w).where(w.USER_ID.eq(userId).and(w.STOCK_NUMBER.eq(stockNumber))).execute();
    }

    // ---- 定时任务 ----

    public List<AgentPendingActionRecord> expireOverdue() {
        var a = AGENT_PENDING_ACTION;
        return dsl.update(a).set(a.STATUS, "expired").set(a.UPDATED_AT, CLOCK)
                .where(a.STATUS.eq(inline("pending")).and(a.EXPIRES_AT.le(CLOCK)))
                .returning().fetch();
    }

    public int purgeFinished(Duration retention) {
        var a = AGENT_PENDING_ACTION;
        return dsl.deleteFrom(a)
                .where(a.STATUS.ne(inline("pending")).and(a.UPDATED_AT.lt(ago(retention))))
                .execute();
    }

    public int purgeAudit(Duration retention) {
        var l = AGENT_AUDIT_LOG;
        return dsl.deleteFrom(l).where(l.CREATED_AT.lt(ago(retention))).execute();
    }

    private static Field<OffsetDateTime> ago(Duration age) {
        return field("clock_timestamp() - make_interval(secs => {0})", OffsetDateTime.class, inline(age.toSeconds()));
    }

    private static Condition mine(int userId, UUID id) {
        return AGENT_PENDING_ACTION.USER_ID.eq(userId).and(AGENT_PENDING_ACTION.ID.eq(id));
    }

    /** 本人挂单中的订单才算存在：别人的、已成交或已撤销的都查不到。 */
    public boolean isOpenOrder(int userId, int pendingOrderId) {
        var p = PENDING_ORDERS;
        return dsl.fetchExists(p, p.PENDING_ORDER_ID.eq(pendingOrderId).and(p.USER_ID.eq(userId))
                .and(p.STATUS.eq(inline("pending"))));
    }

    public boolean inWatchlist(int userId, String stockNumber) {
        var w = USER_PICK_STOCK;
        return dsl.fetchExists(w, w.USER_ID.eq(userId).and(w.STOCK_NUMBER.eq(stockNumber)));
    }
}
