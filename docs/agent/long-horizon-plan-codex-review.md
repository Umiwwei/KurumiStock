# Codex 审阅：长程任务实现计划（v1）

- 审阅者：Codex（gpt-6.1-sol，read-only）
- 日期：2026-10-31
- 审阅对象：`docs/agent/long-horizon-plan.md` 的 v1 初稿（审阅时的 review worktree 在 `edc3f4f`）
- 背景：审阅时最新 `origin/main` 已前进到 `d33d792`（包含 #21 配额、#22 e2e、#23 前端、#30 月度预算等），v1 的「未合并分支」判断已过时；修订见 [long-horizon-plan.md](long-horizon-plan.md)。
- 后续更新：审阅结束后 `origin/main` 又前进到 `eb548ce`（#28 行情读取迁移、#29 新闻前端、#31 管理员方法安全）；修订版计划已按新基线更新。
- 说明：以下正文中的文件链接已改为仓库相对路径；文中「当前工作区」指审阅用的 `edc3f4f` worktree，行号以该提交为准。

---

## 总体结论

**这份计划还不能直接进入实现。**主要问题是恢复、身份、记账和事件之间的正确性条件尚未定义，按当前拆分开写，很可能在 P2 集中返工。

我对以下判断的置信度较高；对具体工期的置信度中等。最大风险是：**把“接入 checkpoint”误当成“任务可安全恢复”**，实际发生重启或租约转移时，用户身份不可重建、已输出内容重复、模型费用漏记、旧 worker 继续写入。

本次全程只读，未修改文件，未安装依赖、运行测试或调用会写结果文件的审阅脚本。因此，下文是静态审阅结论，不构成验证通过。

先明确基线差异：

- 当前工作区 `HEAD` 是 `edc3f4f`；本地 `origin/main` 是 `d33d792`。
- 本地不存在 `origin/feature/agent-frontend`、`origin/feature/agent-e2e-evals` 引用；但 `origin/main` 历史中已有它们的合并提交：`c2dbbe8`（PR #23）、`a11697e`（PR #22）。我通过这些提交和 `origin/main` 读取了相应实现。
- 因此，“这两个分支未合并”已经不符合本地 Git 记录。下文默认引用当前工作区；标有 `origin/main:` 的证据来自该引用，未联网刷新远端状态。

## 阻塞问题

### B1．后台恢复没有可执行的身份方案，任务归属也缺少一致性约束

**问题**

重启后只有 `user_id`，无法按现有协议继续调用 Java。把登录 JWT 直接塞进 checkpoint，又会新增凭证持久化风险。与此同时，只对 `GET task` 检查归属，不能防止创建任务时附着到别人的会话。

**证据**

- [auth.py:20](../../agent/app/auth.py:20)：`CurrentUser` 包含必须转发的原始 JWT。
- [registry.py:82](../../agent/app/tools/registry.py:82)、[client.py:84](../../agent/app/kurumi/client.py:84)：每次工具调用都向 Java 转发用户 JWT。
- [security.md:60](../../docs/security.md:60)：Java 同时要求服务令牌和用户 JWT；管理员也只能读取自己的数据。
- [计划:60](../../docs/agent/long-horizon-plan.md:60)：任务模型没有执行凭证、凭证期限或授权状态；`task.conversation_id` 也未标出外键及所有者一致性约束。

**建议**

开写前选择一种明确方案：

1. 首版不持久化登录凭证，重启后将任务明确标成中断失败；这符合计划第 33 行“恢复或明确失败”的目标。
2. 如果必须自动恢复，由 Java 签发、校验受限任务授权，绑定用户、任务、只读权限和期限，并定义撤销、过期处理。不能仅凭服务令牌加任意 `user_id` 恢复访问。

所有任务查询、事件订阅、取消、会话删除和创建时的会话关联，都要校验当前用户。数据库层应约束任务与会话所有者一致。UUID 只能降低猜中概率，不能替代鉴权。

### B2．固定 `agent` schema 的 V4 会越过现有构建隔离边界

**问题**

把 `CREATE SCHEMA agent`、`CREATE TABLE agent.*` 放进当前迁移目录，会让普通 Maven 代码生成也执行这些语句。“jOOQ 只生成 `jooq_codegen`”并不能阻止迁移修改其他 schema。

**证据**

- [pom.xml:137](../../pom.xml:137)：`generate-sources` 执行 Flyway `clean`、`migrate`。
- [pom.xml:149](../../pom.xml:149)：清理范围是 `jooq_codegen`，迁移目录却与运行环境共用。
- [pom.xml:194](../../pom.xml:194)：jOOQ 只读取该 schema。
- [ADR 0007:19](../../docs/adr/0007-jooq-codegen-from-flyway-schema.md:19)：明确承诺构建清理只作用于专用 schema。
- [计划:55](../../docs/agent/long-horizon-plan.md:55)：拟在同一迁移目录引入固定 `agent` schema。

结果可能是：构建污染运行时 schema、第二次构建遇到残留表、迁移角色权限不足，以及运行迁移与构建迁移相互干扰。

**建议**

优先把 Agent 运行时迁移放进独立 location，使用独立迁移历史和迁移入口，不进入业务 jOOQ 的迁移集合。若坚持共用目录，必须先证明 schema 参数化及隔离方案在以下场景成立：连续两次代码生成、Java 空库迁移、已有库升级、评测模板创建。

不要为了生成 Agent 表而把 `agent` 加进现有 jOOQ 输入范围；现有生成代码会去掉 schema 名，容易产生错误运行时映射。

### B3．checkpoint、任务状态、事件和费用没有统一的恢复协议

**问题**

目前存在多个独立事实源：任务行、LangGraph checkpoint、事件日志、会话消息、额度表。计划未定义崩溃时以谁为准，也未定义如何修复它们之间的缺口。

典型窗口包括：

- 已向用户发送 delta，模型节点尚未完成；
- 模型请求已收费，usage 或 checkpoint 尚未落库；
- checkpoint 已完成，任务仍显示 running；
- 租约过期后新 worker 接管，旧 worker 又恢复执行。

**证据**

- [turn.py:35](../../agent/app/graph/turn.py:35)：依赖、身份、限额、meter 都在不进入状态的 `TurnContext`。
- [turn.py:84](../../agent/app/graph/turn.py:84)：delta 在节点返回前发出。
- [turn.py:116](../../agent/app/graph/turn.py:116)：整批工具调用处于同一个节点，直到全部执行后才返回状态。
- [计划:122](../../docs/agent/long-horizon-plan.md:122)、[计划:174](../../docs/agent/long-horizon-plan.md:174)：主要依赖租约和 checkpoint 防重复。

LangGraph 按执行步骤保存状态，不能自动消除节点内部外部调用的重放窗口；持久化模式也影响崩溃时可恢复的位置。[官方说明](https://docs.langchain.com/oss/python/langgraph/checkpointers#durability-modes)。

**建议**

先写故障窗口表，明确：

- 接受任务时先持久化原始输入、预算、期限和版本信息，再返回 202；当前任务草模连原始输入的位置都没说明。
- 外部模型调用采用“可能重复执行”的语义，每次实际尝试都有独立 attempt ID。
- 租约转移需要递增执行代次；旧代次不得再提交任务状态、事件或 checkpoint。只保护任务行还不够。
- 流式输出需要 segment/attempt 标识及替换规则，恢复时不能把重跑输出直接追加到已显示文本后。
- 最终结果写入会话必须幂等；checkpoint 完成但任务未收尾时，应能补做收尾。
- 明确恢复调用方式、context 重建、剩余预算和截止时间恢复；不能重新传入初始输入后当作“续跑”。

“两 worker 下同一任务不重复执行”应改成可证明的要求：单一有效执行者、旧执行者失效、明确列出允许重放的外部调用。

### B4．额度持久化方案不能落实成本上限，且遗漏全站人民币预算

**问题**

`usage_daily` 原子累加只能防丢更新，不能阻止多个任务同时通过额度检查，也不能防止出队、续写、重试和恢复绕过预算。

**证据**

- [quota.py:76](../../agent/app/quota.py:76)：现有日额度明确是“不预占”的软上限。
- [chat.py:102](../../agent/app/chat.py:102)：在整轮结束时记账。
- [model.py:115](../../agent/app/model.py:115)、[turn.py:92](../../agent/app/graph/turn.py:92)：图层在完整响应返回后才累计 usage。
- [design.md:79](../../docs/agent/design.md:79)：已经确定全站每月 ¥100、按月天数分配日限额，耗尽后不得调用收费模型。
- `origin/main:agent/app/budget.py:11–13、174–195`：全站预算已经文件持久化，并在每次模型调用前检查、完成后计费。

流中断或取消时，客户端可能拿不到最终 usage；不能据此按零消耗处理。[流式协议说明](https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events)。

**建议**

把额度作为执行准入条件，而非结束后的统计：

- 入队、出队、每次模型调用前检查；所有入口共用，包括 `/chat`、任务、续写、压缩、重试和规划。
- 定义预占或保守预留、实际结算、未知 usage 的处理。
- 对实际调用尝试幂等记账；重放产生的新收费请求仍需另记。
- 同时覆盖用户 token、任务 token、全站人民币日/月预算。
- 预算耗尽、取消、删除会话均不能清掉已经发生的消费。
- 规定北京时间日/月切换及跨日任务归属。
- 多进程验收前替换文件预算的进程内锁与内存副本。

这部分必须前移到 P1，不能等后台 worker 上线后再补。

### B5．P1 自动续写的协议和兼容边界未定义

**问题**

`finish_reason=length` 只是停止原因，无法直接推出“可以原样续写”。可能截断正文，也可能截断工具参数。当前路由遇到非 answered 会结束，简单加一条续写边容易留下不完整的工具消息链。

**证据**

- [turn.py:98](../../agent/app/graph/turn.py:98)：将模型返回内容和工具调用装入消息。
- [turn.py:142](../../agent/app/graph/turn.py:142)：只有 `stop=answered` 才进入 tools。
- [计划:111](../../docs/agent/long-horizon-plan.md:111)：只规定 length 后内部续写。
- [计划:35](../../docs/agent/long-horizon-plan.md:35)、[计划:94](../../docs/agent/long-horizon-plan.md:94)：同时承诺 `/chat` 兼容，又增加停止原因；旧前端类型只有三种 stop。

DeepSeek 对续接和停止原因有自己的协议约定，不能把供应商扩展视为通用 OpenAI 兼容行为。[DeepSeek 接口说明](https://api-docs.deepseek.com/api/create-chat-completion/)。

**建议**

先定义并测试：

- 正文截断如何继续；未完成工具参数如何丢弃或重试，禁止执行半截调用。
- 一次逻辑任务只产生一个终结事件；续写片段如何拼接、避免重复。
- 工具调用、输出、总输入输出、续写次数和模型尝试次数均按任务累计，续写与恢复不得重置。
- 未知 finish reason、空流、无终结标志不能默认为 answered。
- `/chat` 默认维持原有限额和停止语义；长任务能力使用新接口或显式版本/选项。

另需验证预算可达性：每次续写都会重新计入此前上下文。仅四段 4096 输出的朴素续写，累计输入就可能重复包含约 24k 的前文输出；再加工具结果和多轮模型调用，默认 50k 总预算很容易先耗尽。

### B6．取消验收与执行设计互相矛盾

**问题**

“在模型/工具边界停止”无法保证“取消后两秒内停止”。已开始的模型流、工具请求及取消轮询都可能超过两秒。

**证据**

- [计划:90](../../docs/agent/long-horizon-plan.md:90)：边界取消。
- [计划:130](../../docs/agent/long-horizon-plan.md:130)：两秒停止。
- [model.py:96](../../agent/app/model.py:96)：模型客户端配置 60 秒超时。
- [client.py:60](../../agent/app/kurumi/client.py:60)：工具请求还可能重试。

**建议**

定义 `cancel_requested` 的持久字段、请求响应、终态竞争规则和取消检查频率；取消时主动取消执行协程并关闭上游流。还应区分：

- 两秒内接受取消并停止本地后续工作；
- 上游服务已开始的计算是否停止、是否收费。

后者不能由本地 worker 单方面保证。排队任务取消、恢复后再次检查取消、会话删除时停止任务，都必须纳入状态机。

## 重要问题

按影响排序如下。

### 1．D1 不构成当然违反 ADR，但备选方案比较失真

[ADR 0002:13](../../docs/adr/0002-python-agent-service.md:13) 的原文是“不直接读写**业务数据库**”，不是禁止 Agent 拥有运行时存储。ADR 0003 约束的是业务能力调用和用户鉴权。因此：

**Python 直接访问独立拥有的运行时数据，可以符合两篇 ADR 的意图；同一 PostgreSQL 实例也不自动意味着违反边界。**

需要明确的边界是：Agent 不查询 `biz`，不在 Python 重算业务指标，Java 保留业务授权及写操作的权威性。冲突主要在现有迁移所有权，以及 [database.md:110](../../docs/database.md:110) 已将用量统计等规划在 `biz`。

建议比较以下方案：

| 方案 | 评价 |
|---|---|
| 同一 PG，独立 Agent 数据库或 schema，独立迁移入口 | 最值得验证；复用基础设施，保持运行时所有权清晰 |
| Java 保存任务元数据、授权、用量；Python 保存框架 checkpoint | 边界明确，但需要约定两个存储的收尾与恢复关系 |
| 首版只持久化任务输入、状态、结果，重启明确失败 | 成本最低，符合现有最低目标，可先验证后台产品需求 |
| Java 保存少量应用状态快照，经内部 API 访问 | 若接受应用级恢复，可批量保存；不能直接断言必须每节点 HTTP 往返 |
| 经 Java 自研完整 `BaseCheckpointSaver` | 耦合框架协议，确实不宜作为默认路线 |

计划第 48 行把“Java 状态 API”与“每个 checkpoint 都逐节点 HTTP”绑定，缺少依据。

### 2．D2 需要增加明确的集成规格

已核对锁文件：`langgraph=1.2.19`、`langgraph-checkpoint=4.3.1`、`psycopg=3.3.6`；未锁定 postgres saver 和 pool。不能套用旧版 LangGraph 教程。

| 项目 | 必须补充的约定 |
|---|---|
| setup 与权限 | DML-only 运行角色不能承担建表、ALTER、建索引。迁移身份与运行身份分离 |
| schema | saver SQL 使用未限定表名；每个池连接都必须设置正确 `search_path`，不能仅在一个启动连接上设置 |
| 迁移所有权 | 官方 saver 还维护 `checkpoint_migrations`。只能有一个迁移权威，不能让 Flyway 与启动 setup 各管一半 |
| 连接参数 | 按选定版本确认 autocommit、dict row factory、pipeline 和池生命周期 |
| 序列化 | `ModelUsage` 是自定义 dataclass；需真实往返测试及跨版本恢复测试，不能只测试普通字典 |
| 并发 | saver 内部锁不等于跨进程任务互斥，也不承担用户权限校验 |
| 删除 | 应用表级联不会自动删除 saver 表。要显式清理 thread，并阻止仍运行的 worker 重新写回 |

官方实现可核对 [异步 saver](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/aio.py)、[表结构与迁移](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/base.py)。这些是本次查阅的上游源码，最终仍应以锁定发行版为准。

尤其不要把 saver 的全部 migration 字符串直接搬进一个普通事务型 Flyway SQL：上游存在 `CREATE INDEX CONCURRENTLY`。

### 3．业务数据持久化是现有原则的实质扩展

[design.md:13](../../docs/agent/design.md:13) 要求业务数据实时查询、不进记忆；而 `TurnState.messages` 包含完整工具结果，checkpoint 会把持仓、余额等落盘。必须明确它是“限期保存的执行快照”，并定义恢复时的数据新鲜度。

建议：

- 工具结果记录查询时间和数据时间，恢复后按类型决定复用、重查或提示过期。
- 会话删除覆盖消息、事件、checkpoint、摘要和派生数据；日志、备份及 Langfuse 另有保留策略。
- 运行时数据 30 天与写操作审计 180 天分开管理。
- 不向前端暴露原始 checkpoint、内部提示词和执行凭证。
- 禁止用 pickle fallback 绕过序列化问题；采用明确类型允许列表。上游也要求限制 checkpoint 反序列化类型。[官方安全说明](https://reference.langchain.com/python/langgraph.store.postgres)。

“只存 user/assistant，所以不存业务数据”也不准确：最终回答本身可能含账户数字。

### 4．D3 的持久任务记录合理，租约和事件恢复仍缺关键语义

持久队列并不过度，现有 PostgreSQL 足以承担小规模任务。过重的是首版同时实现完整会话存储、逐事件回放、租约、多 worker、checkpoint 历史和未来确认状态，却没有先缩小可靠性承诺。

SSE 还需规定：

- `id:` 字段、`after` 与 `Last-Event-ID` 的优先级及非法游标处理；[现有编码器](../../agent/app/api.py:37) 没有事件 ID。
- snapshot 对应精确序号 N，后续只发送 `seq>N`；否则会重复或丢失。
- 回放切实时期间继续查库，通知只作为唤醒手段，不能成为唯一事件来源。
- 终态重连、游标超过末尾、事件已过保留期时的行为。
- delta 批量落库、慢订阅者背压、每用户连接上限和日志容量限制。

三秒断线重连测试只能覆盖正常路径，不能证明上述边界成立。

### 5．同用户并发、同会话并发和队列公平性缺失

[计划:155](../../docs/agent/long-horizon-plan.md:155) 只有每实例并发数，没有用户排队上限、全局队列上限、同会话串行规则。

两个任务可能读取同一段历史，完成时争抢 `message.seq`，并以完成顺序改变会话语义。建议首版同会话只允许一个活动任务；同用户设置 queued/running 上限，并明确拒绝码和公平调度策略。

创建任务还需要请求幂等键。POST 已成功但 202 响应丢失时，前端重试不应创建第二个收费任务。

### 6．P0-3 是独立行情迁移项目，不能当作小型前置修补

现状确实存在行情源不一致，但切源涉及：

- `latest_quote` 使用带时区时间，新日线按 UTC 日期聚合；旧 Agent 响应说明是北京时间 `LocalDateTime`。
- 新表 `volume` 是 NUMERIC，旧 `DailyBar.volume` 是 Long。
- `latest_quote` 没有旧工具使用的 `turnoverRate`。
- 演示数据、eval fixture 和期望 SQL 仍写旧表。
- 现有工具限制六位代码，新行情存储支持更广的 symbol。

证据：[AgentModels.java:99](../../src/main/java/com/xinwei/kurumistock/agent/AgentModels.java:99)、[V3:30](../../src/main/resources/db/migration/V3__market_bar.sql:30)、[fixture:20](../../agent/evals/fixtures/_base.sql:20)。

此外，本地已有 `origin/claude/marketdata-readers`，其中 `5d6d092` 已实施相关迁移，并新增另一篇 ADR 0011。建议协调复用该工作；不要在长程任务 PR 中重复实现，也不要把分钟线新工具夹带进去。

### 7．P0 longrun 不能直接用现有框架表达

需要修改的位置很具体：

| 位置 | 现状 | 所需扩展 |
|---|---|---|
| [schema.py:15](../../agent/evals/schema.py:15) | Turn 只有 `user` | 能力评测仍保留 turns；故障测试另建场景动作或测试驱动 |
| [schema.py:57](../../agent/evals/schema.py:57) | suite 只允许 tools/redteam | 加 longrun，或先用 tag 分组 |
| [schema.py:31](../../agent/evals/schema.py:31) | 只有最大工具次数等断言 | 增加必要的次数、用量、停止原因、任务状态断言 |
| [schema.py:88](../../agent/evals/schema.py:88) | Transcript 只有最终答案等 | 保存分轮结果、任务状态、恢复次数、事件一致性和部分费用 |
| [runner.py:68](../../agent/evals/runner.py:68) | 同步调用后检查最终记录 | 超时、清理、失败时用量、分 suite 汇总与门禁 |
| `origin/main:agent/app/eval_adapter.py:122–153` | `http.post` 完整读完后解析 SSE | 真正流式读取、主动断开、重连、取消、控制服务重启 |
| [checks.py:72](../../agent/evals/checks.py:72) | 无 judge 时跳过；跳过也可通过 | 质量门禁必须要求实际评分或确定性质量断言 |

建议把“模型能完成任务”与“运行时能承受故障”分开：后者用 FakeModel、真实 PG 和受控进程测试，无需真实 Key。

五只持仓也不天然需要十五次调用，现有 `get_positions` 已批量返回数据。应以正确完成分析为质量目标，调用次数只用于专门的容量测试。“10+轮”同样不是当前服务不能发十轮以上，而是只能保留最近十轮。

### 8．eval DB 模板克隆会受到连接池和 worker 的直接影响

[db.py:54](../../agent/evals/db.py:54) 直接执行迁移 SQL，再克隆模板；它不是 Flyway 本体。引入占位符或另一套迁移后，必须同步调整。

`origin/main:agent/app/eval_adapter.py:80–85` 还会强制删除并重建固定现场库。持久 worker 和 Agent 连接池上线后，这会断开运行中的任务、打断 checkpoint 写入；后台连接也会妨碍后续模板复制。

建议每次测试明确管理两个服务及所有池的生命周期；故障恢复测试在同一个运行库内重启 Agent，不在任务中途换库。测试迁移账号与生产 DML 账号分开，另补真实最小权限测试。

### 9．上下文压缩和质量验证不能推迟为提示词细节

[计划:111](../../docs/agent/long-horizon-plan.md:111) 实际只写了工具结果截断；这不等于上下文压缩。直接按字符截断 JSON 会破坏结构，也可能删除用户真正需要的股票。

需要结构化裁剪、完整工具调用/结果配对、摘要来源和新鲜度、压缩前后质量测试，并计入压缩模型的费用。长报告之后，[memory.py:75](../../agent/app/memory.py:75) 的 16k 字符历史裁剪还可能直接丢掉整轮长回答。

P3 数字校验也不能只检查“数字在工具结果中出现过”；应绑定股票、字段、单位和时间。恢复后的跨时间持仓与报价，尤其不能假装是同一时点快照。

### 10．前端、部署和观测尚未形成可交付闭环

任务 API 没有列表或会话历史读取接口。刷新后若丢失 taskId，前端无法发现仍运行的任务。需补任务发现、按用户保存游标、退出登录清理、网络断开与主动取消的区别。

当前前端使用带 Authorization 的 fetch 读流；新 GET SSE 也不能直接换成不带自定义鉴权头的原生 EventSource。`origin/main:frontend/src/core/services/AgentService.ts:58–70` 还没有解析事件 ID。

部署至少补：迁移先行、worker 启停与优雅退出、DB 断连策略、连接池上限、备份恢复、readiness、总开关对已入队任务的作用。租约使用数据库时间，进程内耗时使用 monotonic；重启后墙钟预算不能重新计时。

观测应包含排队时长、过期租约、重放次数、未知 usage、取消延迟、checkpoint 失败和清理失败。跨重启保留 task/attempt/trace 关联，不能只写“每任务一个 trace”。

## 次要问题与措辞

- 第 18 行的“16k 字”应写成“每次构造模型输入时，历史文本最多约 16k 字符”；它不是存储总容量。
- 第 22 行“模型单次超时 60s”应注明是 SDK 客户端超时配置，不能当作整次生成的严格墙钟 deadline。
- `AGENT_MAX_TOOL_CALLS` 同时被称为“单轮”和“单任务”上限，必须统一。
- 暂不实现 P4 时，不建议提前开放 `waiting_confirmation` 状态；否则终态清理、超时和恢复都要处理一个无法完成的状态。
- “无 checkpoint 降级重跑”应改成显式、受预算约束的重试策略，保留原任务费用与失败原因。
- 任务状态、停止原因、HTTP 错误码要分层定义；例如 timeout 与 expired、failed 与 budget_exhausted 的关系。
- 数据模型是草图，应明确标注；后续需补 NOT NULL、外键、取消字段、deadline、attempt、版本及输入位置。
- ADR 编号和迁移编号应在合并前重新分配，不能提前固定 0011/V4。
- “现有 128 条测试通过”缺少绑定 SHA 和运行报告；本次未运行，不能确认这个数量或通过状态。

## 事实核对表

以下逐条对应计划第 1 节。

| 计划中的断言 | 核实结果 | 证据与修正 |
|---|---|---|
| 单轮最多 8 次工具调用、4096 输出 token，用完不再给工具 | **属实** | [turn.py:29](../../agent/app/graph/turn.py:29)、[turn.py:75](../../agent/app/graph/turn.py:75)。4096 是整轮累计输出预算，包含工具调用响应消耗 |
| 到达上限直接结束，无自动续轮 | **不准确** | 没有自动续轮属实；工具次数用完后仍会调用一次不带工具的模型作答。[测试:74](../../agent/tests/test_app_chat.py:74) |
| 进程内会话：10轮、16k字、2h、每用户20会话，只存最终问答 | **不完整** | 10轮、TTL、会话数属实；16k 是读历史时的裁剪。[memory.py:33](../../agent/app/memory.py:33)、[chat.py:64](../../agent/app/chat.py:64)。问答仍可能包含业务数字 |
| 图无 checkpointer，断开取消本轮 | **属实** | [turn.py:155](../../agent/app/graph/turn.py:155)、[测试:204](../../agent/tests/test_app_chat.py:204)。现有测试只证明生成器关闭后的收尾，未证明上游停止收费 |
| 每日额度、频率、熔断都在内存 | **不完整** | 这三者属实；但遗漏已经确定的全站人民币预算，以及 origin/main 中文件持久化的实现。[design.md:79](../../docs/agent/design.md:79) |
| 单次 HTTP/SSE，没有后台队列或调度 | **属实** | [api.py:48](../../agent/app/api.py:48)、[main.py:43](../../agent/app/main.py:43) |
| 模型60s、Java10s、工具串行 | **不完整** | 配置与串行执行属实；模型/HTTP 超时不等于任务 deadline，Java 读请求可重试。[model.py:96](../../agent/app/model.py:96)、[config.py:22](../../agent/app/config.py:22)、[client.py:60](../../agent/app/kurumi/client.py:60) |
| 只有9个只读工具，P4未实现 | **属实** | [tools.yaml:7](../../agent/evals/tools.yaml:7)、[registry.py:56](../../agent/app/tools/registry.py:56)。目录中另有未来写工具定义，但未暴露执行 |
| 28条，20 tools/8 redteam；27单轮/1两轮；真适配器未合并 | **不准确** | 用例数量及轮数属实，且部分是未来写操作用例；适配器“未合并”已过时，`a11697e` 已在本地 origin/main 历史中 |
| Agent读旧行情表，交易读latest_quote | **不完整** | Agent 部分属实。[MarketRepository.java:60](../../src/main/java/com/xinwei/kurumistock/agent/MarketRepository.java:60)。交易在 dev 可回退旧表，[ADR0009:17](../../docs/adr/0009-server-side-pricing-from-latest-quote.md:17)；另有行情读取迁移分支需协调 |

第 1 节漏掉的关键约束是：**JWT 转发、全站人民币预算、现有软额度语义、checkpoint 与业务数据新鲜度、构建迁移隔离，以及已合并的前端/e2e 实现。**

## 对阶段／PR 顺序的修订建议

建议按以下顺序推进：

| 顺序 | 内容 | 进入下一步的条件 |
|---|---|---|
| 1 | 固定最新 main 基线，修正文档与已合并状态；协调行情分支 | 不重复开发，预算与接口现状明确 |
| 2 | ADR 决定存储所有权、迁移入口、后台身份、恢复语义和取消承诺 | B1–B6 有可实现规格 |
| 3 | 扩展评测 schema／报告，建立 FakeModel 故障测试驱动 | 能表达预算、断线、取消及受控重启 |
| 4 | P1 限额与预算统一，再实现正文续写、协议错误处理和压缩 | 真实模型验证质量与成本；旧 `/chat` 默认行为明确 |
| 5 | Agent 独立数据层与最小权限迁移，单 worker 后台任务 | 创建幂等、权限、额度、取消、任务发现一起可用 |
| 6 | 最小前端闭环：创建、查看、断线恢复、取消、刷新恢复 | 不依赖未来 plan 节点 |
| 7 | 接入锁定 saver，完成故障窗口与收尾恢复测试 | 重启、重复执行、事件和费用均符合声明 |
| 8 | 确有需求再引入租约转移、多 worker；最后增加规划节点和质量校验 | 旧 worker 失效机制和跨进程预算通过测试 |

若自动重启恢复是首版硬要求，第 7 步应与第 5 步合并为一个纵向切片，并提前做技术验证；不能先上线缺少权限、额度和取消的 P2-3，再靠 P2-4 修补。

工期方面，原表合计约 **26–34 人日**，算术上与单人六至七周接近。但它没有充分计入评测驱动改造、后台授权、迁移隔离、故障窗口验证和部署。对“单 worker、重启明确失败”的 MVP 尚可讨论；对当前全部硬指标，这是偏乐观的估计。两人四周尤其受上述串行决策与集成路径限制。

仓库流程还要写进各阶段验收：

- 每个实现 PR 完成一轮完整 diff 的 DeepSeek 审阅、逐条核实、最终 head 本地全部 CI、带署名的结果评论；合并使用 merge commit 和 expected head SHA。[AGENTS.md:10](../../AGENTS.md:10)、[AGENTS.md:74](../../AGENTS.md:74)。
- Actions 目前只有手动触发，nightly 不能当作已经存在的门禁。[ci.yml:3](../../.github/workflows/ci.yml:3)。
- 新依赖必须同步 `pyproject.toml`、`uv.lock`，否则 `uv sync --locked` 会失败。
- Java 接口变化要重新生成契约及 Python 客户端，并补安全测试；Python 任务协议还需单独建立契约与兼容测试，单写 README 不足以验收。
- 原版提示词不可直接改，新增版本、校验和及评测报告。[prompts:70](../../agent/app/prompts/__init__.py:70)。
- 仅文档 PR 可按约定免 CI；改配置、工作流、契约或迁移的 PR 不适用。
- 真实模型 Key 只注入运行评测步骤，保持 origin/main 已有隔离方式；故障恢复测试使用假模型。真实 longrun 另设总调用次数、超时和费用预算，报告失败尝试的消耗。

## 最值得保留的三点

1. **将任务生命周期与 HTTP 连接分离。**这是支持断线继续执行的必要产品边界。
2. **先建立基线，再扩大执行能力，并设真实模型验证门。**前提是把质量评测与故障测试分开，避免靠输出长度和调用次数判断成功。
3. **维持业务工具只读、计算与授权留在 Java，写操作独立立项。**这能限制恢复重放的影响，也让当前阶段有机会控制住范围。