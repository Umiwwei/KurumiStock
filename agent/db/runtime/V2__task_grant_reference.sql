-- 任务级授权的引用（docs/adr/0029-agent-single-instance-recovery.md 第 2 条）。
-- 只存 grant_id（Java 持有的授权记录的 ID）和 not_after 的副本（只用于快速判断能否恢复）；
-- 令牌本身、登录 JWT 和委托都不落库。授权撤销成功后 grant_id 置空，没撤销成功的由清扫任务重试。
alter table agent_runtime.task_projection
    add column grant_id text,
    add column grant_not_after timestamptz;

-- 清扫「终态但授权还没撤销」的任务
create index runtime_grant_unrevoked on agent_runtime.task_projection(task_id)
    where grant_id is not null and status not in ('queued', 'running');
