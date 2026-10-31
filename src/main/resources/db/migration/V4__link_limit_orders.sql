-- 限价单下单时同时写 pending_orders、trade_orders、trade_records 三张表，之前它们之间没有关联，
-- 撮合成交或撤单后只能更新 pending_orders，另外两张表一直停在 PENDING（ADR 0009「后续」第 2 条）。
-- 这里在订单和成交记录上记下对应的挂单，撮合、撤单时按它同步状态和成交价。
--
-- 可以为空：市价单没有挂单；直接调用 POST /api/pending-orders 下的挂单没有订单和成交记录；
-- 这次迁移之前的历史限价单无法可靠地对上挂单，保持原样。
-- 挂单被删除（DELETE /api/pending-orders/{id}）时置空，订单和成交记录本身保留。
ALTER TABLE trade_orders
    ADD COLUMN pending_order_id INT UNIQUE REFERENCES pending_orders (pending_order_id) ON DELETE SET NULL;
ALTER TABLE trade_records
    ADD COLUMN pending_order_id INT UNIQUE REFERENCES pending_orders (pending_order_id) ON DELETE SET NULL;
