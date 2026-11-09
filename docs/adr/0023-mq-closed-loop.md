# 0023. MQ 全链路闭环：Kafka 死信、第二个消费组做统计、通知改 SSE 推送

- 状态：已接受
- 日期：2026-11-09

## 背景

[ADR 0021](0021-kafka-and-rocketmq.md) 把两条链路立了起来，但留下了三个明显的洞：

- **Kafka 侧丢消息**：消费端解析不了的消息只记一条 error 日志（含 topic/partition/offset 和原始内容前 500 字符）就跳过，等于静默丢弃；恢复只能靠人去日志里翻 offset 再重放。这违反「至少一次」的说法。
- **业务事件只有一条腿**：`OrderPlaced` 发出去没有任何消费者（ADR 0021 §L37-38 把它预留给「以后的统计消费者」），`business_event_v1` 也只有一个消费组，广播/扇出这条最有价值的 MQ 特性和它的坑（每组独立偏移、独立幂等账本）从没被真正验证过。
- **通知靠轮询**：前端 `frontend/src/api/notifications.ts` 定时打 `/api/notifications`，延迟取决于轮询间隔，在线用户越多空请求越多。

约束没变：单主机 4C/8GB（ADR 0021 §L17），MQ 必须默认关闭；**订单/余额/持仓的正确性不得依赖任何消费者**（ADR 0021 §L15）；行情写入仍是单写入者、一批一个事务（[ADR 0010](0010-incremental-bars-in-tick-write.md)）；两条链路互不转发。

## 决策

我们决定补齐这三处，仍然是两条独立链路、仍然默认关闭：

1. **Kafka 毒丸消息进死信 topic**。解析/校验失败的单条记录先转发到 `market.tick.v1.dlq`（value 是原始字符串，key 沿用，headers 带 `x-original-topic/partition/offset`、`x-error-class`、`x-error-message`、`x-failed-at`，原记录有 `traceparent` 就带上）；**broker 确认后才提交这一批 offset**，转发失败就不 ack、整批重投。顺序是**先写库、再转发死信、最后 ack**：写库幂等、死信不幂等，反过来的话数据库故障期间每次重投都会把同一条毒丸再发一遍。写库失败**不算**毒丸：不写死信、不 ack，行为与以前完全一致。
2. **第二个消费组做统计**。给 `business_event_v1` 加 `kurumi-stats-consumer` 组，订阅 `OrderPlaced || OrderFilled || OrderCancelled`，把下单/成交/撤单按 `(user_id, stat_date, symbol)` upsert 进 `user_trade_stat`；去重仍用 `consumed_event`，只是组名换成统计组。对外只提供读自己的 `/api/stats/me/trade-daily`。消费者只运行「自己组」的 handler（`BusinessEventHandler#consumerGroup()`），避免一个 handler 被另一个组的消费者顺带执行、把副作用写进错误的去重账本。
3. **通知改 SSE 推送**。新增 `GET /api/notifications/stream`（JWT 鉴权，用户从令牌取）；通知在**消费者事务提交之后**（`afterCommit`）才推给该用户的在线连接；前端用 fetch + `ReadableStream` 订阅（原生 `EventSource` 带不了 `Authorization` 头），断线按退避重连，**轮询保留为兜底**。

## 考虑过的其他方案

- **只靠日志里的 offset 人工重放**（现状）：省一个 topic，但「丢没丢、丢了几条」没人知道，也没有地方让运维或后续程序去捞。
- **把 Kafka 的 `DefaultErrorHandler` 换成 `DeadLetterPublishingRecoverer`**：看起来更「标准」，但它挂在整批的异常处理上，会把写库失败也一并当死信发走，破坏「写库失败就一直重投、靠 `(symbol, ts, seq)` 幂等」的语义。死信只能由「这条记录永远解析不出来」触发。
- **统计写进现有通知消费组**（一个组挂两个 handler）：少一个 broker 组，但统计侧一次失败会让整批 `RECONSUME_LATER`、拖慢通知，而且两个 handler 共用一个 `consumed_event` 账本，语义混乱。分组换来的失败隔离和独立偏移正是要演示的东西。
- **统计改成定时任务扫 `trade_records`**：数据一样能算出来，但等于承认「消息只是事后通知」，放弃了「下单事件驱动下游」这个真正需要练习的模式。
- **WebSocket 或缩短轮询间隔代替 SSE**：WebSocket 要自己管握手鉴权、心跳和重连，收益不比 SSE 多；缩短轮询只是把空请求变密，延迟仍有上限。
- **前端用原生 `EventSource`**：写法最短，但它不能自定义请求头，我们的鉴权是 `Authorization: Bearer`，只能走 fetch 流。

## 后果

- 好处：毒丸消息不再静默消失；一直被闲置的 `OrderPlaced` 终于有消费者，消费组扇出、按组幂等、独立偏移都成了可运行、可测试的事实；通知延迟从「一个轮询间隔」降到接近实时。
- 代价：多一个 topic 和一个消费组要运维。死信 topic **不自动创建**（客户端不负责运维），本地要先建，见 [development.md](../development.md#消息队列可选)；死信里只有行情数据、不含任何用户信息，但仍要监控积压并定期清理。
- SSE 连接是**有状态**的：推送只能到达「持有该连接的那个进程」。单机部署没问题，多实例要么粘性会话、要么加广播（Redis pub/sub 之类），这一点写在 [security.md](../security.md) 和 [development.md](../development.md) 里，不是现在要解决的问题。连接有 30 分钟上限，到点由前端自动重连；重连不做断线补发（前端会带上 `Last-Event-ID`，但服务端没有重放实现），断线窗口里产生的通知由保留的轮询兜底补上——推送是「更快」，不是「唯一通道」。反代要按路径关掉响应缓冲（`deploy/app/nginx.conf` 给 `/backend/api/notifications/stream` 单独配了 `proxy_buffering off`），否则帧会被攒在缓冲里，推送退化成一跳一跳的批量。每个用户的连接数有上限（`app.notification.stream.max-connections-per-user`，默认 5），超出的建连请求返回 429：连接表是进程内存，一个不关连接也不重试的客户端不能把服务端吃光。
- 不变的边界：两套 MQ 仍然默认关闭（`app.messaging.*`），关掉后端到端行为不变——通知晚到或不到，不影响下单、成交和持仓。
- 后续可做：死信积压、统计组消费积压、SSE 在线连接数都值得做成指标并配告警；死信目前只进不出，需要一个人工或脚本的回灌流程。
