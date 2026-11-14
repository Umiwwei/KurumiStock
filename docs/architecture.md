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
| Agent 内部接口 | `src/.../agent/` | jOOQ，契约 `docs/api/agent-internal-v1.yaml` | 11 个只读工具接口（`agent/evals/tools.yaml` 里 `kind: read`）+ 4 个创建待确认操作的写工具接口（P4，写开关 `AGENT_WRITES_ENABLED` 默认关闭）+ 记忆读写 2 个服务接口（P3，不是模型工具） |
| 数据库 | `src/main/resources/db/` | PostgreSQL 16、Flyway | 运行中 |
| Agent 评测框架 | `agent/evals/` | Python 3.12、pytest | 运行中（CI 自检）；M0 长程/故障底座代码完成（e2e 待验证） |
| Agent 服务 | `agent/app/` | FastAPI、LangGraph | P1 只读 Agent：SSE 对话、会话记忆、配额与降级、全站月度预算；前端「小祥」已接入。长程任务 M0–M2（任务限额与预算、续写、`/v1/tasks` 接口）已合并，接口默认关闭（[ADR 0013](adr/0013-long-horizon-mvp-in-process-tasks.md)、下文「长程任务」） |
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

## 长程任务（M0–M2 已合并，M3 未合并；任务接口默认关闭）

边界决策见 [ADR 0013](adr/0013-long-horizon-mvp-in-process-tasks.md)、[ADR 0014](adr/0014-long-horizon-d1-d3-confirmed.md)，持久化部分由 [ADR 0024](adr/0024-agent-runtime-event-log-and-delegation.md)（提议中）部分取代；阶段拆解见[长程任务实现计划](agent/long-horizon-plan.md)。

- **已实现**：M0 评测与故障底座（代码完成，真实服务 e2e 待验证）；M1 任务级限额、预算、纯文本续写、工具结果压缩；M2 进程内任务注册表（`agent/app/tasks.py`）和任务接口（`agent/app/task_api.py`）：`POST /v1/tasks`、`GET /v1/tasks`、`GET /v1/tasks/{taskId}`、`GET /v1/tasks/{taskId}/events`（SSE，`Last-Event-ID` / `after` 游标重连）、`DELETE /v1/tasks/{taskId}`。任务在客户端断开后继续跑，同会话同时只有一个活动任务。
- **默认关闭**：`AGENT_TASKS_ENABLED=false`，关闭时所有 `/v1/tasks*` 返回 404 `tasks_disabled`。`POST /v1/chat` 的一轮对话仍和 HTTP 连接绑定，断开即取消。
- **持久化（ADR 0024）**：配了 `AGENT_DB_URL` 时，交互事件和任务投影写进独立的 `agent_runtime` schema（迁移入口 `python -m app.journal_migrate`，不进 Java 的 Flyway / jOOQ）；发布配置 `production` / `candidate-go` 必须配置它。重启后可以查看历史、回放任务；带任务授权的 `/v1/tasks` 任务会按 checkpoint 自动恢复（ADR 0029 F2，条件和原因码见 [runtime-operations.md](agent/runtime-operations.md#重启后的任务恢复)），其余运行中的任务标为 `interrupted`；不持久化任何用户或委托令牌。没有配置 `AGENT_DB_URL` 的开发环境，会话和任务仍只在进程内存里。
- **用户日额度持久化（ADR 0029 F3）**：每次模型调用前在 `agent_runtime.usage_daily` 预留、调用后结算，重启后不清零；频率限制和熔断仍在进程内存。
- **没有实现**：多实例（租约转移、共享月预算）。
- **M3**（任务级观测、长程质量用例、e2e 任务模式与文档）在 PR #48 里，还没有合并。
- 预算复用全站 `MonthlyBudget`，增加任务级预算和 per-call 准入；取消只承诺本地停止。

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
- **单机部署栈**：仓库提供 `deploy/app/`（docker compose，默认 `AGENT_RELEASE_PROFILE=production`），是否已在真实服务器上线这里不记录。内容：PostgreSQL（pgvector）、Java 后端（`prod` 配置）、Agent API（持久日志、RAG 和记忆开启）、独立检索服务、前端 nginx（同源反代 `/backend/`、`/agent/`）、定时新闻入库、可选的 MCP 只读适配器；只开 nginx 一个端口，默认绑 `127.0.0.1:8088`，TLS 交给宿主机反代或云负载均衡。见 [deploy/app/README.md](../deploy/app/README.md)。观测后端（Trace、指标、日志存哪里）还没选定（[ADR 0020](adr/0020-remove-langfuse-use-opentelemetry.md) 第 8 条），多实例部署未设计。前端构建产物（`frontend/dist`）由 nginx 容器托管，不要把构建产物拷进 `src/main/resources/static`。
- **消息队列（可选）**：本地用 `docker compose --profile messaging up -d` 起单节点 Kafka 与 RocketMQ；生产部署默认不包含它们，要用时按可用性目标另配副本、持久化、权限和监控（单节点没有高可用）。
