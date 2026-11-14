-- 用户日 token 额度的持久计数（docs/adr/0029-agent-single-instance-recovery.md 第 4 条）。
-- day 是北京时间（Asia/Shanghai）的自然日，由 Agent 按 app.quota.TZ 算好传入，不用数据库的时区。
-- tokens：已结算的用量；reserved_tokens：模型调用前预留、还没结算的上限。准入读 tokens + reserved_tokens。
-- 只存用户日额度；任务用量在任务行（快照）和 attempt 事件里，全站月预算仍是 AGENT_STATE_DIR/budget.json。
-- 不属于任何会话：删除会话不会清零额度，只由 purge 按保留期清理。
create table agent_runtime.usage_daily (
    user_id bigint not null,
    day date not null,
    tokens bigint not null default 0 check (tokens >= 0),
    reserved_tokens bigint not null default 0 check (reserved_tokens >= 0),
    primary key (user_id, day)
);
