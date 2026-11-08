# 0021. 行情走 Kafka，交易后的业务事件走 RocketMQ + Outbox

- 状态：已接受
- 日期：2026-11-08

## 背景

项目要验证事件驱动架构：行情 Tick 需要一条「产生一次、多个消费方各取所需」的流；交易完成后，通知、统计一类的后续处理不该拖住下单请求。现在的代码里两者都没有位置：

- 行情只有一条进程内链路：`MarketDataReplayRunner` 读逐笔文件 → `TickIngestor` 的有界队列 → `TickWriter` 在一个事务里写 `market_tick`、`latest_quote` 和两张 K 线表（[ADR 0008](0008-market-data-replay-and-tick-store.md)、[ADR 0010](0010-incremental-bars-in-tick-write.md)）。生产者和消费者在同一个 JVM 里，队列满时靠阻塞回放端做背压。
- 交易完全同步：市价单在 `@Transactional` 里取价、结算、写订单和成交记录；限价单由 `@Scheduled` 撮合，每张挂单一个嵌套事务。没有任何事件出口，通知、统计只能和交易抢同一个请求线程，或者轮询数据库。

约束：

- 业务库只有一个 PostgreSQL，业务表只由 Flyway + Java 写（[ADR 0001](0001-postgresql.md)、[ADR 0002](0002-python-agent-service.md)）。消息只能当传播手段，订单、余额、持仓的正确性不能依赖消费者。
- `TickWriter` 明确要求只有一个写入者：K 线和 `market_tick` 在同一条语句里更新，多个写入者并发写同一只股票可能死锁（[ADR 0010](0010-incremental-bars-in-tick-write.md)）。任何把写入方拆开的方案都要保住这条不变量。
- 部署是单机 `docker compose`，4 核 / 8 GB 起步，两份向量模型已占约 5 GB（[deploy/app/README.md](../../deploy/app/README.md)）。两套中间件在这台机器上放不下，所以只能做成可选。
- 本地和测试环境不能依赖外网行情，也不能要求每个人都装中间件。

## 决策

1. **Kafka 只承载行情 Tick 流。** topic `market.tick.v1`，消息体是 JSON（`symbol`、`ts`、`seq`、`price`、`size`、`side`；`price`、`size` 用十进制字符串，避免科学计数法和精度问题），以 `symbol` 为分区键。
   - 回放（以及将来接入的实时源）可以通过 `app.marketdata.replay.mode=publish` 只把 Tick 发到 Kafka，不写库；另一个进程用 `app.messaging.kafka.consumer-enabled=true` 批量消费、调用同一个 `TickWriter` 写库。发布端和写入端是两个部署单元，后端重启不会带走采集器。
   - 消费者使用手动提交：**数据库事务提交成功之后**才 `ack`。重复投递由 `market_tick` 的主键 `(symbol, ts, seq)` 和 `(symbol, 时间桶)` 的 K 线合并逻辑兜住，结果不会重复计数。
   - Kafka 消费容器的并发固定为 1：`TickWriter` 的单写入者前提不能因为多消费者被破坏；要加吞吐得先改写入路径（拆成两条固定顺序的语句），这不是本 ADR 的范围。
   - 行情消息格式错误时消费者记 error 日志（topic/partition/offset + 原始内容前 500 字符）后跳过并继续处理后面的消息，没有死信 topic：坏消息只能按日志手工回捞。行情是可以重新回放的派生数据，这个取舍比让整批无限重投更可控；要恢复时按日志里的 offset 从 Kafka 重新取。
- Kafka 的顺序只保证分区内追加顺序。`symbol` 作为 key 能让同一只股票落到同一分区，但生产者乱序、多生产者并发仍然存在，判断「最新行情」继续用 `(ts, seq)`，不要用消息顺序。
   - 关闭时（默认）回放仍走原来进程内直写链路，行为和 ADR 0008/0010 完全一致。

2. **RocketMQ 只承载交易后的业务事件，发布走 PostgreSQL Outbox。**
   - 新增 `outbox_event`：和下单/成交/撤单的业务数据在同一个事务里写入。事件 ID 是确定性的（`order:{orderId}:placed|filled|cancelled`），重复写被主键挡住。
   - 后台发布器按 `(created_at, event_id)` 顺序取出待发送事件（`FOR UPDATE SKIP LOCKED`），发送到 topic `business_event_v1`（tag = 事件类型，key = event_id；topic 名只能用字母、数字和 `_ - | %`，所以不用点号分隔）；收到 broker 确认后标记 `published`。失败按 2^n 秒退避（第 n 次失败，上限 5 分钟），超过 `max-attempts` 的留在表里告警，不静默丢弃。
   - 先发事件、后返回给用户不是目标：**交易本身同步完成**，事件只是「已经发生」的通知。市价单只发 `OrderFilled`，不发 `OrderPlaced`，避免消费者看到订单从未存在过的中间态；限价单发 `OrderPlaced`，成交或撤单时再发终态事件。
   - 事件在同一个业务事务里写，业务回滚则事件一起消失；Outbox 行提交后发布器才看得见。
   - 消费者幂等：每个消费组在自己的事务里先插 `consumed_event`（`ON CONFLICT DO NOTHING`），插不进去说明处理过，直接返回消费成功；插得进去才写业务副作用，两者同一事务提交。

3. **第一个真实消费者是站内通知。** `user_notification` + `/api/notifications`（列表、未读数、标记已读）。通知消费者只订阅 `OrderFilled || OrderCancelled`；`OrderPlaced` 留在 topic 里给将来的统计消费者用。

4. **两套都是可选的，默认关闭。**
   - `app.messaging.kafka.enabled`、`app.messaging.rocketmq.enabled` 默认 false；关闭时不创建客户端 bean、不连 broker，本地开发和测试不需要中间件。
   - `app.messaging.events.enabled` 单独控制事件落库，让「Outbox 写入 + 幂等消费者」能脱离 broker 测试；打开 RocketMQ 时必须同时打开它，否则启动失败。
   - 本地验证用 `docker compose --profile messaging up -d` 起单节点 Kafka 和 RocketMQ；生产部署不默认包含它们，要用就按可用性目标另配副本、持久化、权限和监控。

5. **实现方式上的取舍**：Kafka 用 `spring-kafka`（不是 `spring-boot-starter-kafka`），RocketMQ 用 `rocketmq-client`（经典 remoting），两边的 bean 都在配置开关里手写。原因同上：关闭时不能留下会自动连 broker 的自动配置，也不能让 starter 的版本约束绑死 Boot 4.1。

## 考虑过的其他方案

- **只上一套中间件（都用 Kafka 或都用 RocketMQ）**：运维成本最低。但两套的语义差别正是要学的东西：Kafka 是分区日志、可回放、适合行情流；RocketMQ 是业务消息、带重试/死信/顺序消息，适合交易事件。项目规模下两套一起上是学习成本换来的，所以必须可选、默认关闭。
- **只用 Outbox 不接 broker**：`outbox_event` 表 + 进程内轮询消费者就能验证「事务内落事件 + 幂等消费」，零新组件。这是第一阶段可以先做的事，本 ADR 的 Outbox 部分保留了这条退路（`events.enabled` 与 RocketMQ 开关分开）；但跨进程通知消费者需要 broker。
- **PostgreSQL `LISTEN/NOTIFY`**：不用新中间件，但没有持久化重放、没有消费组和重试语义，`NOTIFY` 只在事务提交后投递且不保证送达。验证不了要学的模式。
- **Debezium / Kafka Connect 做 CDC 发 Outbox**：不需要自己写发布器，但要额外跑 Connect 和 connector，配置和排障成本比一个轮询发布器高。事件量只有下单/成交/撤单这个级别，轮询足够。
- **RocketMQ 事务消息**：它把「发消息」和本地事务绑在一起，但 broker 要回调业务库的检查接口，下游消费结果仍然要幂等；Outbox 把状态留在 PostgreSQL 里，没有 broker 也能测试，和现有 `@Transactional` 结构更贴合。
- **Kafka 事务 + 幂等生产者做「消费-处理-再发送」**：本项目的写入端不是再发送，而是写 PostgreSQL，Kafka 事务帮不上；靠 offset 提交时机 + 数据库幂等更直接。
- **`rocketmq-spring-boot-starter`**：最新 2.3.6 的 parent 仍然是 Spring Boot 2.7.18 / Spring 5.3.27，和 Boot 4.1.2 不兼容（也没有 Micrometer 集成）。用官方 `rocketmq-client` 手写装配，代码多一点，但没有版本绑定。
- **在同一个进程里「发布到 Kafka 再从 Kafka 消费」**：只是多了网络往返，没有解耦收益。想验证 Kafka 就必须让发布端独立成进程，`replay.mode=publish` 就是为此准备的；单机同时打开生产和消费只用于学习演示。

## 后果

- 新增两套中间件、两张表（`outbox_event`、`consumed_event`）和一张业务表（`user_notification`），以及一组默认关闭的配置。不做任何配置时行为和现在一致。
- 单节点 compose 没有高可用：Kafka 单副本、RocketMQ 单 broker。宕机期间行情消费会停、业务事件在 Outbox 里积压；恢复后靠 offset 重放和发布器重试追上。这只适合本地学习和验证，不能当作生产部署方案。
- 事件是最终一致：下单接口返回时通知可能还没写。用户能查到成交记录，但通知列表会晚一点；接口和文档要把这点写清楚。
- `TickWriter` 的单写入者前提变成部署约束：Kafka 消费者并发必须保持 1，除非先改造 K 线写入。
- 消息体是跨进程契约，不能只靠「改代码一起发布」：字段只增不改，`schemaVersion` 进事件体；RocketMQ 的 tag 只放事件类型，不放业务过滤条件。
- 观测：Kafka 消费积压、Outbox 最旧未发送时间、RocketMQ 消费重试和死信要单独看指标，不进 readiness 探针（探针只看 `readinessState` 和 `db`，避免 broker 抖动导致容器被反复重启）。~~Trace 上下文跨消息传递~~ 已由 [ADR 0022](0022-message-trace-propagation.md) 完成（Kafka header + Outbox 持久化 traceparent）。
- 安全：broker 只绑回环地址，本地单节点没有 ACL/TLS，不能暴露到公网；生产要账号、权限和网络隔离。事件体里有 userId、股票代码、价格数量，日志里不打印完整 payload（和 SQL 绑定参数的处理一致）。
- 未做但相关：行情新鲜度检查（撮合和市价单没有校验 `latest_quote.ts` 是否过期）仍待单独决策；本 ADR 不改变成交取价逻辑。
- 后续工作：
  - 给 `OrderPlaced` 加一个统计消费者（成交额、活跃度投影），验证多消费组各自独立。
  - 行情实时源适配器接进来后，按同一份 `Tick` 约定发布到 `market.tick.v1`。
  - ~~前端通知中心（接口先落地，页面后做）~~（已完成：`/notifications`）。
  - ~~Trace 上下文跨 Kafka/RocketMQ 传递~~（见 [ADR 0022](0022-message-trace-propagation.md)）。
