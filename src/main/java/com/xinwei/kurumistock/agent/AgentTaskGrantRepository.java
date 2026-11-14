package com.xinwei.kurumistock.agent;

import org.jooq.DSLContext;
import org.springframework.stereotype.Repository;

import java.time.OffsetDateTime;
import java.util.Optional;
import java.util.UUID;

import static com.xinwei.kurumistock.jooq.Tables.AGENT_TASK_GRANT;
import static org.jooq.impl.DSL.currentOffsetDateTime;

/** 任务级授权（V15）。每个查询按授权 ID（主键）或用户 ID 过滤，不返回令牌，库里本来就没有令牌。 */
@Repository
public class AgentTaskGrantRepository {

    /** 一条授权的当前状态，缓存和校验只用这几个字段。 */
    public record GrantState(UUID grantId, int userId, String taskId, String scopes, OffsetDateTime notAfter,
                             boolean revoked) {
    }

    private final DSLContext dsl;

    public AgentTaskGrantRepository(DSLContext dsl) {
        this.dsl = dsl;
    }

    /**
     * 按委托 jti 换取：已经有就返回已有的。靠唯一约束 ON CONFLICT DO NOTHING，并发的两次换取只会有一条记录。
     */
    public GrantState insertOrGet(int userId, String taskId, String delegationJti, String scopes,
                                  OffsetDateTime notAfter) {
        var g = AGENT_TASK_GRANT;
        dsl.insertInto(g)
                .columns(g.GRANT_ID, g.USER_ID, g.TASK_ID, g.DELEGATION_JTI, g.SCOPES, g.NOT_AFTER)
                .values(UUID.randomUUID(), userId, taskId, delegationJti, scopes, notAfter)
                .onConflict(g.DELEGATION_JTI).doNothing()
                .execute();
        return dsl.selectFrom(g).where(g.DELEGATION_JTI.eq(delegationJti)).fetchOne(AgentTaskGrantRepository::state);
    }

    public Optional<GrantState> find(UUID grantId) {
        var g = AGENT_TASK_GRANT;
        return dsl.selectFrom(g).where(g.GRANT_ID.eq(grantId)).fetchOptional(AgentTaskGrantRepository::state);
    }

    /** 幂等：已撤销的保持原来的撤销时间。@return 授权是否存在 */
    public boolean revoke(UUID grantId) {
        var g = AGENT_TASK_GRANT;
        dsl.update(g).set(g.REVOKED_AT, currentOffsetDateTime())
                .where(g.GRANT_ID.eq(grantId).and(g.REVOKED_AT.isNull())).execute();
        return dsl.fetchExists(g, g.GRANT_ID.eq(grantId));
    }

    /** @return 这次撤销了几条 */
    public int revokeAllForUser(int userId) {
        var g = AGENT_TASK_GRANT;
        return dsl.update(g).set(g.REVOKED_AT, currentOffsetDateTime())
                .where(g.USER_ID.eq(userId).and(g.REVOKED_AT.isNull())).execute();
    }

    /** 到期的授权（含已撤销的）直接删：委托最长 10 分钟且不晚于 not_after，到期后同一个 jti 也换不了了。 */
    public int deleteExpired() {
        var g = AGENT_TASK_GRANT;
        return dsl.deleteFrom(g).where(g.NOT_AFTER.le(currentOffsetDateTime())).execute();
    }

    private static GrantState state(com.xinwei.kurumistock.jooq.tables.records.AgentTaskGrantRecord r) {
        return new GrantState(r.getGrantId(), r.getUserId(), r.getTaskId(), r.getScopes(), r.getNotAfter(),
                r.getRevokedAt() != null);
    }
}
