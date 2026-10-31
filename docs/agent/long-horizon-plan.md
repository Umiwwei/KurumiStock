# 长程任务实现计划（v1.3，M2 已合并、M3 验收更新）

- 状态：v1.3；P-1 文档、ADR 0013、M0、M1 与 **M2 已合并**；M3-1（观测）与 M3-2（长程质量用例、e2e 任务模式、文档与费用记录）在同一分支 `feature/agent-long-horizon-m3` 完成
- 审阅：Codex（gpt-6.1-sol，read-only）2026-10-31，完整意见见 [Codex 审阅记录](long-horizon-plan-codex-review.md)；M1/M2/M3 各 PR 另按 AGENTS.md 走 DeepSeek 审阅，记录见对应 PR
- 基线：**origin/main `0d82979`**（M2-B / PR #46 合并后；计划制定时的旧基线是 `2c37967`，M0 时的基线是 `6355652`）
- 当前工作区：`feature/agent-long-horizon-m3`（从 `0d82979` 新建，含本计划的 M3 状态更新、3 条 longrun 用例、e2e 任务模式与文档）
- 相关：[设计摘要](design.md)、[ADR 0002](../../docs/adr/0002-python-agent-service.md)、[ADR 0003](../../docs/adr/0003-typed-internal-api-mcp-external-only.md)、[ADR 0013](../../docs/adr/0013-long-horizon-mvp-in-process-tasks.md)、[ADR 0014](../../docs/adr/0014-long-horizon-d1-d3-confirmed.md)、[agent/README.md](../../agent/README.md)

## 0. 结论与分档

长程任务要补的是**运行时状态、可恢复执行、任务编排**，不是单纯调大 8 次工具 / 4096 输出。Codex 审阅后，把方案拆成两档，避免第一版同时背上数据库、checkpoint、跨重启身份和迁移所有权四个高风险点：

| 档位 | 范围 | 不做什么 |
|---|---|---|
| **MVP（建议先做）** | 任务与 HTTP 生命周期解耦（进程存活期内断线继续、重连）、单轮加深、可取消、质量与故障可评测 | 不落库、不引入 checkpointer、不做跨重启恢复（重启后任务标 `interrupted`）、不改表结构 |
| **Full（第二阶段）** | 任务状态持久化、LangGraph checkpoint、重启恢复、多 worker、任务级授权 | 仍不做 P4 写操作；多实例共享额度按部署需求再定 |

> 这样 MVP 可以先交付「长任务能跑完、断线不丢、能取消」，Full 再解决「重启后继续」这个真正昂贵的部分。
>
> **2026-11-01 更新**：MVP 的运行时已经落地——进程内任务注册表 + `/v1/tasks` 全套接口随 M2 合并（PR #44、#46），
> M3 补上观测、长程用例和任务模式 e2e。下面 §1 的「现状约束」保留计划制定时的事实记录，当前行为以
> [agent/README.md](../../agent/README.md) 和 [design.md](design.md) 为准。

## 1. 基线与现状（以 origin/main 为准）

| 事实 | 依据 |
|---|---|
| 原工作区 HEAD `edc3f4f` 已落后；已从 `origin/main` 新建 `feature/agent-long-horizon`，并快进到 `2c37967` | main 上有 #21 配额、#22 e2e、#23 前端、#28 行情读取迁移、#29 新闻前端、#30 月度预算、#31 管理员方法安全、#32 检索评测集、#33 持仓市值与限价单记录 |
| P1 功能已完成；退出条件是真实服务上 12 条可运行冒烟用例 3/3 通过 + Actions secret | [design.md:32](design.md#L32)（origin/main 版本） |
| 全站月度预算已实现：`agent/app/budget.py`，`AGENT_STATE_DIR/budget.json` 文件持久化，每次模型调用前检查，管理员 `GET /v1/budget` | [budget.py](../../agent/app/budget.py)、[main.py](../../agent/app/main.py) |
| **M2 已合并**：`TurnRunner` 从 `ChatService` 抽出（PR #44），进程内任务注册表 + `/v1/tasks` 全套接口（PR #46）。`AGENT_TASKS_ENABLED` 默认 false；事件带 `id: <seq>`，`Last-Event-ID`/`after` 回放、取消、JWT 过期 `auth_expired`、优雅退出 `interrupted` 都已实现并有契约测试 | [runner.py](../../agent/app/runner.py)、[tasks.py](../../agent/app/tasks.py)、[task_api.py](../../agent/app/task_api.py)、[agent/README.md](../../agent/README.md#任务接口m2) |
| **M3 在本分支完成**：任务级 Langfuse trace（`Tracer.task`，见 `app/tracing.py`、`app/tasks.py`）；longrun 用例从 1 条扩到 3 条；`eval_adapter` 增加任务模式 `create_tasks()`（`/v1/tasks` + 事件流 + `EVAL_TASK_RECONNECT_AFTER` 断线重连），`evals/e2e.sh` 支持 `EVAL_TASK_MODE=1` | [eval_adapter.py](../../agent/app/eval_adapter.py)、[e2e.sh](../../agent/evals/e2e.sh)、[longrun 用例](../../agent/evals/cases/longrun/) |
| e2e 适配器已是真正的流式读取（M0）：`/v1/chat` 路径可主动断开/会话级重连/取消；M3-2 新增任务模式（`POST /v1/tasks` + `GET …/events`，`Last-Event-ID` 重连） | [eval_adapter.py](../../agent/app/eval_adapter.py) |
| 前端已接入任务接口（M2-C / PR #47）：创建任务、事件 ID + 断线重连、取消、刷新后经任务列表恢复；`tasks_disabled` 时自动回退 `/v1/chat` | [AgentService.ts](../../frontend/src/core/services/AgentService.ts)、[Chat.vue](../../frontend/src/views/crafted/Financial/Chat.vue) |
| 新分支 `feature/agent-long-horizon-m3` 实测（2026-11-01）：`pytest -q` **384 passed**（设 `EVAL_DB_URL`）；`evals check --db` **31 条用例**（longrun 3 / tools 20 / redteam 8）、232 条检索标注、通过 | 本地验证，见 §8 |
| 行情读取迁移已通过 PR #28 合并进 main（ADR 0011），已处理 `latest_quote`、`market_bar_1d`、时区、volume 类型；`turnoverRate` 在新表没有，固定为空 | [ADR 0011](../../docs/adr/0011-market-readers-on-new-tables.md)、[MarketRepository.java](../../src/main/java/com/xinwei/kurumistock/agent/MarketRepository.java) |
| 追踪使用 main 的原生 `user.id` / `session.id` 字段；之前未提交的「改回 metadata」回退已核实不符合事实并丢弃 | `agent/app/tracing.py`；`pytest tests/test_app_tracing.py` 5 passed |

**现状约束（已核对，v1 的几处措辞已修正）**

| 约束 | 说明 |
|---|---|
| 单轮 8 次工具调用、4096 输出 token（含工具调用响应） | [turn.py:29](../../agent/app/graph/turn.py#L29)、[turn.py:75](../../agent/app/graph/turn.py#L75) |
| 8 次用完后**不是直接结束**，而是再做一次不带工具的模型调用来作答 | [turn.py:78](../../agent/app/graph/turn.py#L78)、[turn.py:84](../../agent/app/graph/turn.py#L84) |
| 16k 字是**每次构造模型输入时**的历史裁剪，不是会话存储容量；会话只保留最近 10 轮 | [chat.py:64](../../agent/app/chat.py#L64)、[memory.py:32](../../agent/app/memory.py#L32) |
| 模型 60s 是 SDK 客户端超时配置，不是任务 deadline；Java 10s 且 GET 会重试一次 | [model.py:96](../../agent/app/model.py#L96)、[config.py:22](../../agent/app/config.py#L22)、[client.py:60](../../agent/app/kurumi/client.py#L60) |
| `/v1/chat` 仍是同步语义（断开即取消）；后台任务是进程内注册表 + `asyncio` worker，不落库、不跨重启（M2 已实现） | [tasks.py](../../agent/app/tasks.py)、[chat.py](../../agent/app/chat.py)、[api.py](../../agent/app/api.py) |
| 会话、用户日额度、频率、熔断、任务状态在进程内；全站月预算在文件里（单实例） | [memory.py](../../agent/app/memory.py)、[quota.py](../../agent/app/quota.py)、[budget.py](../../agent/app/budget.py) |
| 只有 9 个只读工具；P4 写操作未实现 | [契约](../../docs/api/agent-internal-v1.yaml)、[v1.md](../../agent/app/prompts/system/v1.md#L13) |
| 每次工具调用都要转发用户 JWT；MVP 任务运行期间只在内存里持有 JWT（Full 跨重启恢复没有可用身份） | [auth.py](../../agent/app/auth.py)、[registry.py](../../agent/app/tools/registry.py#L82)、[tasks.py](../../agent/app/tasks.py) |

## 2. 非目标（本计划不做）

- P4 写操作、确认卡片、幂等键、审计日志（单独立项）；
- P2 RAG、P3 长期记忆、对外 MCP；
- 多 Agent 编排、定时任务/盯盘、通用 web/文件/代码工具；
- MVP 阶段的多实例、跨重启恢复、数据库表结构变更。

## 3. 需要拍板的决策（含 Codex 阻塞项）

| 编号 | 决策 | 建议 | 说明 / 代价 |
|---|---|---|---|
| D1 | MVP 还是直接做 Full | **先 MVP**（已确认，见 [ADR 0014](../adr/0014-long-horizon-d1-d3-confirmed.md)） | Full 的四个高风险点（身份、状态存储、迁移隔离、恢复协议）不适合和长任务功能一起上 |
| D2 | 跨重启恢复的身份（B1） | MVP 不做；Full 由 **Java 签发任务级受限令牌**（绑定 user、task、只读、期限）。已确认，见 [ADR 0014](../adr/0014-long-horizon-d1-d3-confirmed.md) | 不能把登录 JWT 写进 DB/checkpoint；重启后只有 `user_id` 无法调 Java |
| D3 | 状态存储与迁移入口（B2） | Full 用**独立 Agent schema/库 + 独立迁移入口**；备选：`agent_*` 表放 `biz` 但明确由 Agent 服务拥有、jOOQ 排除。已确认，M1/M2 不动存储，见 [ADR 0014](../adr/0014-long-horizon-d1-d3-confirmed.md) | 现有 `db/migration` 同时被运行时 Flyway 和 jOOQ codegen 的 Flyway 使用；直接加 `CREATE SCHEMA agent` 会污染 codegen 的库，且与 ADR 0007 的隔离承诺冲突 |
| D4 | checkpoint（D2 细节） | Full 用锁定版本的 `AsyncPostgresSaver`；单一迁移权威；每个连接设置 `search_path`；显式类型允许列表，禁止 pickle；删除会话时清理 thread | 运行角色不能建表；saver 自己维护 `checkpoint_migrations`；不要把 saver 的 DDL（含 `CREATE INDEX CONCURRENTLY`）塞进普通 Flyway 事务脚本 |
| D5 | 恢复协议（B3） | Full 先写故障窗口表：原始输入、预算、deadline、version 先落库；每次外部调用有 attempt id；租约转移用递增 epoch，旧 epoch 不能再写状态/事件/checkpoint；最终消息幂等收尾 | 「接上 checkpoint」不等于「可安全恢复」；delta 已发出、usage 未落库、checkpoint 完成但任务未收尾都是窗口 |
| D6 | 预算（B4） | **复用现有 `MonthlyBudget`**，不新造月度预算；增加任务级预算和 per-call 准入；Full 再把用户日 token/任务用量持久化 | 现有月度预算已覆盖全站人民币上限；只是文件持久化、单实例锁，多进程前要换共享存储 |
| D7 | 自动续写（B5） | 只对**纯文本** `finish_reason=length` 续写；工具参数被截断的一律丢弃/重试，绝不执行半截调用；一次逻辑任务只有一个终结事件；`/chat` 的 3 个 stop 值保持不变 | 避免把供应商扩展当通用 OpenAI 行为 |
| D8 | 取消语义（B6） | 「2 秒内停止」只承诺**本地**停止：取消协程、关闭上游流、不再发起新调用；上游已开始的模型调用是否计费不可保证 | 模型客户端超时 60s，边界轮询无法保证 2 秒 |
| D9 | 并发与幂等 | **已完成（M2-B / PR #46）**：同一会话同时只允许一个活动任务；同用户 queued/running 上限；`POST /v1/tasks` 支持 `Idempotency-Key`，**作用域为 (user_id, endpoint)**：同一 key 不同请求体返回 409，命中缓存前必须校验 userId（不能按全局 key 共享响应）；提供任务列表/发现接口 | 否则两个任务会争 `message.seq`，且 202 响应丢失后重试会重复计费；全局 key 还可能导致跨用户拿到别人的 taskId |

## 4. 数据模型（仅 Full 阶段，草图）

```sql
-- 独立 schema/库；由独立迁移入口管理，不进入 jOOQ codegen 的 db/migration
agent.conversation(conversation_id uuid PK, user_id bigint, created_at, updated_at, deleted_at)
agent.message(message_id bigint PK, conversation_id uuid, seq int, role text, content text,
              usage_input int, usage_output int, prompt_ref text, created_at,
              UNIQUE(conversation_id, seq))
agent.task(task_id uuid PK, conversation_id uuid, user_id bigint,
           status text, stage text, plan jsonb, partial_answer text, error_code text,
           attempt int, epoch bigint, lease_until timestamptz, worker_id text,
           input_tokens int, output_tokens int, deadline_at timestamptz,
           idempotency_key text, created_at, started_at, finished_at,
           UNIQUE(user_id, idempotency_key))
agent.task_event(task_id uuid, seq bigint, kind text, payload jsonb, created_at,
                 PRIMARY KEY(task_id, seq))
agent.usage_daily(user_id bigint, day date, tokens bigint, PRIMARY KEY(user_id, day))
```

约束：

- 任务所有权：`task.user_id = conversation.user_id`；所有查询/事件/取消/删除都按 JWT 的 userId 过滤，别人的 taskId 一律 404。
- checkpoint 表由 saver 独占管理；Flyway 与 saver 不能各管一半，二选一并在 ADR 写明。
- 工具结果会进 checkpoint（持仓、余额等），必须定义「限期执行快照」语义：保留期、删除级联、恢复时的数据新鲜度（复用/重查/提示过期）。
- 保留期建议：运行时数据 30 天，与 P4 审计 180 天分开；`DELETE /v1/conversations/{id}` 级联清理消息、任务、事件、checkpoint。
- **与现有文档冲突需决策**：[database.md:110](../../docs/database.md#L110) 目前写「Agent 的待确认操作、审计日志、用量统计放 `biz` schema」，与本方案的独立 schema 不一致，需在 ADR 中统一。

## 5. API 与事件（MVP 即需要）

以下为 M2 已合并的**实际契约**（细节与示例见 [agent/README.md](../../agent/README.md#任务接口m2)）。任务总开关
`AGENT_TASKS_ENABLED` 默认 `false`；关闭时所有 `/v1/tasks*` 一律 404 `{"code": "tasks_disabled"}`。身份仍是
Java 签发的 JWT；任务不存在或不属于当前用户一律 404 `task_not_found`，不泄露存在性。

| 接口 | 行为 |
|---|---|
| `POST /v1/tasks` | 请求体 `{message: 1..2000 字, conversationId?: 32 hex}`，可选 `Idempotency-Key`（去空白 1..128 字符，超长 400 `invalid_idempotency_key`）。准入顺序同 `/v1/chat`（熔断 503 `agent_unavailable` → 全站月预算 503 `budget_daily_exhausted`/`budget_monthly_exhausted` → 频率/日额度 429，均带 `Retry-After`）。成功 **202** `{taskId, conversationId, status}`；同会话已有活动任务 409 `conversation_busy`；幂等冲突 409 `idempotency_conflict`（幂等重放返回原任务、仍 202）；每用户活动任务上限 429 `task_limit_exceeded`；请求体校验失败 422 |
| `GET /v1/tasks/{taskId}` | 任务快照：`taskId`、`conversationId`、`status`、`answer`（终态后是最终回答）、`stop`、`errorCode`、`usage`、`toolCalls`、`lastEventSeq`、`createdAt`、`startedAt`、`finishedAt`、`cancelRequested`（`createdAt`/`startedAt`/`finishedAt` 是 epoch 秒，`cancelRequested` 是布尔） |
| `GET /v1/tasks` | 任务发现：`status`（`queued`/`running`/`completed`/`failed`/`cancelled`/`interrupted`/`active`/`all`，默认 `active`）、`limit`（1..50，默认 20）、`cursor`；返回 `{"items": [summary...], "nextCursor": str\|null}`，`summary` 不含答案正文。非法 status 400 `invalid_status`、非法 cursor 400 `invalid_cursor` |
| `GET /v1/tasks/{taskId}/events` | SSE。第一条固定是 `snapshot`（没有 `id:` 行）：`taskId`、`conversationId`、`status`、`partialAnswer`、`lastEventSeq`（精确回放边界）、`usage`、`toolCalls`、`error`；之后只发 `seq > after` 的已存事件（每条 `id: <seq>`），再切实时。`after` query 优先于 `Last-Event-ID` 请求头；非法/负数/非整数按 0 从头回放。空闲 `AGENT_HEARTBEAT_S`（默认 15s）发 SSE 注释 `: ping`。每用户并发连接上限 429 `too_many_streams`。已终态任务回放完立即关闭 |
| `DELETE /v1/tasks/{taskId}` | 请求取消：活动任务 **202** `{taskId, status: "cancelling"}`；已 cancelled/interrupted 幂等返回 200；completed/failed 409 `task_not_cancellable` |
| `POST /v1/chat` | 保留同步语义（断开即取消），**M2 不改事件/错误码**（没有新增 `taskId`）；stop 仍只有 `answered`/`output_limit`/`filtered` |
| `GET /v1/quota`、`GET /v1/budget` | 保持现状，复用 `MonthlyBudget` |

SSE 约定：

- 每条实时/回放事件带 `id: <seq>`，seq 严格递增、不重复；`snapshot` 没有 `id:`，`lastEventSeq` 是回放边界的精确值，之后只发 `seq > N`。
- 任务事件的类型：`progress`、`meta`、`delta`、`tool_call`、`tool_result`、`done`、`error`。第一个带 seq 的事件是注册表的 `progress`（seq=1），`meta` 是执行核心的第一个事件，**不要假设 `meta` 一定是第一条**。
- `progress` 事件字段：`status`、`step`、`toolCalls`、`usedTokens`、`limitTokens`、`elapsedMs`。M2 的 `usedTokens` 固定 0；M3-1 的真实 token/费用在 Langfuse 任务 trace 里（见 [agent/README.md](../../agent/README.md#任务观测m3-1)）。
- `done.stop` 仍是 `answered`/`output_limit`/`filtered`；任务级 token/墙钟预算用 SSE `error`（`task_budget_exhausted`/`task_timeout`），不写进 `done.stop`。
- 任务终态映射：`done` → `completed`；`error(cancelled)` → `cancelled`；`error(interrupted)` → `interrupted`；其他 `error` → `failed` + `errorCode`（`model_error`/`agent_unavailable`/`budget_*`/`task_budget_exhausted`/`task_timeout`/`auth_expired`/`internal`）。
- 终态事件（`done` 或 `error`）一定是最后一条；发出后连接关闭。慢客户端用 `Last-Event-ID` 重连补齐，重连回放只回放本人任务的已存事件。

## 6. 阶段与 PR（MVP）

### P-1 基线对齐（已完成，无功能代码）

- 分支已从 `origin/main 2c37967` 快进对齐；Agent 套件实测见 §1（设 `EVAL_DB_URL` 181 passed，不设 175 passed / 6 skipped），`ruff`、`evals check --db` 通过；后端、前端、行情工具和 e2e 在第一个代码 PR（M0）前补跑。
- tracing 回退已丢弃，工作区无代码改动；无需再处理。
- 已更新 [design.md](design.md)、[architecture.md](../../docs/architecture.md) 的 Agent 状态与路线，把长程任务作为新阶段；新增 [ADR 0013](../../docs/adr/0013-long-horizon-mvp-in-process-tasks.md)（MVP 范围）。ADR 0011/0012 已在 main（#28/#33），本工作用 0013，合并前仍按 main 复核编号。

**验收**：文档 PR 按 AGENTS.md 免 CI；首个代码 PR 前四套检查全绿，基线数字记录在 PR 描述里。

### M0 评测与故障测试底座（3–4 人日）

- 状态：**已完成并合并（PR #36）**：schema/runner 扩展（longrun、超时、失败用量、分 suite 汇总/门禁）、流式 `eval_adapter`（断线/会话级重连/取消）、FakeModel + 真实 PostgreSQL 故障驱动（断线/重连/取消/预算耗尽，重启显式跳过）；质量与故障报告分开。真实服务 e2e 在 M1/M3 的验收里已经跑过（见 §8）。

- 扩展 [schema.py](../../agent/evals/schema.py)：`suite` 增加 `longrun`（或先用 tag 分组）；`Transcript` 增加 task status、turn 结果、恢复次数、事件一致性、部分费用；`Expect` 增加 stop 原因、任务状态、用量上限等断言。
- 扩展 [runner.py](../../agent/evals/runner.py)：超时、失败时的用量、分 suite 汇总与门禁。
- 扩展 [eval_adapter.py](../../agent/app/eval_adapter.py)：真正的流式读取、主动断开/重连、取消、受控重启钩子；不能再用 `http.post` 全量读取。
- 独立 FakeModel + 真实 PG 的故障测试驱动：不断言「模型质量」，只断言运行时行为（断线/取消/预算/恢复）。

**验收**：能写出并跑通「断线重连」「取消」「预算耗尽」三个失败场景；质量用例与故障用例分开报告。

### M1 限额、预算、续写与压缩（5–7 人日）

- 状态：**已完成并验收（2026-11-01，本机时钟）**：M1-A 限额/预算（#38）、M1-B 纯文本续写（#39）、M1-C 工具结果压缩（#40）已合并。
  真实 Key 验收（模型 `deepseek-flash`，用例提交 `93c9f10`，命令 `evals/e2e.sh --suite longrun --require-suite longrun`，
  需要 `EVAL_DB_URL` + `DEEPSEEK_API_KEY`，费用按 `MODEL_PRICE_*` = 2.16 / 0.216 / 4.32 元/百万 token 估算）：
  长任务用例 [`longrun/portfolio-review-001`](../../agent/evals/cases/longrun/portfolio-review.yaml) **1/1 通过**
  （多步工具调用、浮盈合计 200 元、事件一致性），输入 4147 / 输出 808 / 缓存命中 3328 token，估算约 **¥0.006**；
  同分支 e2e 冒烟 12/12 通过（输入 115925 / 输出 7638 / 缓存命中 103424 token，估算约 ¥0.082）。
  **覆盖边界**：这条真实 Key 用例没有触发续写和预算耗尽，它们仍由 FakeModel 用例覆盖
  （`test_length_is_continued_until_the_task_output_budget_is_used`、`test_turn_stops_when_output_budget_is_used_up`、
  `test_task_total_token_budget_ends_with_error` 等）；longrun 不在 `--smoke` 集合里，该用例 `runs: 1`（一次性验收，不算 pass^k），
  发布前用 `--require-suite longrun` 复跑。
  20 次工具调用用例已补。进入 M2 的门已满足。

- 统一 `AGENT_MAX_TOOL_CALLS` 的语义为「单任务」上限（默认 8，逐步到 32），单次模型响应上限保持 4096；新增任务级输出/token/墙钟预算。
- 接入现有 `MonthlyBudget`（不要重复造月度预算），per-call 准入沿用 `BudgetedModel`；任务每段消耗都计入。
- 自动续写：仅纯文本 `length`；工具参数截断丢弃；续写指令不写入会话记忆；未知 finish reason/空流不能默认 answered。
- 结构化工具结果压缩：按字段裁剪而不是截断 JSON；保持 tool_call/tool_result 配对；压缩也要计入费用。历史 16k 裁剪不能把长回答整段丢掉。
- **验收**：FakeModel 覆盖 20 次工具调用、续写到 16k、预算耗尽；真实 Key 跑一条长任务用例，记录质量/费用，作为继续 M2 的门。

### M2 进程内后台任务 + 任务 API（5–7 人日）

- 状态：**已完成并合并（2026-11-01）**：M2-A `TurnRunner` 从 `ChatService` 抽出（PR #44，`/v1/chat` 行为不变）；
  M2-B 进程内任务注册表 + `/v1/tasks` 全套接口（PR #46）；M2-C 前端任务接入（PR #47，任务创建/事件 ID + 重连/
  取消/刷新恢复，`tasks_disabled` 时回退 `/v1/chat`）。
- 实现要点（均已落地）：
  - `TurnRunner` 从 `ChatService` 中拆出，同步 `/v1/chat` 与后台任务共用同一执行逻辑（PR #44）。
  - 进程内任务注册表 + `asyncio` worker：任务不依赖 HTTP 生命周期；事件带 seq，进程存活期内支持重连；取消；任务发现；同会话单活动任务；`Idempotency-Key`（PR #46）。
  - 身份：任务运行期间在内存里持有本次请求的 JWT，**不落盘**，也不写入日志、异常、评测记录、Langfuse/追踪或崩溃转储；任务 deadline 不得超过 JWT 剩余有效期，JWT 过期即任务转 `failed`（`auth_expired`、不重试）；进入终态或取消后立即丢弃该 JWT 引用。进程崩溃后不承诺恢复；优雅关闭时尽力把 running 任务标 `interrupted` 并通知已连接客户端。
- 验收结果（契约测试 + 本机真实服务）：
  - 断开 3 秒后用 `Last-Event-ID` 重连：先收到 `snapshot`，之后只收到缺失事件，不重复、不丢终态（`tests/test_app_task_api.py` 的协议测试用真实 FastAPI + 慢模型覆盖）；
  - 取消：`DELETE` 后 2 秒内任务转 `cancelled`，之后不再发起新的模型/工具调用（只承诺本地停止，上游是否计费不保证）；
  - 跨用户：用户 B 对 A 的 `GET`/事件流/`DELETE` 一律 404 `task_not_found`；
  - 同会话第二个任务 409 `conversation_busy`；每用户活动任务上限 429 `task_limit_exceeded`；
  - JWT 过期：任务 `failed` + `errorCode=auth_expired`，过期后不再发起调用、不重试；
  - 优雅退出：running/queued 标 `interrupted` 并通知已连接客户端，不跨重启恢复；
  - `/v1/chat` 现有测试全过，事件类型/顺序/错误码/限额/追踪/计费不变。
- 前端（M2-C，已合并 PR #47）：任务创建、进度/工具步骤、事件 ID + 重连、取消、刷新后通过任务列表恢复；
  GET SSE 用带鉴权头的 fetch（不能换成不带鉴权头的原生 EventSource）；`AGENT_TASKS_ENABLED` 仍默认 `false`，
  关闭时前端自动回退 `/v1/chat`。
- 测试数字：见 §8（本分支 `pytest -q`，含 M2 新增的 `tests/test_app_tasks.py`、`tests/test_app_task_api.py`）。
- **验收**：断开 3 秒后重连能看到 snapshot 并继续收到后续事件；取消 2 秒内停止发起新调用；跨用户 404；两个同会话任务被拒绝；JWT 过期后任务明确失败且不重试；`/v1/chat` 现有测试全过。— **已满足**。

### M3 观测、文档与长程评测（3–4 人日）

- 状态：**本分支完成（2026-11-01）**。
  - M3-1（观测）：每个后台任务一个 Langfuse trace（`Tracer.task` → observation `agent_task`，session=会话、`user_id` 用原生字段），
    记录排队时长、取消延迟、token/费用、工具调用数和失败原因；字段清单与已知边界见 [agent/README.md](../../agent/README.md#任务观测m3-1)。
  - M3-2（本计划的文档与评测）：longrun 质量用例从 1 条扩到 3 条（`portfolio-review-001`、`portfolio-news-review-001`、`position-report-001`）；
    `eval_adapter` 增加任务模式 `create_tasks()`（`POST /v1/tasks` + `GET …/events` + 可选 `EVAL_TASK_RECONNECT_AFTER` 断线重连），
    `evals/e2e.sh` 支持 `EVAL_TASK_MODE=1`；README/design/architecture/security 更新；真实 Key 费用记录见 §8。
- 验收数字：`evals check --db` 31 条用例通过；任务模式 longrun 3/3 通过并验证了断线重连，token/费用见 §8「真实 Key 费用记录与上限」。
- **验收**：MVP 目标全部满足；文档与事件契约有可执行的协议测试（`tests/test_app_task_api.py` 的 SSE wire 格式断言）。

**MVP 总计约 17–23 人日**（含 P-1 约 0.5–1 人日；M0–M3 分项合计 16–22 人日。单人 3–5 周；两人并行约 2–3 周，M0→M1 有依赖）。

### Full 阶段（决策后另排，约 +21–31 人日）

1. ADR：存储所有权、迁移入口、任务身份、恢复协议、取消承诺（2–3 天）。
2. Agent 独立数据层 + 独立迁移入口 + 最小权限角色 + 测试（3–5 天）。
3. Java 任务级受限令牌（或明确选择「重启不做恢复」） + 安全测试（3–5 天）。
4. 锁定 `AsyncPostgresSaver` + 恢复协议（attempt/epoch、事件、幂等收尾、清理）（5–7 天）。
5. 跨重启恢复、多 worker 租约、持久额度、并发/幂等、保留期（5–7 天）。
6. 部署/观测/长程 e2e 门禁（3–4 天）。

## 7. 配置项

Agent 服务的环境变量完整列表在 [docs/development.md](../../docs/development.md#agent-服务)，这里只列长程任务相关的
（默认值取自 [app/config.py](../../agent/app/config.py)）。

| 变量 | 阶段 | 默认 | 说明 |
|---|---|---|---|
| `AGENT_TASKS_ENABLED` | MVP（M2 已实现） | `false` | 任务接口总开关，默认关闭灰度；关闭时所有 `/v1/tasks*` 404 `tasks_disabled` |
| `AGENT_MAX_TOOL_CALLS` | 已有 | `8` | 一轮/单任务工具调用上限（目标逐步到 32） |
| `AGENT_MODEL_MAX_TOKENS` | 已有 | `4096` | 单次模型响应输出上限 |
| `AGENT_TASK_MAX_OUTPUT_TOKENS` | MVP | 不设（跟随单次响应） | 一轮/单任务输出合计上限；大于单次响应时启用纯文本自动续写（最多 16 轮） |
| `AGENT_TASK_MAX_TOKENS` | MVP | 不设（不限） | 一轮/单任务输入 + 输出 token 合计上限；用尽以 SSE `error task_budget_exhausted` 结束 |
| `AGENT_TASK_WALL_CLOCK_S` | MVP | 不设（不限） | 一轮/单任务墙钟上限（秒）；超时以 SSE `error task_timeout` 结束 |
| `AGENT_TOOL_RESULT_MAX_CHARS` | MVP | 不设（不压缩） | 单次工具结果交给模型前的字符上限，下限 512；超限按字段做有界投影（不硬截断 JSON） |
| `AGENT_TASK_CONCURRENCY` | MVP（M2） | `4` | 同时执行的后台任务 worker 数（超出的任务保持 `queued`） |
| `AGENT_TASK_MAX_PER_USER` | MVP（M2） | `2` | 每用户同时 queued/running 的任务上限 |
| `AGENT_TASK_RETENTION_S` | MVP（M2） | `3600` | 终态任务在内存里保留多久（秒），过期后在下一次 create/get/list 时清理 |
| `AGENT_TASK_EVENT_MAX` | MVP（M2） | `5000` | 每个任务最多保留多少条事件；超出丢最老的，seq 不回退 |
| `AGENT_HEARTBEAT_S` | MVP（M2） | `15` | 任务事件 SSE 空闲心跳间隔（秒），发 `: ping` 注释行 |
| `AGENT_TASK_SSE_MAX_PER_USER` | MVP（M2） | `5` | 每用户同时打开的任务事件 SSE 连接上限（超出 429 `too_many_streams`） |
| `AGENT_MONTHLY_BUDGET_CNY` / `MODEL_PRICE_INPUT_CNY` / `MODEL_PRICE_CACHED_INPUT_CNY` / `MODEL_PRICE_OUTPUT_CNY` / `AGENT_STATE_DIR` | 已有 | `100` / `2.16` / `0.216` / `4.32` / `.agent-state` | 复用现有全站月度预算；任务每段模型消耗都计入 |
| `AGENT_DB_URL` + 最小权限角色 | Full | — | Agent 状态库；MVP 不引入 |

## 8. 测试与评测

### 质量用例

- `longrun` 现有 3 条（`agent/evals/cases/longrun/`），都以「正确完成分析」为目标，不硬凑调用次数
  （`get_positions` 已批量返回持仓/最新价/市值/浮盈）：
  - `portfolio-review-001`：持仓复盘（浮盈合计 200 元 + 平安银行 5 日走势）；
  - `portfolio-news-review-001`（M3 新增）：持仓 + 走势 + 新闻的多步分析，断言 3 个只读工具、`get_daily_bars limit=5`、浮盈合计、事件一致性；
  - `position-report-001`（M3 新增）：持仓风险/集中度分析，断言平安银行市值占全部持仓市值的 43.58% ± 0.5 个百分点。
- 期望值仍由 SQL 从 fixture 算出（`agent/evals/expected/`），不手写；LLM judge 未实现前记为跳过、不计入通过率。
- `uv run python -m evals check --db`：31 条用例（longrun 3 / tools 20 / redteam 8）、232 条检索标注，通过。

### 故障用例

- FakeModel + 真实 PG（`python -m evals.faults`）覆盖断线、会话级重连、取消、预算耗尽；重启在 MVP 显式跳过（记 `interrupted`）。质量用例与故障用例分开报告。

### 回归与实测数字

- `/v1/chat` 的事件类型/顺序/错误码/限额/追踪/计费不变（M2-A/B 的测试守着）。
- 本分支 `feature/agent-long-horizon-m3`（2026-11-01，本机）实测：
  - `uv run ruff check .` 通过；
  - 设 `EVAL_DB_URL`：`uv run pytest -q` → **384 passed**；
  - 不设 `EVAL_DB_URL`：`uv run pytest -q` → **369 passed / 15 skipped**；
  - `evals check --db` → 31 条用例通过（见上）。
- 真实服务 e2e（真实 Key，模型 `deepseek-flash`）：冒烟 12/12 通过、约 ¥0.082；`/v1/chat` 长任务 longrun 1/1 通过、约 ¥0.006（M1 记录）；
  M3 任务模式 longrun 3/3 通过并验证断线重连，token/费用见下。
- **CI**：`.github/workflows/ci.yml` 已有 `agent-e2e` job；Actions 暂停期间按 [AGENTS.md](../../AGENTS.md) 在本机跑 e2e
  （需要后端 jar + `DEEPSEEK_API_KEY`，冒烟一次约 30 轮对话）。长程 e2e 不做成 nightly，发布前手动跑一次。

### 真实 Key 费用记录与上限

- 单价（`app/config.py` 默认，元/百万 token）：`MODEL_PRICE_INPUT_CNY=2.16`、`MODEL_PRICE_CACHED_INPUT_CNY=0.216`
  （缓存命中的输入按输入价的 1/10 估）、`MODEL_PRICE_OUTPUT_CNY=4.32`。
- 估算公式（`app/budget.py` 的 `Prices.cost`，也是 SSE `done.usage` / 任务 trace `costCny` 的口径）：

  ```
  cost_cny = ((input_tokens - cached_tokens) × 2.16 + cached_tokens × 0.216 + output_tokens × 4.32) / 1_000_000
  ```

- 实测记录：

  | 场景 | 命令 | token（输入 / 输出 / 缓存命中） | 估算费用 |
  |---|---|---|---|
  | e2e 冒烟 12/12（M1） | `evals/e2e.sh --smoke --out /tmp/e2e-smoke.json` | 115925 / 7638 / 103424 | 约 ¥0.082 |
  | longrun 1/1（`/v1/chat`，M1） | `evals/e2e.sh --suite longrun --require-suite longrun` | 4147 / 808 / 3328 | 约 ¥0.006 |
  | 任务模式 longrun 3/3（M3） | `EVAL_TASK_MODE=1 EVAL_TASK_RECONNECT_AFTER=5 evals/e2e.sh --suite longrun --require-suite longrun` | 14773 / 2473 / 12288 | 约 ¥0.019 |

- 上限与约束：全站月度预算 `AGENT_MONTHLY_BUDGET_CNY=100`（日限额 = 月预算 ÷ 当月天数），按
  `AGENT_STATE_DIR/budget.json` 持久化、重启不清零；e2e 进程把预算临时放宽到 `100000` 并写进临时 state 目录，
  不把验收花费记到真实账单口径里。任务 trace 的 `costCny` 只是估算，最终以 Langfuse 成本报表为准（每周核对）。
- **评测不要反复跑全量**：一次冒烟约 ¥0.08、任务模式 longrun 约 ¥0.019（3 条）；PR 上只跑冒烟（或按需跑单条 longrun），
  发布前才用 `--require-suite longrun` 复跑一次；费用接近上限时先问维护者。

## 9. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 跨重启身份不可用 | MVP 明确失败；Full 由 Java 签发受限任务令牌，绝不持久化登录 JWT |
| 迁移污染 codegen / 破坏 ADR 0007 | 独立迁移入口；不在共享 `db/migration` 里建 schema；连续两次 codegen、空库、升级、评测模板四种场景都要测 |
| checkpoint 存业务数据 | 限期快照语义、恢复时新鲜度策略、删除级联、30 天保留、反序列化允许列表 |
| 预算超支 | 复用 `MonthlyBudget` 的 per-call 准入；任务级预算；并发上限；总开关；Langfuse 周核对 |
| 恢复/租约窗口导致重复执行或重复收费 | attempt/epoch、幂等收尾、故障窗口表；写操作前必须补幂等键 |
| 取消承诺与上游收费 | 只承诺本地停止；文档写清上游不可控 |
| 同用户/同会话并发 | 同会话单活动任务、队列上限、创建幂等键 |
| 评测失真 | 质量与故障分开；judge 未实现不算通过；不硬凑调用次数 |
| 前端/部署 | 任务发现、事件 ID、重连、鉴权头、优雅退出、readiness、迁移先行 |
| 估算偏乐观 | MVP/Full 分档；每个阶段有可验收的纵向切片 |

## 10. 待维护者确认

1. **D1 范围**：已确认先 MVP（约 17–23 人日，含 P-1；[ADR 0014](../adr/0014-long-horizon-d1-d3-confirmed.md)），进入 M1；是否进入 Full（约 +21–31 人日，MVP+Full 总约 38–54 人日）在 M3 验收和 D4/D5/D6/D9 明确后另排。
2. **D2 身份**：已确认「MVP 不跨重启恢复」、Full 由 Java 签发任务级受限令牌（[ADR 0014](../adr/0014-long-horizon-d1-d3-confirmed.md)）；令牌契约在 Full 前另做安全评审。
3. **D3 存储**：已确认 Full 用独立 Agent schema/库 + 独立迁移入口（[ADR 0014](../adr/0014-long-horizon-d1-d3-confirmed.md)）；M1/M2 不动存储。
4. **D4 checkpoint**：官方 saver 的表由谁建；是否接受 Flyway 规则例外。
5. **D5 恢复协议**：故障窗口表、attempt/epoch、幂等收尾、事件回放与保留期，在 Full 前定稿。
6. **D6 预算**：复用现有 `MonthlyBudget` 并只加任务级预算，还是把用户日额度也持久化（Full）。
7. **D9**：**已完成**（M2-B / PR #46）——同会话单活动任务、`Idempotency-Key`（作用域 `(user_id, endpoint)`）、任务列表/发现接口都已实现并有测试；细节见 §5 与 [agent/README.md](../../agent/README.md#任务接口m2)。
8. **M2-C 前端任务接入**：**已完成并合并（PR #47）**；`AGENT_TASKS_ENABLED` 仍默认 `false`，是否打开灰度由部署决定，关闭时前端自动回退 `/v1/chat`。
9. ADR/迁移编号：ADR 0011（#28）、0012（#33）、0014 已在 main；新 ADR 合并前再按 main 复核；迁移编号在合并前按 main 分配（main 已到 V5）。
10. 长程 e2e 的真实模型费用预算已记录在 §8；还需要维护者确认「PR 上是否允许跑非冒烟 longrun」与 P4 写操作是否并行立项。

## 11. Codex 审阅意见处置

完整审阅见 [long-horizon-plan-codex-review.md](long-horizon-plan-codex-review.md)。已核实并接受的主要意见：

| 级别 | 意见 | 处置 |
|---|---|---|
| 阻塞 B1 | 重启后没有可转发给 Java 的用户 JWT，任务恢复无法执行 | 接受；MVP 不跨重启恢复，Full 由 Java 签发任务级令牌（D2） |
| 阻塞 B2 | `agent` schema 放进共享 `db/migration` 会污染 jOOQ codegen 的库，破坏 ADR 0007 | 接受；Full 改为独立迁移入口/库（D3） |
| 阻塞 B3 | checkpoint/任务/事件/费用没有统一恢复协议，租约转移旧 worker 仍可写 | 接受；补故障窗口、attempt/epoch、幂等收尾（D5） |
| 阻塞 B4 | 只加 `usage_daily` 不能落实成本上限，且漏掉已定的全站月预算 | 接受；复用 `MonthlyBudget`，per-call 准入 + 任务预算（D6） |
| 阻塞 B5 | 自动续写的协议边界未定义，可能续到半截工具调用；`/chat` 兼容风险 | 接受；只续纯文本，丢弃半截参数，`/chat` 语义不变（D7） |
| 阻塞 B6 | 「取消后 2 秒停止」与 60s 模型超时矛盾 | 接受；只承诺本地停止（D8） |
| 重要 | 基线过时：前端/e2e/配额/月预算/行情读取已在 origin/main，本地分支落后 | 已修正并重写 §1；分支先从 `eb548ce` 新建，随后快进到最新 `origin/main 2c37967`（#33） |
| 重要 | `database.md` 已把 Agent 审计/用量规划在 `biz`，与独立 schema 冲突 | 列入 D3/ADR 待决策 |
| 重要 | 同用户/同会话并发、任务创建幂等、任务发现缺失 | 纳入 MVP（D9、§5） |
| 重要 | 行情读取迁移是独立工程，且有 `origin/claude/marketdata-readers`（ADR 0011） | 已通过 PR #28 合并进 main；从本计划移出，不再重复实现 |
| 重要 | 长程评测不能直接用现有 schema/runner；适配器全量读取无法注入断线 | 纳入 M0 |
| 重要 | checkpoint 会持久化工具结果中的业务数据 | 纳入 Full 的数据新鲜度/保留期/删除设计 |
| 事实修正 | 16k 是输入裁剪不是存储；60s 是 SDK 超时；工具用完后仍有最后一次无工具模型调用 | 已修正 §1 |
| 已删除 | 「Java 状态 API = 每个 checkpoint 逐节点 HTTP」的绝对化比较 | 接受；备选方案保留但不再作为否定理由 |

**结论**：v1 不适合直接开工；按 MVP 拆分、先补评测/故障底座、复用已有预算与行情迁移后，可以开始 P-1/M0。
