-- 消息基础设施的两张表（ADR 0021）：业务事件 Outbox 与消费者幂等记录。
-- 两者都只由 messaging 包使用；行情 Tick 不进这里，只走 Kafka。

-- 业务事件 Outbox：和下单/成交/撤单的业务数据在同一个事务里写入，提交后由发布器异步投递到 RocketMQ。
-- event_id 是确定性的（业务对象 + 状态版本，例如 order:42:filled:1），重复写同一个事件会被主键挡住。
-- 发布器按 next_attempt_at / created_at 取待发送行，收到 broker 确认后才把 status 改成 published；
-- 发成功但标记前崩溃的话，下次会重发同一个 event_id，由消费者幂等（consumed_event）保证只生效一次。
CREATE TABLE outbox_event (
    event_id        VARCHAR(80)  PRIMARY KEY,
    event_type      VARCHAR(48)  NOT NULL,
    aggregate_type  VARCHAR(32)  NOT NULL,
    aggregate_id    VARCHAR(64)  NOT NULL,
    topic           VARCHAR(128) NOT NULL,
    payload         JSONB        NOT NULL,
    status          VARCHAR(16)  NOT NULL DEFAULT 'pending',
    attempts        INT          NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ  NOT NULL DEFAULT now(),
    last_error      TEXT,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    published_at    TIMESTAMPTZ,
    CONSTRAINT outbox_event_status_check CHECK (status IN ('pending', 'published'))
);

-- 发布器每轮只扫待发送的行；published 行留着给排障用，按保留期清理
CREATE INDEX idx_outbox_event_pending ON outbox_event (next_attempt_at, created_at) WHERE status = 'pending';
CREATE INDEX idx_outbox_event_aggregate ON outbox_event (aggregate_type, aggregate_id, created_at);

-- 消费者幂等：每个消费组对每个 event_id 只记一行，和业务副作用（例如写通知）在同一个事务里插入。
-- 重复投递时插入冲突，直接跳过业务写入，返回消费成功。
CREATE TABLE consumed_event (
    consumer_group VARCHAR(64) NOT NULL,
    event_id       VARCHAR(80) NOT NULL,
    consumed_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (consumer_group, event_id)
);
