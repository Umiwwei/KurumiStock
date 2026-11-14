GRANT USAGE ON SCHEMA agent_runtime TO kurumi_agent;
GRANT SELECT ON agent_runtime.schema_migration TO kurumi_agent;
GRANT SELECT, INSERT, UPDATE, DELETE ON agent_runtime.task_projection TO kurumi_agent;
GRANT SELECT, INSERT, DELETE ON agent_runtime.turn_event TO kurumi_agent;
-- 用户日额度（ADR 0029 F3）：预留、结算是 INSERT ... ON CONFLICT DO UPDATE / UPDATE，过期清理是 DELETE。审计账号不授权。
GRANT SELECT, INSERT, UPDATE, DELETE ON agent_runtime.usage_daily TO kurumi_agent;
GRANT USAGE ON SCHEMA agent_runtime TO kurumi_agent_audit;
GRANT SELECT ON agent_runtime.task_projection, agent_runtime.turn_event TO kurumi_agent_audit;
-- LangGraph checkpoint（ADR 0029）：表由 app.journal_migrate 在迁移账号下创建，运行账号只有 DML，没有建表权限。
-- saver 写入用 INSERT ... ON CONFLICT DO UPDATE，所以 checkpoints、checkpoint_writes 需要 UPDATE；
-- 版本表只读，用来在启动时校验版本。审计账号不授权：checkpoint 里有业务数据快照。
GRANT SELECT ON agent_runtime.checkpoint_migrations TO kurumi_agent;
GRANT SELECT, INSERT, UPDATE, DELETE ON agent_runtime.checkpoints, agent_runtime.checkpoint_blobs,
    agent_runtime.checkpoint_writes TO kurumi_agent;
