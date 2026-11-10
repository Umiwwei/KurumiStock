-- 个人每日交易统计（ADR 0021 §L37-38 预留的扩展槽）：business_event_v1 的第二个消费者组
-- （kurumi-stats-consumer）消费 OrderPlaced / OrderFilled / OrderCancelled，按 (用户, 交易日, 标的) 累加。
-- 与 user_notification 一样，表建在默认 schema（运行时由连接串的 currentSchema 决定），不写 biz. 前缀。
--
-- 只增不减的计数器表，不做历史回填：新消费组第一次启动用 CONSUME_FROM_FIRST_OFFSET 从最早的消息开始消费，
-- 已有的 outbox 事件会被重新投递并累加进来（这正是想要的演示效果）。
--
-- 口径：placed_count 每次 OrderPlaced +1；filled_count 每次 OrderFilled +1 且 filled_quantity += quantity、
-- filled_amount += quantity * price；cancelled_count 每次 OrderCancelled +1。
-- 成交量和成交额保留 4 位小数（源数据 quantity NUMERIC(18,2) × price NUMERIC(12,3)，相乘最多 5 位）。
CREATE TABLE user_trade_stat (
    user_id         INT            NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    stat_date       DATE           NOT NULL,
    symbol          VARCHAR(16)    NOT NULL,
    placed_count    INT            NOT NULL DEFAULT 0,
    filled_count    INT            NOT NULL DEFAULT 0,
    cancelled_count INT            NOT NULL DEFAULT 0,
    filled_quantity NUMERIC(18, 4) NOT NULL DEFAULT 0,
    filled_amount   NUMERIC(20, 4) NOT NULL DEFAULT 0,
    updated_at      TIMESTAMPTZ    NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, stat_date, symbol)
);

-- 查询只有一种形状：WHERE user_id = ? AND stat_date BETWEEN ? AND ? ORDER BY stat_date DESC。
-- 主键 (user_id, stat_date, symbol) 的前两列正好是这个前缀，不再额外建索引。
