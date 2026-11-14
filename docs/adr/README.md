# 架构决策记录（ADR）

每个影响面大、以后可能被追问「为什么这样做」的决策记一页。已经接受的 ADR 不改内容；推翻时写一篇新的，并把旧的状态改为「已被 ADR xxxx 取代」。

| 编号 | 决策 | 状态 |
|---|---|---|
| [0001](0001-postgresql.md) | 数据库统一到 PostgreSQL | 已接受 |
| [0002](0002-python-agent-service.md) | Agent 是独立的 Python 服务，用 LangGraph 编排 | 已接受 |
| [0003](0003-typed-internal-api-mcp-external-only.md) | 内部用类型化 HTTP API，MCP 只做对外的只读适配层 | 已接受 |
| [0004](0004-jooq-for-new-code.md) | 新代码用 jOOQ，逐步迁出 MyBatis-Plus | 已接受 |
| [0005](0005-stateless-jwt-and-record-ownership.md) | 无状态 JWT 认证，按记录校验归属 | 已接受 |
| [0006](0006-openapi-generated-from-code.md) | 接口文档从代码生成 | 已接受 |
| [0007](0007-jooq-codegen-from-flyway-schema.md) | jOOQ 代码在构建时从一个专用 schema 生成，不用 Testcontainers 插件 | 已接受 |
| [0008](0008-market-data-replay-and-tick-store.md) | 行情走可替换数据源，先做逐笔回放，写入按天分区的 tick 表 | 已接受 |
| [0009](0009-server-side-pricing-from-latest-quote.md) | 成交价由服务端从 latest_quote 取，演示行情只在 dev 回退到旧表 | 已接受（回退部分已被 0011 取代） |
| [0010](0010-incremental-bars-in-tick-write.md) | K 线在写入逐笔的同一事务里增量聚合 | 已接受 |
| [0011](0011-market-readers-on-new-tables.md) | 行情读取方切到新表，删掉旧表回退和行情写接口 | 已接受 |
| [0012](0012-live-asset-valuation-and-linked-limit-orders.md) | 持仓市值读取时实时计算，限价单的订单和成交记录随挂单同步 | 已接受 |
| [0013](0013-long-horizon-mvp-in-process-tasks.md) | 长程任务先做进程内 MVP：不落库、不跨重启恢复 | 已接受（仅 MVP 范围） |
| [0014](0014-long-horizon-d1-d3-confirmed.md) | 长程任务 D1–D3 确认：先 MVP、Full 用任务级令牌与独立状态库 | 已接受 |
| [0015](0015-embedding-model-selection.md) | RAG 向量模型在 CPU 上用自建标注集比较 Qwen3-Embedding-0.6B 和两个挑战者后定型 | 已接受 |
| [0016](0016-rag-schema-and-agent-access.md) | RAG 向量存独立 `rag` schema，Agent 只访问该 schema，新闻经 Java 只读接口 | 已接受 |
| [0017](0017-mcp-readonly-adapter.md) | MCP 只读适配器：独立进程、工具与内部只读接口双向一一对应、JWT + 服务令牌鉴权、OAuth 后置（OAuth 与 scope 按 p2-rag-plan §2 后置，另开 ADR） | 已接受 |
| [0018](0018-frontend-own-ui-layer.md) | 前端去掉 Metronic，Element Plus 加一层自建组件，页面按功能扁平组织 | 提议中 |
| [0019](0019-long-term-memory-storage-and-boundaries.md) | 长期记忆存在 Java 侧，由代码控制写入，模型没有写记忆的工具 | 已接受 |
| [0020](0020-remove-langfuse-use-opentelemetry.md) | 去掉 Langfuse，追踪、指标和日志统一走 OpenTelemetry | 已接受 |
| [0021](0021-kafka-and-rocketmq.md) | 行情走 Kafka，交易后的业务事件走 RocketMQ + Outbox，两套都默认关闭 | 已接受 |
| [0022](0022-message-trace-propagation.md) | 消息链路传 W3C traceparent：Kafka header + Outbox 持久化父上下文 | 已接受 |
| [0023](0023-mq-closed-loop.md) | MQ 闭环：Kafka 毒丸消息进死信 topic、第二个消费组消费 OrderPlaced 做统计、通知改 SSE 推送 | 已接受 |
| [0024](0024-agent-runtime-event-log-and-delegation.md) | Agent 持久事件、受限委托、来源策略、统一任务与独立检索 | 提议中（本轮实现） |
| [0025](0025-funds-freeze-ledger-quote-freshness.md) | 限价买单下单时冻结资金，余额变动都记资金流水，成交前检查报价新鲜度 | 提议中 |
| [0026](0026-default-outbox-in-process-consumers.md) | 业务事件默认 Outbox + 进程内消费，缺少完整来源时不提供统计重建 | 已接受 |
| [0027](0027-kafka-quotes-stream-and-capacity.md) | Kafka 独立报价消费组推送 SSE，限额进入默认单机部署 | 待维护者确认 |
| [0028](0028-api-first-conventions.md) | 接口契约先行：新接口的设计约定、兼容性规则和存量迁移路线 | 提议中 |
| [0029](0029-agent-single-instance-recovery.md) | Agent 单实例跨重启恢复：任务级令牌（Java 持有 grant、Agent 只存引用）、checkpoint、恢复协议与持久额度 | 已接受（分四个 PR 实现；F1 任务级令牌、F2 checkpoint 与恢复已实现） |
| [0030](0030-stock-search-terms-and-pg-trgm.md) | 股票搜索用搜索词表（别名、拼音）+ pg_trgm 分档排序，不用向量检索 | 已接受 |

新增时复制 [template.md](template.md)，编号顺延。
