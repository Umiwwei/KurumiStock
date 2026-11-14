-- Agent 任务级授权（docs/adr/0029-agent-single-instance-recovery.md 第 2 条）。
--
-- 登录 JWT 和任务令牌都不落库：Java 只记「这个任务被授权读这个用户的数据到什么时候」，
-- Agent 的任务行只存 grant_id 这个引用，凭服务令牌 + grant_id 向 Java 续签任务令牌。
-- 撤销（revoked_at）对所有内部接口最迟 5 秒内生效。
CREATE TABLE agent_task_grant (
    grant_id       UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id        INT          NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    -- Agent 侧的任务 ID（32 位十六进制），只用于换取幂等：同一委托只能换给同一个任务
    task_id        VARCHAR(64)  NOT NULL,
    -- 换取时用的委托的 jti。唯一约束就是防重放记录，随数据库持久，Java 重启不丢
    delegation_jti VARCHAR(64)  NOT NULL UNIQUE,
    -- 空格分隔，只会是 agent:read、agent:memory 的子集（不含 agent:propose）
    scopes         VARCHAR(64)  NOT NULL,
    -- 签发委托时登录 JWT 的到期时间（lexp）：任务令牌和续签都不会超过它，续签也不延长它
    not_after      TIMESTAMPTZ  NOT NULL,
    revoked_at     TIMESTAMPTZ,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- 账号停用、强制下线时按用户批量撤销
CREATE INDEX agent_task_grant_user ON agent_task_grant (user_id) WHERE revoked_at IS NULL;
-- 定时任务按到期时间清理
CREATE INDEX agent_task_grant_not_after ON agent_task_grant (not_after);
