-- V4 之前下的限价单对不上挂单（三张表之间没有关联），它们的订单和成交记录会一直停在
-- PENDING，价格也停留在限价，不是真实成交价。维护者确认直接删掉这些对不上的历史记录，
-- 不要在页面上留着错误数据（见 ADR 0012）。
--
-- 只删「没有挂单关联、仍然是 PENDING 的限价单」：
--   * 市价单没有挂单，order_type 不是 limit，不动；
--   * V4 之后下的限价单都写了 pending_order_id，不动；
--   * 直接调 POST /api/pending-orders 下的挂单不会写订单和成交记录，也不在这两张表里。
-- pending_orders 本身不动：还在挂单的要继续撮合，已成交、已撤销的状态本来就是对的。
-- 持仓和资金在 user_positions、user_assets 里，不读这两张表，删掉不影响账户数据。
DELETE FROM trade_records
WHERE pending_order_id IS NULL
  AND lower(order_type) = 'limit'
  AND lower(status) = 'pending';

DELETE FROM trade_orders
WHERE pending_order_id IS NULL
  AND lower(order_type) = 'limit'
  AND lower(status) = 'pending';
