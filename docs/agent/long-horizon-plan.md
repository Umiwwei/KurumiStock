# 长程任务实现计划（v1.2，已按 Codex 审阅修订）

- 状态：**MVP（M0–M3）已完成；Full 阶段（单实例跨重启恢复）F0–F3 已全部实现，单实例范围完成**（F3 持久用户额度与长程 e2e 门禁见 §6 的 F3 行）；运行时基础改造已合并（[ADR 0024](../adr/0024-agent-runtime-event-log-and-delegation.md)，[runtime-foundation-plan](runtime-foundation-plan.md)）；
  Full 阶段范围已于 2026-11-14 确认为「单实例跨重启恢复」，决策见 [ADR 0029](../adr/0029-agent-single-instance-recovery.md)，分四个 PR 实现（见 §6「Full 阶段」）。§0–§5 未整体重写，其中 D2/D4/D5/D6/D9 与 §4 已按 ADR 0029 更新；与 ADR 0024/0029 冲突处以 ADR 为准
- 审阅：Codex（gpt-6.1-sol，read-only）2026-10-31，完整意见见 [Codex 审阅记录](long-horizon-plan-codex-review.md)
- 基线（计划制定时的历史基线，非当前 main）：**origin/main `6355652`**（M0 / PR #36 合并后；计划制定时的旧基线是 `2c37967`）
- 当时的工作区（历史）：从 `6355652` 新建 `docs/agent-decisions-d1d2d3` 记录 D1–D3 确认；随后从最新 main 新建 M1 分支。除计划/审阅文档外不改代码
- 相关：[设计摘要](design.md)、[ADR 0002](../../docs/adr/0002-python-agent-service.md)、[ADR 0003](../../docs/adr/0003-typed-internal-api-mcp-external-only.md)、[ADR 0013](../../docs/adr/0013-long-horizon-mvp-in-process-tasks.md)、[ADR 0014](../../docs/adr/0014-long-horizon-d1-d3-confirmed.md)、[agent/README.md](../../agent/README.md)

## 0. 结论与分档

长程任务要补的是**运行时状态、可恢复执行、任务编排**，不是单纯调大 8 次工具 / 4096 输出。Codex 审阅后，把方案拆成两档，避免第一版同时背上数据库、checkpoint、跨重启身份和迁移所有权四个高风险点：

| 档位 | 范围 | 不做什么 |
|---|---|---|
| **MVP（建议先做）** | 任务与 HTTP 生命周期解耦（进程存活期内断线继续、重连）、单轮加深、可取消、质量与故障可评测 | 不落库、不引入 checkpointer、不做跨重启恢复（重启后任务标 `interrupted`）、不改表结构 |
| **Full（第二阶段）** | 任务状态持久化、LangGraph checkpoint、重启恢复、多 worker、任务级授权 | 仍不做 P4 写操作；多实例共享额度按部署需求再定 |

> 这样 MVP 可以先交付「长任务能跑完、断线不丢、能取消」，Full 再解决「重启后继续」这个真正昂贵的部分。

## 1. 基线与现状（以 origin/main 为准）

| 事实 | 依据 |
|---|---|
| 原工作区 HEAD `edc3f4f` 已落后；已从 `origin/main` 新建 `feature/agent-long-horizon`，并快进到 `2c37967` | main 上有 #21 配额、#22 e2e、#23 前端、#28 行情读取迁移、#29 新闻前端、#30 月度预算、#31 管理员方法安全、#32 检索评测集、#33 持仓市值与限价单记录 |
| P1 功能已完成；退出条件是真实服务上 12 条可运行冒烟用例 3/3 通过 + Actions secret | [design.md:32](design.md#L32)（origin/main 版本） |
| 全站月度预算已实现：`agent/app/budget.py`，`AGENT_STATE_DIR/budget.json` 文件持久化，每次模型调用前检查，管理员 `GET /v1/budget` | [budget.py](../../agent/app/budget.py)、[main.py](../../agent/app/main.py) |
| e2e 适配器已合并，但 `http.post` 全量读完响应再解析 SSE，无法表达断线/重连/取消 | [eval_adapter.py](../../agent/app/eval_adapter.py) |
| 前端 AgentService 已合并，用 fetch 流式读取；没有事件 ID，也没有「任务」概念 | [AgentService.ts](../../frontend/src/core/services/AgentService.ts) |
| 新分支实测（`2c37967`）：设 `EVAL_DB_URL` 时 `pytest -q` **181 passed**；不设时为 **175 passed / 6 skipped**。`ruff check .`、`evals check --db` 通过（28 条用例 + 232 条检索标注） | 2026-10-31 本地验证 |
| 评测 suite 仍只允许 `tools/redteam`；`retrieval/` 是 P2 检索评测子包，不走 case suite | [schema.py](../../agent/evals/schema.py)、[README（main）](https://github.com/Umiwwei/KurumiStock/blob/main/agent/README.md) |
| 行情读取迁移已通过 PR #28 合并进 main（ADR 0011），已处理 `latest_quote`、`market_bar_1d`、时区、volume 类型；`turnoverRate` 在新表没有，固定为空 | [ADR 0011](../../docs/adr/0011-market-readers-on-new-tables.md)、[MarketRepository.java](../../src/main/java/com/xinwei/kurumistock/agent/MarketRepository.java) |
| 追踪使用 main 的原生 `user.id` / `session.id` 字段；之前未提交的「改回 metadata」回退已核实不符合事实并丢弃 | `agent/app/tracing.py`；`pytest tests/test_app_tracing.py` 5 passed |

**现状约束（已核对，v1 的几处措辞已修正）**

| 约束 | 说明 |
|---|---|
| 单轮 8 次工具调用、4096 输出 token（含工具调用响应） | [turn.py:29](../../agent/app/graph/turn.py#L29)、[turn.py:75](../../agent/app/graph/turn.py#L75) |
| 8 次用完后**不是直接结束**，而是再做一次不带工具的模型调用来作答 | [turn.py:78](../../agent/app/graph/turn.py#L78)、[turn.py:84](../../agent/app/graph/turn.py#L84) |
| 16k 字是**每次构造模型输入时**的历史裁剪，不是会话存储容量；会话只保留最近 10 轮 | [chat.py:64](../../agent/app/chat.py#L64)、[memory.py:32](../../agent/app/memory.py#L32) |
| 模型 60s 是 SDK 客户端超时配置，不是任务 deadline；Java 10s 且 GET 会重试一次 | [model.py:96](../../agent/app/model.py#L96)、[config.py:22](../../agent/app/config.py#L22)、[client.py:60](../../agent/app/kurumi/client.py#L60) |
| 无 checkpointer，断线即取消；无后台任务/队列/调度 | [turn.py:148](../../agent/app/graph/turn.py#L148)、[chat.py:102](../../agent/app/chat.py#L102)、[api.py:48](../../agent/app/api.py#L48) |
| 会话、用户日额度、频率、熔断在进程内；全站月预算在文件里（单实例）。**（MVP 基线；Full F3 起用户日额度在 `agent_runtime.usage_daily`，重启不清零）** | [memory.py:32](../../agent/app/memory.py#L32)、[quota.py:76](../../agent/app/quota.py#L76)、`origin/main:agent/app/budget.py` |
| 只有 9 个只读工具；P4 写操作未实现 | [契约](../../docs/api/agent-internal-v1.yaml)、[v1.md](../../agent/app/prompts/system/v1.md#L13) |
| 每次工具调用都要转发用户 JWT；后台恢复没有可用身份 | [auth.py:20](../../agent/app/auth.py#L20)、[registry.py:82](../../agent/app/tools/registry.py#L82) |

## 2. 非目标（本计划不做）

- P4 写操作、确认卡片、幂等键、审计日志（单独立项）；
- P2 RAG、P3 长期记忆、对外 MCP；
- 多 Agent 编排、定时任务/盯盘、通用 web/文件/代码工具；
- MVP 阶段的多实例、跨重启恢复、数据库表结构变更。

## 3. 需要拍板的决策（含 Codex 阻塞项）

| 编号 | 决策 | 建议 | 说明 / 代价 |
|---|---|---|---|
| D1 | MVP 还是直接做 Full | **先 MVP**（已确认，见 [ADR 0014](../adr/0014-long-horizon-d1-d3-confirmed.md)） | Full 的四个高风险点（身份、状态存储、迁移隔离、恢复协议）不适合和长任务功能一起上 |
| D2 | 跨重启恢复的身份（B1；**细化已决，见 ADR 0029 §2**：Java 持有 grant，Agent 只存引用） | MVP 不做；Full 由 **Java 签发任务级受限令牌**（绑定 user、task、只读、期限）。已确认，见 [ADR 0014](../adr/0014-long-horizon-d1-d3-confirmed.md) | 不能把登录 JWT 写进 DB/checkpoint；重启后只有 `user_id` 无法调 Java |
| D3 | 状态存储与迁移入口（B2） | Full 用**独立 Agent schema/库 + 独立迁移入口**；备选：`agent_*` 表放 `biz` 但明确由 Agent 服务拥有、jOOQ 排除。已确认，M1/M2 不动存储，见 [ADR 0014](../adr/0014-long-horizon-d1-d3-confirmed.md) | 现有 `db/migration` 同时被运行时 Flyway 和 jOOQ codegen 的 Flyway 使用；直接加 `CREATE SCHEMA agent` 会污染 codegen 的库，且与 ADR 0007 的隔离承诺冲突 |
| D4 | checkpoint（D2 细节；**已决，见 ADR 0029 §3**） | Full 用锁定版本的 `AsyncPostgresSaver`；单一迁移权威；每个连接设置 `search_path`；显式类型允许列表，禁止 pickle；删除会话时清理 thread | 运行角色不能建表；saver 自己维护 `checkpoint_migrations`；不要把 saver 的 DDL（含 `CREATE INDEX CONCURRENTLY`）塞进普通 Flyway 事务脚本 |
| D5 | 恢复协议（B3；**已决，见 ADR 0029 §5**，含 15 项故障窗口表） | Full 先写故障窗口表：原始输入、预算、deadline、version 先落库；每次外部调用有 attempt id；租约转移用递增 epoch，旧 epoch 不能再写状态/事件/checkpoint；最终消息幂等收尾 | 「接上 checkpoint」不等于「可安全恢复」；delta 已发出、usage 未落库、checkpoint 完成但任务未收尾都是窗口 |
| D6 | 预算（B4；**已决，见 ADR 0029 §4**：持久用户日额度；月预算仍为单实例文件） | **复用现有 `MonthlyBudget`**，不新造月度预算；增加任务级预算和 per-call 准入；Full 再把用户日 token/任务用量持久化 | 现有月度预算已覆盖全站人民币上限；只是文件持久化、单实例锁，多进程前要换共享存储 |
| D7 | 自动续写（B5） | 只对**纯文本** `finish_reason=length` 续写；工具参数被截断的一律丢弃/重试，绝不执行半截调用；一次逻辑任务只有一个终结事件；`/chat` 的 3 个 stop 值保持不变 | 避免把供应商扩展当通用 OpenAI 行为 |
| D8 | 取消语义（B6） | 「2 秒内停止」只承诺**本地**停止：取消协程、关闭上游流、不再发起新调用；上游已开始的模型调用是否计费不可保证 | 模型客户端超时 60s，边界轮询无法保证 2 秒 |
| D9 | 并发与幂等（已由 ADR 0024 统一任务入口落地，恢复不改 taskId，见 ADR 0029 §7） | 同一会话同时只允许一个活动任务；同用户 queued/running 上限；`POST /v1/tasks` 支持 `Idempotency-Key`，**作用域为 (user_id, endpoint)**：同一 key 不同请求体返回 409，命中缓存前必须校验 userId（不能按全局 key 共享响应）；提供任务列表/发现接口 | 否则两个任务会争 `message.seq`，且 202 响应丢失后重试会重复计费；全局 key 还可能导致跨用户拿到别人的 taskId |

## 4. 数据模型（仅 Full 阶段，草图）

> 注：本节是早期草图。实际落地以 [ADR 0024](../adr/0024-agent-runtime-event-log-and-delegation.md)（事件日志 + 派生快照、保留 14 天/快照 1 天）和 [ADR 0029](../adr/0029-agent-single-instance-recovery.md)（任务行增加 epoch/attempt/grant_id/recover_count，新增 `usage_daily`、saver 表）为准；下文的 30 天保留期与 `agent` schema 名已被取代。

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
-- F3 实际落地：agent_runtime.usage_daily(user_id, day, tokens, reserved_tokens)，见 ADR 0029 与 database.md
```

约束：

- 任务所有权：`task.user_id = conversation.user_id`；所有查询/事件/取消/删除都按 JWT 的 userId 过滤，别人的 taskId 一律 404。
- checkpoint 表由 saver 独占管理；Flyway 与 saver 不能各管一半，二选一并在 ADR 写明。
- 工具结果会进 checkpoint（持仓、余额等），必须定义「限期执行快照」语义：保留期、删除级联、恢复时的数据新鲜度（复用/重查/提示过期）。
- 保留期建议：运行时数据 30 天，与 P4 审计 180 天分开；`DELETE /v1/conversations/{id}` 级联清理消息、任务、事件、checkpoint。
- **与现有文档冲突需决策**：[database.md:110](../../docs/database.md#L110) 目前写「Agent 的待确认操作、审计日志、用量统计放 `biz` schema」，与本方案的独立 schema 不一致，需在 ADR 中统一。

## 5. API 与事件（MVP 即需要）

| 接口 | 行为 |
|---|---|
| `POST /v1/tasks` | `{message, conversationId?}` + `Idempotency-Key`（按 userId + 接口隔离；同 key 不同请求体 409）；检查频率/月预算/日额度后返回 `202 {taskId, conversationId}`；同会话已有活动任务返回 409 |
| `GET /v1/tasks/{taskId}` | 状态、答案、用量、`lastEventSeq`；跨用户 404 |
| `GET /v1/tasks?status=running\|queued` | 任务发现；刷新页面后找回未完成任务；游标分页 |
| `GET /v1/tasks/{taskId}/events?after=<seq>` | SSE：先 `snapshot`（status、partialAnswer、`lastEventSeq`），再发 `seq > after` 的事件，最后切实时；支持 `Last-Event-ID` |
| `DELETE /v1/tasks/{taskId}` | 请求取消；本地在下一个模型/工具边界停止；终态 `cancelled` |
| `POST /v1/chat` | 保留同步语义（断开即取消），`meta` 增加 `taskId`；stop 仍只有 `answered/output_limit/filtered` |
| `GET /v1/quota`、`GET /v1/budget` | 保持现状，复用 `MonthlyBudget` |

SSE 约定：

- 每条事件带 `id: <seq>`；`snapshot` 的 `lastEventSeq` 是精确边界，之后只发 `seq > N`；非法的 `after` 回退到从头回放，并给明确行为。
- 新增 `progress` 事件：status、step、toolCalls、usedTokens、limitTokens、elapsedMs。
- 任务接口的 `done.stop` 可增加 `budget_exhausted/timeout/cancelled/tool_limit`；`/v1/chat` 不变。
- 心跳每 15s；慢订阅者背压、每用户连接数上限、事件保留期要写进文档。

## 6. 阶段与 PR（MVP）

### P-1 基线对齐（已完成，无功能代码）

- 分支已从 `origin/main 2c37967` 快进对齐；Agent 套件实测见 §1（设 `EVAL_DB_URL` 181 passed，不设 175 passed / 6 skipped），`ruff`、`evals check --db` 通过；后端、前端、行情工具和 e2e 在第一个代码 PR（M0）前补跑。
- tracing 回退已丢弃，工作区无代码改动；无需再处理。
- 已更新 [design.md](design.md)、[architecture.md](../../docs/architecture.md) 的 Agent 状态与路线，把长程任务作为新阶段；新增 [ADR 0013](../../docs/adr/0013-long-horizon-mvp-in-process-tasks.md)（MVP 范围）。ADR 0011/0012 已在 main（#28/#33），本工作用 0013，合并前仍按 main 复核编号。

**验收**：文档 PR 按 AGENTS.md 免 CI；首个代码 PR 前四套检查全绿，基线数字记录在 PR 描述里。

### M0 评测与故障测试底座（3–4 人日）

- 状态：**代码完成，真实服务 e2e 待验证**（2026-11-01）：schema/runner 扩展（longrun、超时、失败用量、分 suite 汇总/门禁）、流式 `eval_adapter`（断线/会话级重连/取消）、FakeModel + 真实 PostgreSQL 故障驱动（断线/重连/取消/预算耗尽；重启场景当时显式跳过，F3 起改为真正断言恢复语义）；质量与故障报告分开。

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

- `TurnRunner` 从 `ChatService` 中拆出，同步 `/v1/chat` 与后台任务共用同一执行逻辑。
- 进程内任务注册表 + `asyncio` worker：任务不依赖 HTTP 生命周期；事件带 seq，进程存活期内支持重连；取消；任务发现；同会话单活动任务；`Idempotency-Key`。
- 身份：任务运行期间在内存里持有本次请求的 JWT，**不落盘**，也不写入日志、异常、评测记录、Langfuse/追踪或崩溃转储；任务 deadline 不得超过 JWT 剩余有效期，JWT 过期即任务转 `failed`（错误码 `auth_expired`、不重试）；进入终态或取消后立即丢弃该 JWT 引用。进程崩溃后不承诺恢复；优雅关闭时尽力把 running 任务标 `interrupted` 并通知已连接客户端，崩溃后客户端重连按「任务已中断」处理（前端展示 interrupted 文案）。（MVP 口径；Full 阶段 F2 起带任务授权的任务跨重启恢复，停机不再写 `interrupted`，见 [runtime-operations.md](runtime-operations.md#重启后的任务恢复)。）
- 前端（已合并的 `AgentService`）：任务创建、进度/工具步骤、事件 ID + 重连、取消、刷新后通过任务列表恢复；GET SSE 不能换成不带鉴权头的原生 EventSource。
- **验收**：断开 3 秒后重连能看到 snapshot 并继续收到后续事件；取消 2 秒内停止发起新调用；跨用户 404；两个同会话任务被拒绝；JWT 过期后任务明确失败且不重试；`/v1/chat` 现有测试全过。

### M3 观测、文档与长程评测（3–4 人日）

- Langfuse 每任务一个 trace，session=会话；指标：排队时长、取消延迟、token/费用、工具调用数、失败原因。
- 长程质量用例：以「正确完成分析」为目标，不硬凑调用次数（`get_positions` 已批量返回数据）；故障用例继续用 FakeModel。
- 更新 README、design、architecture、security；e2e 脚本支持长任务场景；记录真实模型费用上限。
- **验收**：MVP 目标全部满足；文档与事件契约有可执行的协议测试。

**MVP 总计约 17–23 人日**（含 P-1 约 0.5–1 人日；M0–M3 分项合计 16–22 人日。单人 3–5 周；两人并行约 2–3 周，M0→M1 有依赖）。

### Full 阶段（范围已定：单实例跨重启恢复，约 15–21 人日）

范围、令牌形态、checkpoint 与恢复协议见 [ADR 0029](../adr/0029-agent-single-instance-recovery.md)。多 worker 租约转移与共享月预算**不在本轮**，另开 ADR。

| 阶段 | PR | 内容 | 验收条件 | 估算 |
|---|---|---|---|---|
| F0 | 本 ADR PR（docs/agent-full-recovery-adr） | ADR 0029、本计划与索引同步 | 文档评审通过；只改文档不跑 CI | 0.5 天 |
| F1 | 任务级令牌（Java + Agent，已实现，PR `feature/agent-task-grants`） | `agent_task_grant` 迁移；委托加 `lexp`/`jti`；换取、续签、撤销接口；Agent 用任务令牌并自动续签 | 任务令牌不能调交易/确认/签发/换取/propose；`exp` 不超过登录剩余寿命，续签不延长 `not_after`；撤销后续签失败；委托 `jti` 换取幂等，任务创建回滚后重试不重复换 grant；撤销 5 秒内生效；库与日志无令牌原文；过期为 `auth_expired` 且不重试 | 4–5 天 |
| F2 | checkpoint 与恢复协议（已实现，PR `feature/agent-checkpoint-recovery`） | 迁移入口执行 saver DDL；`AsyncPostgresSaver` + 允许列表序列化；epoch/attempt/`checkpoint_committed`；启动扫描与 interrupted/可恢复判定；恢复时业务数据过期占位；清理与删除级联 | ADR 故障窗口表 15 项各有测试，窗口 3–10 用 kill 注入（真实 PG + FakeModel），窗口 11 用合成写工具验证不重放；最终答案只有一条；旧 epoch 写入被拒；pickle 回退被拒；运行账号不能建表；删除/到期级联清理 checkpoint；空库与升级迁移 | 7–9 天 |
| F3 | 持久额度与长程 e2e 门禁（已实现，PR `feature/agent-durable-quota`） | `usage_daily`、预留/结算、未知用量按上限计入、月预算对账；长程 e2e 增加「运行中重启」并入发布门禁；文档与部署 | 重启后日额度不清零；`recover_count` 截断崩溃循环；`--suite longrun --require-suite longrun` 含重启用例通过；AGENTS.md 完整本地 CI 通过并记录费用 | 4–6 天 |

F1 → F2 → F3 顺序依赖。每个 PR 按 AGENTS.md 走 DeepSeek 审阅一轮、本地完整 CI（含 e2e 冒烟）后合并。

## 7. 配置项

| 变量 | 阶段 | 说明 |
|---|---|---|
| `AGENT_TASKS_ENABLED` | MVP | 长任务总开关，默认 `false` 灰度 |
| `AGENT_MAX_TOOL_CALLS` | MVP | 单任务工具调用上限（默认 8，目标 32） |
| `AGENT_MODEL_MAX_TOKENS` | MVP | 单次模型响应上限（4096） |
| `AGENT_TASK_MAX_OUTPUT_TOKENS` / `AGENT_TASK_MAX_TOKENS` / `AGENT_TASK_WALL_CLOCK_S` / `AGENT_TASK_CONCURRENCY` | MVP | 任务预算与并发 |
| `AGENT_HEARTBEAT_S` / `AGENT_TOOL_RESULT_MAX_CHARS` | MVP | SSE 心跳、工具结果上限 |
| `AGENT_MONTHLY_BUDGET_CNY` / `MODEL_PRICE_*` / `AGENT_STATE_DIR` | 已有 | 复用现有月度预算；不要另造一套 |
| `AGENT_DB_URL` + 最小权限角色 | Full | Agent 状态库（ADR 0024 已引入 `agent_runtime`）；F2 起运行账号同时读写 checkpoint 表，DDL 只由迁移账号执行 |

## 8. 测试与评测

- **质量**：`longrun` 用例（多步分析、长报告、多轮 10+ 轮）；期望值仍由 SQL 从 fixture 算出；LLM judge 没有实现前不能算通过（`judge=None` 目前记为跳过，要改成显式失败/不计入通过率）。
- **故障**：FakeModel + 真实 PG + 受控进程，覆盖断线、重连、取消、预算耗尽、重启（MVP 只断言 `interrupted`；F3 起 `fault-restart-001` 断言恢复语义：恢复一次、游标衔接、终结事件唯一、授权撤销、日额度不重复计）。
- **长程门禁（F3）**：真实模型的 `longrun` 用例走 `/v1/tasks`，含「运行中 SIGKILL Agent 再拉起」的 `portfolio-review-restart-001`，命令见 [development.md](../development.md#长程-e2e-门禁含运行中重启)。
- **回归**：`/v1/chat` 事件顺序/错误码不变；基线为 `2c37967` 上设 `EVAL_DB_URL` 的 181 passed，不设 DB 时 175 passed / 6 skipped（e2e 未跑）。
- **CI**：`.github/workflows/ci.yml` 已有 `agent-e2e` job；按 [AGENTS.md](../../AGENTS.md) 的 e2e 步骤（需要后端 jar + `DEEPSEEK_API_KEY`，冒烟一次约 30 轮对话）在本机跑并记录费用；长程 e2e 不要假设 nightly 已存在，需另加调度或手动运行。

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

已确认（2026-11-14，见 [ADR 0029](../adr/0029-agent-single-instance-recovery.md)）：

1. **范围**：Full 只做单实例跨重启恢复（任务级令牌、checkpoint、恢复协议、持久用户额度）；多 worker 租约转移与共享月预算后续另议。
2. **D2 身份**：Java 持有 grant 记录，Agent 只存 `grant_id`；任务令牌只读、寿命与续签上限均受签发时登录 JWT 剩余寿命约束；过期为 `auth_expired` 不重试。
3. **D3/D4 存储与 checkpoint**：沿用 `agent_runtime` 与独立迁移入口；锁定版本 `AsyncPostgresSaver`，DDL 只由迁移入口执行，显式类型允许列表、禁止 pickle，删除/到期级联清理；恢复后业务数据重查而非复用。
4. **D5 恢复协议**：故障窗口表、epoch、attempt、日志为权威的 checkpoint 引用、最终消息幂等收尾、写工具恢复不重放。
5. **D6 预算**：用户日额度持久化；月预算仍为 `MonthlyBudget` 文件。
6. **D9**：由 ADR 0024 的统一任务入口覆盖。
7. **交付**：F0–F3 四个 PR，验收条件见 §6。

仍待定：

- 长程 e2e（含重启场景）的真实模型费用预算；P4 写操作是否并行立项；多 worker 与共享月预算何时立项。
- 迁移编号在合并前按 main 分配；ADR 编号按 main 复核（原预留 0025 已被占用，本计划用 0029）。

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
