create schema if not exists agent_runtime;

-- 这是事件的可重建投影，不是第二份交互事实。运行时只拥有 DML 权限。
create table agent_runtime.task_projection (
    task_id text primary key,
    user_id bigint not null,
    conversation_id text not null,
    owner_id text not null,
    status text not null,
    request_hash text not null,
    idempotency_hash text,
    created_at timestamptz not null default now(),
    expires_at timestamptz not null default now() + interval '14 days',
    event_seq bigint not null default 0,
    snapshot jsonb not null,
    unique (user_id, idempotency_hash)
);
create unique index runtime_one_active_conversation
    on agent_runtime.task_projection(user_id, conversation_id) where status in ('queued', 'running');
create index runtime_user_tasks on agent_runtime.task_projection(user_id, created_at desc);
create index runtime_task_expiry on agent_runtime.task_projection(expires_at);

create table agent_runtime.turn_event (
    task_id text not null references agent_runtime.task_projection(task_id) on delete cascade,
    seq bigint not null,
    kind text not null,
    source text not null,
    payload jsonb not null,
    created_at timestamptz not null default now(),
    expires_at timestamptz not null,
    primary key (task_id, seq)
);
create index runtime_event_expiry on agent_runtime.turn_event(expires_at);
