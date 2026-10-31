# 架构

KurumiStock 是一个模拟炒股平台：Vue 前端 + Spring Boot 后端 + PostgreSQL，另有一个 Python 智能助手服务（Agent）。
本文描述**当前已经存在的部分**；Agent 的设计见 [agent/design.md](agent/design.md)，做出各项选择的理由见 [adr/](adr/)。

## 组成

```
浏览器 ── Vue 3 前端（frontend/，Vite 开发服务器 :5173）
   │  HTTP + JSON，Authorization: Bearer <JWT>
   ▼
Spring Boot 后端（src/，:8080）── PostgreSQL 16（schema: biz，Flyway 管理）
   ▲
   │  类型化内部 HTTP API（/internal/agent/v1/*，X-Service-Token + 用户 JWT）
Python Agent（agent/，:8000）── DeepSeek、Langfuse（deploy/langfuse/）
```

| 组件 | 目录 | 技术 | 状态 |
|---|---|---|---|
| 前端 | `frontend/` | Vue 3、Vite、Pinia、Element Plus | 运行中 |
| 后端 | `src/` | Java 21、Spring Boot 4.1、Spring Security、MyBatis-Plus、jOOQ | 运行中 |
| Agent 内部接口 | `src/.../agent/` | jOOQ，契约 `docs/api/agent-internal-v1.yaml` | 9 个只读接口 |
| 数据库 | `src/main/resources/db/` | PostgreSQL 16、Flyway | 运行中 |
| Agent 评测框架 | `agent/evals/` | Python 3.12、pytest | 运行中（CI 自检）；longrun 长程用例、FakeModel 故障驱动、任务模式 e2e（`EVAL_TASK_MODE=1`） |
| Agent 服务 | `agent/app/` | FastAPI、LangGraph | P1 只读 Agent（SSE 对话、会话记忆、配额与降级、全站月度预算）+ M2 长程任务（进程内任务注册表、`/v1/tasks`、事件重连/取消、JWT 过期、优雅退出）；M3 任务级 Langfuse trace |
| 链路追踪 | `deploy/langfuse/` | 自托管 Langfuse v4 | 可部署，P1 接入 |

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

接口清单不手写，由代码生成在 [api/openapi.yaml](api/openapi.yaml) 和 [api/agent-internal-v1.yaml](api/agent-internal-v1.yaml)（[ADR 0006](adr/0006-openapi-generated-from-code.md)）。

## 一次请求怎么走

以「用户修改自己的一条持仓」`PUT /api/user_positions/{positionId}` 为例：

1. **JWT 过滤器**（Spring Security OAuth2 Resource Server）：校验签名和过期时间，没有令牌或令牌无效返回 401。
2. **路径规则**（`SecurityConfig`）：管理员路径要求 `ROLE_ADMIN`。
3. **`OwnershipInterceptor`**：路径变量、查询参数、`token` 请求头里的 `userId` 必须是本人，否则 403。
4. **`OwnershipBodyAdvice`**：`@UserOwned` 请求体里的 `userId` 为空时填成本人，填了别人则 403。
5. **方法安全**：处理方法上的 `@PreAuthorize("hasRole('ADMIN')")`。
6. **控制器**：`CurrentUser.requireOwned(...)` 查出这条持仓的所有者，不是本人返回 404。
7. **Mapper**：`UPDATE ... WHERE position_id = ? AND user_id = ?`，SQL 本身也限定了所有者。

## 长程任务（M2 已实现）

运行时的长程任务能力**已实现并合并**（M2-A PR #44、M2-B PR #46）：`agent/app/tasks.py` 是进程内任务注册表 +
`asyncio` worker（状态机、事件 seq、取消、JWT 过期、幂等、并发、优雅退出），`agent/app/task_api.py` 把注册表
暴露成 `/v1/tasks` 的 HTTP/SSE 接口（`POST`、`GET`、`GET …/events`、`DELETE`、`GET` 列表）。`/v1/chat` 的同步语义
（断开即取消）不变，两条路径共用 `app/runner.py` 里的 `TurnRunner`。

- 任务**不落库、不引入 checkpointer、不改表结构**：任务状态只在进程内存里，单实例；进程重启后不恢复，
  优雅退出时 running/queued 任务标 `interrupted`（明确失败）。事件带严格递增 `seq`，客户端断开后可用
  `Last-Event-ID`（或 `after`）在进程存活期内重连回放，不会丢事件或重复。
- 身份不持久化：运行期间只在内存里持有本次请求的 JWT，进入终态或取消后立即丢弃；任务 deadline 不超过
  JWT 剩余有效期，JWT 过期后任务以 `failed` + `auth_expired` 结束（不重试）。跨用户访问一律 404。
  Full 阶段若要跨重启恢复，由 Java 签发绑定 user/task/只读/期限的任务级受限令牌，不保存登录 JWT。
- 预算复用现有全站 `MonthlyBudget`，任务每段模型消耗都计入；取消只承诺**本地**停止（上游是否计费不保证）。
- 任务总开关 `AGENT_TASKS_ENABLED` 默认 `false`（灰度），关闭时 `/v1/tasks*` 一律 404 `tasks_disabled`；
  同会话同时只允许一个活动任务，并发/每用户上限由 `AGENT_TASK_*` 控制。
- 观测（M3-1）：每个任务一个 Langfuse `agent_task` trace，记录排队/执行时长、取消延迟、token/费用、
  工具调用数和失败原因。接口、事件与状态的详细契约见 [agent/README.md](../agent/README.md#任务接口m2)，
  决策见 [ADR 0013](adr/0013-long-horizon-mvp-in-process-tasks.md)。

## 前端结构

| 目录 | 内容 |
|---|---|
| `src/views/` | 页面：`auth/`（登录注册）、`errors/`、`forum/`、`chat/`、`news/`（RSS 源、抓取记录、文章）、`crafted/finance/`（行情与交易）、`users/`、`Weather/`、`project_todo/` |
| `src/core/services/` | `ApiService`（全局 axios 拦截器，自动带令牌、处理过期）、`JwtService`、`ProfileService`（公开资料） |
| `src/stores/` | Pinia：`auth`（登录状态）、`theme`（浅色 / 深色 / 跟随系统） |
| `src/layouts/` | 布局外壳（Element Plus）：`AppLayout`（侧栏 + 顶栏）、`AuthLayout`（登录注册）、`SystemLayout`（错误页）；侧栏菜单在 `menu.ts` |
| `src/styles/` | 自己写的全局样式和设计变量（`theme.scss`） |

前端不直连任何大模型，也不保存第三方 Key。前端的开发说明见 [frontend/README.md](../frontend/README.md)。

## 部署形态

- **本地开发**：`docker compose up -d` 起 PostgreSQL，`./mvnw spring-boot:run` 起后端，`npm run dev` 起前端。见 [development.md](development.md)。
- **生产**：尚未定型。前端构建产物（`frontend/dist`）应由 Nginx 等静态服务器托管，后端只提供 API；不要再把构建产物拷进 `src/main/resources/static`。
