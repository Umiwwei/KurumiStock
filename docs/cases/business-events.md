# 案例：默认部署下交易事件能恢复投递，副作用不重复

证据分为**测试**、**数据**、**指标**、**无**。设计见 [ADR 0026](../adr/0026-default-outbox-in-process-consumers.md)。

## 主线

业务事务成功后，Outbox 中的下单、成交、撤单事件可在进程重启后恢复投递；通知与统计各自通过
`consumed_event` 和副作用的同事务写入去重。默认部署不需要 broker，打开 RocketMQ 时复用原处理器。
这不是无限期、无条件的「不丢不重」承诺，失败次数、去重保留和数据库可靠性的边界见第七层。

## 1. 动机：为什么补

| 追问 | 回答 | 证据 |
|---|---|---|
| 原来线上跑吗？ | 默认事件开关为 false，默认 compose 没有 broker。现在默认落库并在进程内分发 | 测试：`DefaultEventSchedulingIT`（不手动分发，等待定时任务自动生成通知/统计）；`InProcessRoundTripIT.defaultTransportNeedsNoRocketMqClients`；配置：`deploy/app/docker-compose.yml` |
| 发生过真实漏通知事故吗？ | 没有生产用户和事故记录 | 无 |

## 2. 机制：靠什么保证

| 追问 | 回答 | 证据 |
|---|---|---|
| 业务提交却没写事件呢？ | 业务和 Outbox 同事务，业务回滚时事件也回滚 | 测试：`BusinessEventRecordingIT.rejectedOrdersWriteNoEvent` |
| 为什么不会重复累加？ | 每组 `(consumer_group,event_id)` 唯一，账本与副作用同事务提交，重复插入直接跳过 | 测试：`EventDeliveryContract.duplicateDispatchDoesNotRepeatEitherConsumersEffects`，两种传输各运行一遍 |
| 通知、统计算两次吗？ | 两组各消费一次是预期行为，组名不同；通知处理成交和撤单，统计还处理限价下单。市价单不产生 OrderPlaced | 测试：`bothConsumerGroupsProcessTheSameEvents`：3 个事件、2 条通知、1 行统计、5 条消费记录 |
| 打开 RocketMQ 会双发吗？ | 两种配置互斥，RocketMQ 启用后退出进程内装配，仍由原两个消费组处理 | 测试：`InProcessEventTransportTest.rocketMqExplicitlyExcludesTheLocalTransport`；真实传输：`StatsConsumerIT` |

## 3. 故障：每个窗口怎么办

| 追问 | 回答 | 证据 |
|---|---|---|
| 已写事件，还没分发就退出？ | pending 行保留，新发布器从数据库读取 | 测试：`committedEventsSurviveUntilANewPublisherDispatchesThem` |
| 已认领，还没发就退出？ | 10 分钟租约后再次认领；测试推进到期时间代替真实等待 | 测试：`anExpiredClaimIsRecoveredByANewPublisher` |
| 已处理，还没标记就退出？ | 重投相同 eventId；已提交的组去重，尚未完成的组继续处理 | 测试：`processedButUnmarkedEventsCanBeRetriedWithoutRepeatingEffects`，模拟投递后确认丢失 |
| 一组失败，另一组也不执行？ | 进程内仍尝试另一组，最后汇总失败交给发布器退避 | 测试：`failedConsumerDoesNotPreventTheOtherGroupFromRunning` |
| pending 积压超过 7 天，去重先删了？ | 仍有 Outbox 行就保留账本，包含已发布但尚未清理的行 | 测试：`ConsumedEventPurgerIT.outboxRowsKeepOldDedupeRecordsUntilTheyCanNoLongerBeDispatched` |
| 真正 kill -9、整机断电做过吗？ | 上述测试通过新建发布器、丢确认和推进租约模拟窗口，没有做断电实验 | 无 |

## 4. 规模：在哪里先坏

| 追问 | 回答 | 证据 |
|---|---|---|
| 每秒能处理多少？ | 默认每秒一批、最多 100 条；处理器耗时计入批次时间，没有持续负载数字 | 无（配置不是实测吞吐） |
| 进程内模式能各组独立扩容吗？ | 不能。慢组延后后续事件；RocketMQ 可让消费组独立运行，但本次没有扩容实验 | 无 |
| 积压和账本能长多大？ | pending 不清理，相关账本跟随保留；需要运行监控和人工修复耗尽事件 | 无（没有容量实验） |

## 5. 取舍：为什么这样做

| 追问 | 回答 | 证据 |
|---|---|---|
| 为什么不让默认部署加 RocketMQ？ | 当前两类副作用都在同一个 Java 服务内，Outbox 已提供持久恢复，进程内不增加常驻 broker | 测试：默认路径不创建 MQ 客户端；内存增量实验无 |
| 为什么不在提交后直接发回调？ | 提交与回调之间的崩溃会丢副作用，Outbox 轮询可以补投 | 测试：已写未分发恢复测试 |
| 统计为什么不提供重建按钮？ | 现有来源无法准确还原所有事件和发生日期。0025 的资金流水仍补不出无资金变化的卖单下单/撤单，且只有期初历史 | 代码/表定义核实见 ADR 0026 来源表；完整重建测试：无 |

## 6. 运行：坏了怎么知道

| 追问 | 回答 | 证据 |
|---|---|---|
| 当前积压怎么看？ | `messaging.outbox.pending`，发布/失败计数以及 exhausted ERROR 日志；指标已随默认发布器注册 | 指标：`OutboxPublisher`；自动告警：无 |
| 多久能发现？ | 没有收集后端和告警规则，不能保证发现时间 | 无 |
| 次数用完怎么处理？ | 查 last_error、修复原因后只重试原事件，保留 eventId 和消费账本；操作示例见部署 README | 操作文档；真实线上恢复演练：无 |

## 7. 边界：它不保证什么

- **完整历史统计无法重建。** 已发布 Outbox 默认 7 天清理，业务表缺少撤单时间且可改删。
  不清空统计来回放剩余事件；恢复必须包含统计、Outbox、消费账本的一致数据库快照。
- **最多自动重试 8 次。** 次数耗尽要人工处理，尚未自动恢复的 pending 不会计入统计。
- **去重有窗口。** 对应 Outbox 已清理且消费账本也过期后，手工重放旧事件可能重复统计；
  RocketMQ 保留期必须短于账本保留期。切换传输必须保留相同消费组身份和数据库，已有 published 行不会因切换重发。
- **通知实时推送不等于可靠消息。** SSE 断线或连到其他实例时，前端从通知表查询补齐。
- **事件开关以前关闭的历史不会回填。** 默认开启只覆盖升级之后的业务事务。
- 数据库本身丢失已提交事务、两个数据表同时被篡改没有防护；没有实际线上指标或压测数据。
