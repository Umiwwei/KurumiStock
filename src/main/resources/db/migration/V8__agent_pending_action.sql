-- P4 写操作（docs/agent/p4-write-plan.md D1、D4、D13、§4.1）。
-- 模型只能生成待确认记录，确认和执行都在 Java。本次只新增表，不改现有表；trade_orders 的幂等键在 T2 加。

CREATE TABLE agent_pending_action (
    id              UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         INT          NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    -- 取值就是工具名（agent/evals/tools.yaml）
    action_type     VARCHAR(32)  NOT NULL CHECK (action_type IN ('place_order', 'cancel_order', 'add_to_watchlist', 'remove_from_watchlist')),
    -- 服务端校验并规范化后的参数，创建后不改
    args            JSONB        NOT NULL,
    -- action_type 和规范化参数的 SHA-256，确认时要带上（D4）
    args_hash       CHAR(64)     NOT NULL,
    -- 市价单创建时的服务端最新价，确认时用来算偏差（D6）；其他类型为空
    reference_price NUMERIC(12, 3),
    -- 抢占语句直接写 executed，和执行在同一个事务里提交（D4、D5），所以没有中间状态
    status          VARCHAR(16)  NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'executed', 'rejected', 'expired', 'price_changed', 'failed')),
    error_code      VARCHAR(64),
    result          JSONB,
    -- 创建请求的幂等键，语义同 memory_write_key：同键同参数返回同一条，同键不同参数 409
    idempotency_key VARCHAR(64)  NOT NULL,
    -- 只用于追溯。会话在 Agent 进程内存里，所以不是外键
    conversation_id VARCHAR(64),
    prompt_ref      VARCHAR(64),
    -- 由数据库时间生成，过期也只看数据库时间（D1）
    expires_at      TIMESTAMPTZ  NOT NULL,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    UNIQUE (user_id, idempotency_key)
);

-- 统计每人有效的条数（D9）。上限靠创建事务里的 advisory lock 保证，这个索引只加速统计
CREATE INDEX agent_pending_action_active ON agent_pending_action (user_id) WHERE status = 'pending';
-- 定时任务按过期时间找待清理的记录（T2）
CREATE INDEX agent_pending_action_expires ON agent_pending_action (expires_at);

-- 待确认记录每次状态变化写一行（D13），保留 180 天。
-- user_id、pending_action_id 都不设外键：账号删除、记录清理之后还要能追溯
CREATE TABLE agent_audit_log (
    id                BIGINT       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id           INT          NOT NULL,
    pending_action_id UUID         NOT NULL,
    action_type       VARCHAR(32)  NOT NULL CHECK (action_type IN ('place_order', 'cancel_order', 'add_to_watchlist', 'remove_from_watchlist')),
    event             VARCHAR(16)  NOT NULL
                      CHECK (event IN ('created', 'executed', 'rejected', 'expired', 'price_changed', 'failed')),
    -- 只存结构化字段，没有自由文本
    args              JSONB        NOT NULL,
    args_hash         CHAR(64)     NOT NULL,
    prompt_ref        VARCHAR(64),
    error_code        VARCHAR(64),
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE INDEX agent_audit_log_user ON agent_audit_log (user_id, created_at);
CREATE INDEX agent_audit_log_created ON agent_audit_log (created_at);
