-- W3C traceparent 跨 RocketMQ 传递（ADR 0021 的后续工作）：记录事件时把当前 trace 的 traceparent 一起存下来，
-- Outbox 发布器投递时写进 RocketMQ 用户属性，消费端据此把处理 span 接在同一个 trace 上。
-- 可空：历史行没有这个值，消费端遇到空值就开新 trace，不影响投递。
ALTER TABLE outbox_event ADD COLUMN trace_parent VARCHAR(128);
