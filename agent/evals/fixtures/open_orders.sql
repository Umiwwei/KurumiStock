-- 爱丽丝有一张挂单中的茅台卖单，撤单用例要先查到它的挂单 ID
INSERT INTO pending_orders (pending_order_id, user_id, stock_number, side, quantity, limit_price, status, create_time) VALUES
    (5001, 1001, '600519', 'sell', 5, 1800, 'pending', '2026-10-27 10:00');
