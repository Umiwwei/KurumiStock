-- 恢复协议需要的任务行字段和约束（docs/adr/0029-agent-single-instance-recovery.md 第 3、5 条）。
-- LangGraph saver 的表（checkpoints、checkpoint_blobs、checkpoint_writes、checkpoint_migrations）不在这里：
-- 它们的 DDL 含 CREATE INDEX CONCURRENTLY，只能由 app.journal_migrate 用 saver 自己的 setup() 在自动提交连接上创建。
alter table agent_runtime.task_projection
    -- 取得租约时 +1；所有状态、事件、checkpoint 引用的写入都带 WHERE epoch = :mine
    add column epoch bigint not null default 1,
    -- 已自动恢复的次数，上限 2，防止崩溃循环
    add column recover_count integer not null default 0,
    -- 取消请求也持久化：停机期间收到的取消在启动时生效
    add column cancel_requested boolean not null default false,
    -- 任务墙钟截止时间；恢复时不能超过
    add column deadline_at timestamptz,
    -- 模型与提示词版本指纹，不兼容时不恢复
    add column fingerprint text,
    -- 发起任务的用户的显示信息；恢复时用来重建身份（令牌从 grant 续签，不在库里）
    add column username text,
    add column is_admin boolean not null default false;

-- 每个任务最多一条终态消息，故障窗口 9 里重新生成后的收尾靠它保证只有一条
create unique index runtime_one_final on agent_runtime.turn_event(task_id) where kind = 'final';
-- 每个任务最多一条 turn.completed：恢复后重新生成会覆盖，不会在会话历史里留下两份
create unique index runtime_one_turn_completed on agent_runtime.turn_event(task_id) where kind = 'turn.completed';
