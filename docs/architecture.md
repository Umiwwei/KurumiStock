# 架构

KurumiStock 是一个模拟炒股平台：Vue 前端 + Spring Boot 后端 + PostgreSQL，另有一个 Python 智能助手服务（Agent）。
本文描述**当前已经存在的部分**；Agent 的设计见 [agent/design.md](agent/design.md)，做出各项选择的理由见 [adr/](adr/)。

## 组成

```
浏览器 ── Vue 3 前端（frontend/，Vite 开发服务器 :5173）
   │  HTTP + JSON，Authorization: Bearer <JWT>
   ▼
Spring Boot 后端（src/，:8080）── PostgreSQL 16（schema: biz，Flyway 管理）
   │  ▲
   │  └─ 可选（ADR 0021）：Kafka（行情 Tick 流）、RocketMQ（业务事件，经 Outbox 发布）
   ▲
   │  类型化内部 HTTP API（/internal/agent/v1/*，X-Service-Token + 用户 JWT）
Python Agent（agent/，:8000）── 模型服务（DeepSeek / OpenCode Go）、OpenTelemetry（可选，配了 Collector 地址才导出）
```

| 组件 | 目录 | 技术 | 状态 |
|---|---|---|---|
| 前端 | `frontend/` | Vue 3、Vite、Pinia、Element Plus | 运行中 |
| 后端 | `src/` | Java 21、Spring Boot 4.1、Spring Security、MyBatis-Plus、jOOQ | 运行中 |
| Agent 内部接口 | `src/.../agent/` | jOOQ，契约 `docs/api/agent-internal-v1.yaml` | 10 个只读工具接口 + 记忆读写 2 个服务接口（P3，不是模型工具） |
| 数据库 | `src/main/resources/db/` | PostgreSQL 16、Flyway | 运行中 |
| Agent 评测框架 | `agent/evals/` | Python 3.12、pytest | 运行中（CI 自检）；M0 长程/故障底座代码完成（e2e 待验证） |
| Agent 服务 | `agent/app/` | FastAPI、LangGraph | P1 只读 Agent：SSE 对话、会话记忆、配额与降级、全站月度预算；前端「小祥」已接入。长程任务 MVP 规划中（[ADR 0013](adr/0013-long-horizon-mvp-in-process-tasks.md)） |
| 链路追踪 | `agent/app/otel.py`、`src/main/resources/application-otel.properties` | OpenTelemetry（[ADR 0020](adr/0020-remove-langfuse-use-opentelemetry.md)） | Trace ID 和 JSON 日志已接入；配了 `OTEL_EXPORTER_OTLP_ENDPOINT`（Java 还要 `otel` profile）才导出，观测后端未选定。Langfuse 的代码（`agent/app/tracing.py`）和 `deploy/langfuse/` 仍在仓库里，ADR 0020 第 9 步的最后一项（删除）还没做 |
| 消息（可选） | `src/.../marketdata/kafka/`、`src/.../messaging/` | Kafka（spring-kafka）、RocketMQ（rocketmq-client）、PostgreSQL Outbox | 默认关闭，[ADR 0021](adr/0021-kafka-and-rocketmq.md) |

## 后端分层

包路径 `com.xinwei.kurumistock`：

| 包 | 职责 | 约定 |
|---|---|---|
| `controller` | HTTP 接口 | 只做参数绑定和权限检查（见 [security.md](security.md)），不写业务逻辑 |
| `service` | 业务逻辑、事务 | `@Transactional` 放在这一层 |
| `mapper` | SQL | MyBatis 注解 SQL；新代码改用 jOOQ（[ADR 0004](adr/0004-jooq-for-new-code.md)） |
| `model` | 表对应的实体、请求体 | 带 `userId` 的请求体加 `@UserOwned` |
| `security` | JWT、当前用户、归属校验；Agent 内部接口的安全链 | 见 [security.md](security.md) |
| `agent` | Agent 内部接口（`/internal/agent/v1/*`）：控制器、服务、jOOQ 仓储 | 只用 jOOQ；错误返回 Problem Details；`operationId` 就是工具名 |
| `jooq`（生成） | jOOQ 从表结构生成的代码，在 `target/generated-sources/jooq` | 不提交，见 [database.md](database.md#jooq) |
| `config` | MyBatis-Plus、OpenAPI 等配置 | |
| `provider` | 动态 SQL 拼装（MyBatis `@SelectProvider`） | |
| `marketdata` | 行情写入：逐笔回放、批量写 `market_tick` 和 `latest_quote`、分区维护 | 默认关闭，见 [ADR 0008](adr/0008-market-data-replay-and-tick-store.md) 和 [development.md](development.md#行情回放) |
| `marketdata.kafka` | 行情 Tick 的 Kafka 发布/消费：回放可以只发不收，另一个实例消费并调用 `TickWriter` | 默认关闭，见 [ADR 0021](adr/0021-kafka-and-rocketmq.md) |
| `messaging` | 业务事件：事件模型、Outbox 仓储与发布器、RocketMQ 生产者/消费者 | 新代码只用 jOOQ；默认关闭 |
| `notification` | 站内通知：消费 `OrderFilled` / `OrderCancelled` 写 `user_notification`，对外 `/api/notifications` | 只由消息消费者写，不参与业务事务 |
| `stats` | 个人每日交易统计：第二个消费组消费 `OrderPlaced` / `OrderFilled` / `OrderCancelled` 写 `user_trade_stat`，对外 `/api/stats/me/trade-daily` | 只由消息消费者写，不参与业务事务（[ADR 0023](adr/0023-mq-closed-loop.md)） |

接口清单不手写，由代码生成在 [api/openapi.yaml](api/openapi.yaml) 和 [api/agent-internal-v1.yaml](api/agent-internal-v1.yaml)（[ADR 0006](adr/0006-openapi-generated-from-code.md)）。

## 消息（可选，默认关闭）

两条链路互不转发，触发条件见 [ADR 0021](adr/0021-kafka-and-rocketmq.md)：

- **行情 Tick（Kafka）**：回放/实时源以 `app.marketdata.replay.mode=publish` 只发到 `market.tick.v1`（key 是 `symbol`）；另一个进程消费、批量调用 `TickWriter`，事务提交后才提交 offset。Kafka 消费并发固定为 1，因为 K 线写入要求单写入者（[ADR 0010](adr/0010-incremental-bars-in-tick-write.md)）。解析不了的消息是毒丸消息：转发到死信 topic `market.tick.v1.dlq`（原始 key/value + `x-original-*` 头），转发成功后这一批才提交 offset，转发失败则整批重投；写库失败**不是**毒丸消息，不 ack 也不进死信（[ADR 0023](adr/0023-mq-closed-loop.md)）。
- **业务事件（RocketMQ + Outbox）**：下单/成交/撤单在原有事务里往 `outbox_event` 写一行；后台发布器按顺序发到 `business_event_v1`，收到确认才标记已发布。两个消费组各订阅一部分事件、各自用 `consumed_event` 去重：通知组写 `user_notification`，统计组把它聚合成 `user_trade_stat`（[ADR 0023](adr/0023-mq-closed-loop.md)）。

两套都通过 `app.messaging.*` 开关控制（死信转发 `app.messaging.kafka.dead-letter-*`、第二个消费组 `app.messaging.rocketmq.stats-consumer-*`）；关闭时进程里没有客户端 bean，也不需要 broker。运行方式和本地验证见 [development.md](development.md#消息队列可选)，表结构见 [database.md](database.md#业务事件与站内通知消息)。

消息链路会传 W3C `traceparent`（[ADR 0022](adr/0022-message-trace-propagation.md)）：业务事件的父上下文在下单事务里存进 `outbox_event.trace_parent`，由发布器写进 RocketMQ 用户属性；Kafka 行情在 record header 里带 `traceparent`，转发死信时一并带上。消费端开 CONSUMER span 并沿用消息里的 `trace_id` 记日志，所以一次下单的 Trace 能查到通知和统计写库，一轮回放能查到写库批次。

## 一次请求怎么走

以「用户修改自己的一条持仓」`PUT /api/user_positions/{positionId}` 为例：

1. **JWT 过滤器**（Spring Security OAuth2 Resource Server）：校验签名和过期时间，没有令牌或令牌无效返回 401。
2. **路径规则**（`SecurityConfig`）：管理员路径要求 `ROLE_ADMIN`。
3. **`OwnershipInterceptor`**：路径变量、查询参数、`token` 请求头里的 `userId` 必须是本人，否则 403。
4. **`OwnershipBodyAdvice`**：`@UserOwned` 请求体里的 `userId` 为空时填成本人，填了别人则 403。
5. **方法安全**：处理方法上的 `@PreAuthorize("hasRole('ADMIN')")`。
6. **控制器**：`CurrentUser.requireOwned(...)` 查出这条持仓的所有者，不是本人返回 404。
7. **Mapper**：`UPDATE ... WHERE position_id = ? AND user_id = ?`，SQL 本身也限定了所有者。

## 长程任务（MVP：M0 评测底座代码完成，运行时未实现）

运行时的长程任务能力**尚未实现**；M0 评测与故障底座的代码已完成，真实服务 e2e 待验证。以下方向由 [ADR 0013](adr/0013-long-horizon-mvp-in-process-tasks.md)
和[长程任务实现计划](agent/long-horizon-plan.md)确定；现有行为仍以本文其余部分和
[Agent 设计摘要](agent/design.md)为准。

- 现在 `POST /v1/chat` 的一轮对话和 HTTP 连接绑定，断开即取消；长程任务 MVP 要在 Agent 进程内加
  任务注册表 + `asyncio` worker，让任务在连接断开后继续跑，并提供任务查询、事件重连（`Last-Event-ID` /
  `after` 游标）、取消和任务发现接口。
- MVP **不落库、不引入 checkpointer、不改表结构**：任务状态只在进程内存里，进程重启后运行中的任务
  标为 `interrupted`（明确失败）；多实例不支持。
- 身份不持久化：任务期间只在内存里持有本次请求的 JWT。Full 阶段若要跨重启恢复，由 Java 签发
  绑定 user/task/只读/期限的任务级受限令牌，不保存登录 JWT。
- 预算复用现有全站 `MonthlyBudget`，增加任务级预算和 per-call 准入；取消只承诺本地停止。
- M0 先建评测与故障底座：`evals` 的 `longrun` suite、流式 `eval_adapter`、FakeModel + 真实 PostgreSQL 的
  断线/重连/取消/预算耗尽故障场景，质量用例与故障用例分开报告。

## 前端结构

| 目录 | 内容 |
|---|---|
| `src/views/` | 页面：`dashboard/`、`trade/`（行情交易、持仓与订单、自选股、历史行情）、`assistant/`（智能助手）、`news/`、`forum/`、`messages/`（私信）、`notifications/`（通知中心）、`personal/`（待办、笔记、天气、意见反馈）、`admin/`（用户与权限、反馈处理、资讯源）、`auth/`、`errors/` |
| `src/api/` | 按领域封装的后端接口：`trading`、`community`、`personal`、`admin`、`notifications` |
| `src/components/ui/` | 通用组件：`KcPanel`（内容卡片）、`KcStat`（指标卡）、`KcAvatar`、`KcChange`（红涨绿跌）、`KcChart`（套好主题的 ApexCharts） |
| `src/core/services/` | `ApiService`（全局 axios 拦截器，自动带令牌、处理过期）、`JwtService`、`ProfileService`（公开资料）、`AgentService`（智能助手） |
| `src/stores/` | Pinia：`auth`（登录状态）、`theme`（浅色 / 深色 / 跟随系统） |
| `src/layouts/` | 布局外壳（Element Plus）：`AppLayout`（侧栏 + 顶栏）、`AuthLayout`（登录注册）、`SystemLayout`（错误页）；侧栏菜单在 `menu.ts` |
| `src/styles/` | 自己写的设计变量（`theme.scss`）和全局基础样式（`page.scss`）；不依赖 Bootstrap / Metronic |

前端不直连任何大模型，也不保存第三方 Key。前端的开发说明见 [frontend/README.md](../frontend/README.md)。

## 部署形态

- **本地开发**：`docker compose up -d` 起 PostgreSQL，`./mvnw spring-boot:run` 起后端，`npm run dev` 起前端。见 [development.md](development.md)。
- **生产**：尚未定型。前端构建产物（`frontend/dist`）应由 Nginx 等静态服务器托管，后端只提供 API；不要再把构建产物拷进 `src/main/resources/static`。
- **消息队列（可选）**：本地用 `docker compose --profile messaging up -d` 起单节点 Kafka 与 RocketMQ；生产部署默认不包含它们，要用时按可用性目标另配副本、持久化、权限和监控（单节点没有高可用）。
