# 0022. 消息链路传递 W3C Trace 上下文：Kafka header + Outbox 持久化 traceparent

- 状态：已接受
- 日期：2026-11-09

## 背景

[ADR 0020](0020-remove-langfuse-use-opentelemetry.md) 已经让 HTTP 请求、SQL 和 Agent 共用 OTel 追踪，日志里带 `trace_id`；[ADR 0021](0021-kafka-and-rocketmq.md) 加了 Kafka 行情流和 RocketMQ 业务事件，但消息链路的 trace 到消费者就断了：

- RocketMQ 的事件在**下单请求线程**里写进 `outbox_event`，真正发送发生在**几秒后的定时发布器线程**里（ADR 0021 的 Outbox 模式）。如果只在发送时读当前上下文，拿到的是发布器自己的 trace，和用户这次下单无关。
- Kafka 的行情回放在独立的回放线程里，消费端是另一个进程的监听容器线程。不传上下文的话，消费端只能开新 trace，日志里的 `trace_id` 和发布端对不上。
- 没有上下文，消费侧的 span 是散落的根 span，查一个问题要按时间在 Tempo 里东拼西凑，ADR 0020 建立的「一个 Trace ID 串起全链路」在异步段失效。

约束：

- **发布时可能已经离开产生上下文线程**，所以业务事件的 trace 上下文必须和事件一起持久化，不能只在消息头里传。
- 消息是跨进程契约，trace 信息只能放在传输层元数据里，不能塞进业务事件体（`payload` 的字段是业务语义，消费者按它生成通知）。
- span 数量要有界：行情是逐笔流（回放 2700 笔、真实行情会更多），不能按 Tick 建 span。
- 本地和测试不导出 span（没有 otel profile），追踪不可用时业务必须照常运行。
- RocketMQ 的用户属性名只允许 `[%|a-zA-Z0-9_-]+`，`traceparent` 合法；Kafka 用 record header。

## 决策

1. **线格式用 W3C Trace Context（`traceparent`）**，和前端、nginx、Agent、Java 已经用的一致（ADR 0020）。不引入自定义头。
   - Kafka：每条 record 的 header `traceparent`。
   - RocketMQ：消息的**用户属性** `traceparent`。
2. **业务事件的父上下文在事件落库时捕获，存在 `outbox_event.trace_parent`**（Flyway V12，可空）。
   - 记录器（`OutboxBusinessEventRecorder`）在业务事务里调 `TracePropagation.currentTraceParent()`，写进新列。
   - 发布器把行里的 `trace_parent` 交给 `EventTransport.publish(event, traceParent)`，RocketMQ 客户端收到非空值就放进用户属性。
   - 这样即使发布晚了几秒、重试了几次，consumer 仍然接在**下单那一刻**的 trace 上；历史行没有这个值，消费者开新 trace，不影响投递。
3. **消费端开 CONSUMER span，并在作用域内写 MDC。**
   - 每个消费端 span 的父上下文来自消息里的 `traceparent`；解析失败或缺失时开新根 span，不抛异常。
   - `trace_id` 写进日志 MDC（键复用 `TraceContextFilter.MDC_KEY`），close 时**恢复外层值**而不是直接清掉，避免把外层 span 的关联弄丢。
   - RocketMQ：每条业务事件一个 span `message.process`，属性 `messaging.system=rocketmq`、`messaging.destination.name`、`messaging.message.id`、`event.type`、`event.id`；handler（通知落库）在 span 的作用域里执行。
   - Kafka：每批消息一个 span `market.tick.write`，属性 `messaging.system=kafka`、`messaging.destination.name`、`messaging.batch.message_count`、`market.tick.inserted`、`market.tick.duplicates`；`TickWriter.write` 和 ack 都在作用域里。
4. **生产端 span 数量有界。**
   - Kafka 回放处于 publish 模式时，回放线程上开一个 PRODUCER span `market.tick.publish`（属性：mode/file/speed），整轮回放的消息都注入它的 `traceparent`。一次回放一个 span，不随 Tick 笔数增长。
   - write 模式（进程内直写）不开 span，行为和原来一致。
   - RocketMQ 发布器不为每条事件建 span：consumer span 直接接在下单请求的 span 之后，发布动作本身不单独记录（Outbox 表的 `created_at`/`published_at` 已经能看延迟）。
5. **追踪不可用时整体降级为空操作**：`Tracer`、`Propagator` 都用 `ObjectProvider` 取，缺 bean 时 `currentTraceParent()` 返回 null、span 作用域什么也不做；消息照常收发，只是没有 trace。
6. **采样沿用 W3C 的 sampled 标志**：`traceparent` 里的 flags 原样传递，采样策略仍然只在采集端（Collector）决定，Java 侧不做二次采样。

## 考虑过的其他方案

- **只用 Spring Kafka 的 observation 自动埋点**：Kafka 侧能省代码，但 RocketMQ 客户端没有对应集成，还是要手写；而且它只解决「发送时读当前上下文」，解决不了 Outbox 发布延迟的问题。两头必须有一致的做法，所以统一用显式传播。
- **把 traceparent 放进事件 payload**：消费者能拿到，但污染业务契约（字段只增不改的前提被破坏），统计类消费者还得理解追踪字段。传输层元数据更合适。
- **RocketMQ 只在发布器线程里读当前上下文**：拿到的是发布器的 trace，不是下单的 trace，失去传播意义。
- **每笔 Tick 一个 span**：真实行情下 span 数量会把采集端打爆，也没有额外信息；按「一轮回放 / 一批消费」聚合就够了。
- **不传播，只靠时间关联**：异步段的日志和 span 无法按 Trace ID 查，ADR 0020 的日志关联在消息链路上失效。
- **自建日志/消息 ID 关联**：要另写一套查询和展示，和 OTel 生态重复；W3C 标准头已经被前端、nginx、Agent 使用。

## 后果

- 一个下单请求的 Trace 现在能串到通知写库：`POST /api/orders/market`（server span）→ `outbox_event.trace_parent` → RocketMQ 用户属性 → `message.process`（kurumi-backend）→ 通知落库的 SQL span。行情链路同理：`market.tick.publish` → `market.tick.write` → 写 `market_tick`/K 线。
- 消费线程的日志开始带消息里的 `trace_id`，本地文本日志和部署的 JSON 日志都能直接按 ID 搜。
- 新增一列 `outbox_event.trace_parent`（可空）和 `config/TracePropagation` 组件；消息收发多一次字符串注入/提取，开销可以忽略。
- 有几种情况仍然会开新 trace，属于预期：历史 Outbox 行没有 `trace_parent`；`OrderFilled` 由定时撮合产生（撮合任务本身还没有 span），消费者会为它开一个新 trace；外部直接往 topic 发的消息没有头。
- `traceparent` 是可伪造的输入（和 HTTP 头一样）。它只用来关联日志/span，不做任何授权判断；broker 只绑回环地址、不对外暴露（ADR 0021）。
- 后续：
  - 给定时任务（撮合、RSS、Outbox 发布器）也开 span，让「撮合成交」和「规则触发的通知」也有完整 trace。
  - 在 Collector 侧按服务名/操作名做采样和指标，不在这层加业务标签。
  - 如果要接第三方生产方，约定只接受格式合法的 `traceparent` 并做长度校验（当前由 OTel propagator 兜底解析失败）。
