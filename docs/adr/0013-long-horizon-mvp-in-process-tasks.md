# 0013. 长程任务先做进程内 MVP：不落库、不跨重启恢复

- 状态：已接受（仅 MVP 范围；按计划默认值推进，进入 M1/M2 前维护者复核 D1）；本轮变更见 [ADR 0024](0024-agent-runtime-event-log-and-delegation.md)（提议中）
- 日期：2026-10-31

## 背景

P1 只读 Agent 把一轮对话和 HTTP 请求绑在一起：单轮最多 8 次工具调用、4k 输出 token，没有
checkpointer，客户端断开就取消这一轮；会话、频率和日额度都在进程内存里（[turn.py](../../agent/app/graph/turn.py)、
[chat.py](../../agent/app/chat.py)、[memory.py](../../agent/app/memory.py)）。要做长程任务（多步分析、
长报告、断线继续、取消），必须先把任务生命周期和 HTTP 连接解耦。

[Codex 审阅记录](../agent/long-horizon-plan-codex-review.md)指出，Full 方案会同时引入四个高风险点：

- **跨重启身份**：重启后只有 `user_id`，没有可以转发给 Java 的用户 JWT；持久化登录 JWT 又新增凭证风险。
- **存储所有权与迁移入口**：现有 `db/migration` 同时被运行时 Flyway 和 jOOQ codegen 使用（[ADR 0007](0007-jooq-codegen-from-flyway-schema.md)），把 `agent` schema 塞进去会污染 codegen 的库。
- **checkpoint 会持久化业务数据**：工具结果里的持仓、余额等会落盘，需要定义限期快照、数据新鲜度、保留期和删除级联。
- **恢复协议**：任务行、checkpoint、事件、会话、额度是多个事实源，需要故障窗口、attempt/epoch、幂等收尾。

这些不适合和长任务功能一起上线。约束还有：

- 不持久化用户 JWT；MVP 阶段重启后只能让运行中的任务明确失败。
- Agent 不直接读写业务库（[ADR 0002](0002-python-agent-service.md)、[ADR 0003](0003-typed-internal-api-mcp-external-only.md)），也不拥有业务库的迁移入口。
- 全站月度预算已经实现（`agent/app/budget.py`，文件持久化、单实例），不重复造一套月预算。

## 决策

长程任务分 **MVP** 和 **Full** 两档，先交付 MVP；Full 的范围与恢复协议另立 ADR。
完整阶段拆解、验收条件和待维护者拍板的决策见[长程任务实现计划](../agent/long-horizon-plan.md)。

### MVP

- **任务与 HTTP 生命周期解耦**：进程内任务注册表 + `asyncio` worker；进程存活期内断线可重连；
  可取消；同一会话同时只允许一个活动任务；任务发现和创建幂等（`Idempotency-Key`）在 M2 实现。
- **不落库、不引入 checkpointer、不新增或修改表结构**：MVP 不写 Agent 运行时数据，重启后内存即状态。
- **身份**：任务运行期间只在内存里持有本次请求的 JWT，不落盘；进程重启后所有 running 任务标为
  `interrupted`（明确失败），不自动恢复。任务墙钟上限必须小于 JWT 剩余有效期；JWT 过期即任务转 `failed`
  （明确错误码、不重试）；任务进入终态或取消后立即丢弃该 JWT 引用。
- **预算**：复用现有 `MonthlyBudget` 的 per-call 准入和任务级预算，不新建月度预算；任务的每段消耗都计入。
- **取消语义**：只承诺本地停止（取消协程、关闭上游流、不再发起新调用）；上游已开始的模型调用是否
  停止、是否计费不由本地 worker 保证。取消检查在模型/工具边界执行。
- **前端**：复用已合并的 `AgentService`，通过事件 ID + `after` 游标重连；GET SSE 不能换成不带鉴权头的原生 EventSource。

### M0：先建评测与故障底座（本阶段）

在改运行时之前，先让评测框架能表达和驱动长程/故障行为：

- `evals` schema 增加 `longrun` suite；`Transcript` 增加任务状态、分轮结果、恢复次数、事件一致性和失败/部分用量；
  `Expect` 增加 stop 原因、任务状态、token/费用上限断言。
- `runner` 支持超时、失败时用量、分 suite 汇总与门禁；质量用例与故障用例分开报告。
- `eval_adapter` 从 `http.post` 全量读完改成真正的流式读取，支持主动断开、会话级重连、取消和受控重启钩子。
- FakeModel + 真实 PostgreSQL 的故障驱动覆盖断线、会话级重连、取消、预算耗尽；MVP 不含跨重启恢复。
- 故障用例不断言模型质量，只断言运行时行为；真实模型只用于质量/费用门禁。

### Full（后续，待决策）

- 跨重启恢复需要 Java 签发任务级受限令牌（绑定 user、task、只读、期限），不持久化登录 JWT。
- 状态存储与迁移入口：独立 Agent schema/库 + 独立迁移入口，不进入 `db/migration` 和 jOOQ codegen 的输入范围。
- 锁定版本的 `AsyncPostgresSaver`，单一迁移权威；显式类型允许列表，禁止 pickle 回退。
- 恢复协议：故障窗口表、attempt/epoch、幂等收尾、事件回放、保留期与级联删除；多 worker 与租约转移另行设计。

## 考虑过的其他方案

- **直接做 Full**：身份、存储、迁移隔离、恢复协议四个高风险点同时上线，周期长、容易返工；MVP 先交付
  「长任务能跑完、断线不丢、能取消」，Full 再解决「重启后继续」。
- **把任务表放进 `biz` / 复用 `db/migration`**：会让普通 Maven 构建的 Flyway 迁移碰 Agent 表，污染 jOOQ codegen 的库，
  与 ADR 0007 的隔离承诺冲突。若坚持共用目录，需要先证明 schema 参数化和连续两次 codegen、空库、升级、评测模板四种场景都成立。
- **把登录 JWT 写进 checkpoint/文件**：解决重启身份的最短路径，但等于新增凭证持久化面，和现有安全约定冲突。
- **只调大单轮上限和输出 token**：不解决断线丢任务、取消成本和任务级预算，也不是长程任务的主要矛盾。

## 后果

- MVP 的可靠性承诺有明确边界：进程重启会中断任务（明确失败），多实例不支持；这些必须写进接口文档和前端文案。
- D1（先 MVP）按计划默认值记录，进入 M1/M2 前复核；Full 的 D2（任务身份）、D3（存储/迁移）、D4（checkpoint）、
  D5（恢复协议）、D9（并发幂等）仍需维护者拍板，本 ADR 不预埋表结构和凭证；推翻 MVP 范围时新写 ADR 取代本篇。
- M0 先付出评测/故障测试的建设成本，换来 M1/M2 的可验证性；故障场景用 FakeModel，不产生模型费用。
- 各阶段 PR 按 [AGENTS.md](../../AGENTS.md) 走一轮 DeepSeek 审阅、逐条核实、本地 CI、PR 评论和 merge commit。
