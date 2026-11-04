package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.jooq.tables.records.AgentPendingActionRecord;
import org.jooq.DSLContext;
import org.jooq.JSONB;
import org.springframework.stereotype.Repository;

import java.math.BigDecimal;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.Optional;

import static com.xinwei.kurumistock.jooq.Tables.AGENT_AUDIT_LOG;
import static com.xinwei.kurumistock.jooq.Tables.AGENT_PENDING_ACTION;
import static com.xinwei.kurumistock.jooq.Tables.PENDING_ORDERS;
import static com.xinwei.kurumistock.jooq.Tables.USER_PICK_STOCK;
import static org.jooq.impl.DSL.field;
import static org.jooq.impl.DSL.inline;

/** 待确认记录和审计日志（V8）。每个查询都只按调用方传入的 userId（来自 JWT）过滤。 */
@Repository
public class PendingActionRepository {

    /** advisory lock 的命名空间，和用户 ID 组成两段式的键，不和别的用途冲突。 */
    private static final int LOCK_NAMESPACE = 0x4B505041;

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
        return dsl.fetchCount(a, a.USER_ID.eq(userId).and(a.STATUS.eq(inline("pending")))
                .and(a.EXPIRES_AT.gt(field("clock_timestamp()", OffsetDateTime.class))));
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
