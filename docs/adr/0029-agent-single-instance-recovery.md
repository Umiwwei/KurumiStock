# 0029. Agent 单实例跨重启恢复：任务级令牌、checkpoint、恢复协议与持久额度

- 状态：已接受（决策范围由维护者于 2026-11-14 确认；实现分四个 PR：F0 文档、F1 任务级令牌 #116、F2 checkpoint 与恢复 #118、F3 持久额度与长程 e2e 门禁，F3 的取舍见文末「F3 实现记录」）
- 日期：2026-11-14
- 部分取代：[0024](0024-agent-runtime-event-log-and-delegation.md) 第 3 条「不自动恢复执行」中关于恢复的部分（单实例租约、不持久化登录令牌、不重放写工具仍然有效）
- 补充：[0013](0013-long-horizon-mvp-in-process-tasks.md)、[0014](0014-long-horizon-d1-d3-confirmed.md) 里留给 Full 阶段的 D2/D4/D5/D6/D9

> 编号说明：任务最初预留的 0025 已被 [0025 资金冻结](0025-funds-freeze-ledger-quote-freshness.md) 占用，本篇顺延为 0029。

## 背景

MVP（0013/0014）和运行时基础改造（0024，PR #106）之后，Agent 已经有：独立 `agent_runtime` schema 与
`python -m app.journal_migrate` 迁移入口、只追加的交互事件日志、Java 签发的 RSA 受限委托（≤10 分钟、不超过登录
剩余寿命、scope 为 read / memory / propose）、统一任务入口、数据库会话级租约（同一时刻只有一个 Agent 实例）。

仍然没有的是「重启后接着干」：重启时未完成的任务只会被标成 `interrupted`，因为 (1) 重启后没有可用身份，
委托早已过期，登录 JWT 又不能落库；(2) 没有 checkpoint，不知道执行到哪一步；(3) 没有恢复协议，
接上 checkpoint 不等于可以安全地重复执行（模型调用已发出但用量未记账、工具结果拿到了但 checkpoint 没写等窗口）；
(4) 用户日额度还在进程内，重启后清零。

长任务（几十次工具调用、分钟级）遇到发布或崩溃就整个丢掉，用户要重新提问并重新付费。本篇决定做到「**单实例**
重启后能安全地继续」，不引入多 worker。

## 决策

### 1. 范围

做：任务级令牌、LangGraph checkpoint、恢复协议、持久用户额度、对应的长程 e2e 门禁。

不做（明确留给后续，不能凭本篇宣称支持）：多 worker、租约转移、共享月预算。
继续沿用 0024 的单实例数据库会话级租约；全站月预算 `MonthlyBudget` 仍是 `AGENT_STATE_DIR/budget.json`
单实例文件。P4 写工具、确认卡片、写操作幂等键不在本篇范围；本篇只规定「写工具恢复时不得重放」（第 6 条）。

### 2. 任务级令牌

目标：任务在登录会话还有效期间，重启后仍能以**只读**身份调用 Java，同时不把登录 JWT、也不把任何长期可用的
凭据交给数据库。

**形态：Java 持有授权记录（grant），Agent 只存引用。** 不把令牌本身落库。

- Java 新增 `agent_task_grant` 表（Java Flyway，`biz` schema，记录属于 Java）：
  `grant_id`（uuid）、`user_id`、`task_id`、`delegation_jti`（唯一约束）、`scopes`、`not_after`、`revoked_at`、`created_at`。
- **签发（换取）**：沿用现有流程，浏览器用登录 JWT 向 Java 要 10 分钟委托交给 Agent。委托新增 `lexp` 声明
  （签发时登录 JWT 的到期时间）和 `jti`。Agent 创建任务时用该委托调
  `POST /internal/agent/task-grants`（只接受委托，不接受登录 JWT、任务令牌）换取 grant：
  `not_after = lexp`（所以绝不超过签发时登录 JWT 的剩余寿命，当前登录 TTL 12 小时）；
  scope 取任务实际需要的子集，限于 `read`、`memory`，**不含 `propose`、交易和确认**；
  Java 返回 `grant_id` 和第一枚任务令牌。
  **换取对同一 `jti` 幂等**：同一 `jti` 且 `task_id` 相同，返回已有 grant 并签发新的任务令牌；`task_id` 不同返回 409。
  防重放记录在 grant 表的 `delegation_jti` 唯一约束里，随数据库持久，Java 重启不丢。
  为让重试能命中同一 grant，带 `Idempotency-Key` 的任务其 `task_id` 由 `(user_id, key)` 确定性派生（uuid5），
  不带 key 的请求没有重试语义，每次新建。任务创建事务失败或回滚时，Agent 调撤销接口清理孤儿 grant，
  清理失败的也会在 `not_after` 到期后由 Java 定时清理。
- **任务令牌**：Java 用与委托相同的 RSA 私钥和 JWKS 签发，`aud` 为专用受众 `agent-task`，声明含
  `sub`（user_id）、`task_id`、`grant_id`、`scope`。有效期 `min(30 分钟, grant.not_after - now)`，
  单枚令牌同样不会超过登录寿命。内部只读/记忆接口按 scope 接受它；签发委托、换取 grant、交易、确认、
  P4 的 propose 接口都拒绝它（`AccessControlIT` 补用例）。Java 校验每个请求时都检查 grant 未撤销（按主键查询，
  带最长 5 秒的内存缓存），**撤销最迟 5 秒后对所有内部接口生效**；这是硬要求，不以「依赖短寿命」作退路，
  性能不足时优化查询或缓存，不放宽撤销延迟。
- **续签**：`POST /internal/agent/task-grants/{grant_id}/renew`，凭服务令牌 + `grant_id` 调用，Java 按
  grant 记录里的 user_id 签发新令牌，`exp ≤ min(now + 30 分钟, not_after)`，grant 已撤销或已过期返回 401。
  续签发生在令牌过期前或重启恢复时。`not_after` 不会因续签延长，续签链的上限就是原登录 JWT 的到期时间。
- **落库内容**：`agent_runtime` 的任务行只存 `grant_id`（和 `grant_not_after` 的副本，仅用于快速判断恢复资格）。
  数据库泄露只暴露一个引用，持有引用者还需要服务令牌才能续签，且受限于只读 scope 和 `not_after`。
  残余风险：同时攻陷 Agent 进程（持有服务令牌）和数据库的攻击者，能在 `not_after`（≤12 小时）内以
  该用户的只读身份读数据；这与 Agent 进程运行期间内存里持有任务令牌的风险同级，不扩大 scope。
- **撤销**：任务进入终态（完成、失败、取消、`interrupted` 判定为不可恢复）、会话删除、用户取消时，
  Agent 调 `DELETE /internal/agent/task-grants/{grant_id}`；Java 侧提供按 `user_id` 批量撤销，在账号停用、管理员强制下线、以及将来加入改密/登出使登录失效的功能时调用。
  现状：登录是无状态 JWT，服务端没有登出和改密使旧 JWT 失效的机制，grant 的上限（`lexp`）因此与登录 JWT 本身的暴露窗口一致，
  不比它更长；若以后登录增加服务端失效机制，必须同步触发按用户撤销（F1 验收里留测试占位）。
  到期的 grant 由 Java 定时清理。
- **过期**：恢复或运行中续签失败（401，grant 过期/撤销）统一以 `failed`、原因码 `auth_expired` 结束任务（`auth_expired` 是原因码，不是独立状态）：不重试、不降级、
  保留已产生的部分回答与事件，并撤销 grant。只有 Java 返回 401（grant 过期/撤销）才算；5xx、超时等临时故障按可重试处理（见第 5 条判定）。任务 deadline 不得超过 `grant.not_after`，创建时校验。

### 3. checkpoint

- 使用**锁定版本**的 LangGraph `AsyncPostgresSaver`（`pyproject` 精确锁定 `langgraph` 与
  `langgraph-checkpoint-postgres`，升级须重新跑恢复测试），表放在 `agent_runtime` schema。
- **单一迁移权威**：saver 的 `setup()` DDL（含 `checkpoint_migrations`、`CREATE INDEX CONCURRENTLY`）只由
  `python -m app.journal_migrate` 在迁移账号（表所有者）下、自动提交模式执行，**不进入 Java Flyway，也不进入
  普通事务脚本**。运行账号只有 DML 权限，不能建表；API 启动时只校验 `checkpoint_migrations` 的版本与锁定版本
  期望一致，不一致拒绝启动，不自行升级。每个连接显式设置 `search_path=agent_runtime`。
- **序列化**：使用显式类型允许列表（只允许消息、任务状态里实际用到的类型），**禁止 pickle 回退**；遇到
  允许列表之外的类型，反序列化失败视为 checkpoint 不可用，任务按第 5 条判为 `interrupted`，而不是放宽列表。
- **日志才是权威，checkpoint 是加速。** saver 写入使用自己的连接，无法与事件日志写入在同一事务内带 epoch 条件。
  所以：每次 `put` 之后，在带 epoch 校验的事务里追加一条 `checkpoint_committed(checkpoint_id, epoch, attempt)` 事件；
  恢复时**只信任被该事件引用的 checkpoint**，其余（旧 epoch 的迟到写入、写了 checkpoint 但没写事件）一律忽略。
  恢复必须用事件里的 `checkpoint_id` **精确加载**，不读 saver 的 thread latest 指针（旧进程的迟到写入可能污染它）；
  验收包含「latest 被旧 epoch 污染时仍能恢复」用例。未被引用的 checkpoint 与 pending writes 随 thread 一起清理。
- **thread 与清理**：thread_id = `task_id`。任务进入终态后立即删除其 thread（`adelete_thread`）；
  未终态的任务 thread 与 0024 的 1 天业务快照保留期对齐，到期删除；会话删除在「取消并等待活动任务」之后
  级联删除其下所有任务的 thread；每分钟的清理任务同时扫描孤儿 thread（任务行已不存在）。
- **业务/行情数据的新鲜度**：工具结果会进入 checkpoint（持仓、余额、行情）。遵循 0024：保留不超过 1 天，
  且**恢复后不复用**。建议做法：恢复时保留对话与推理结构，但把 checkpoint 里全部业务、行情、记忆类工具结果
  按 `context_policy` 替换为「结果已过期，需重新查询」占位符，系统提示要求模型对依赖这些数据的结论重新调用工具；
  恢复后允许额外的工具调用**次数**（与原上限等量），但任务总 token 预算不放宽，额外调用产生的 token 仍计入并受其约束。
  这样不会出现「用重启前的持仓算重启后的结论」。

### 4. 持久用户额度

- 用户日 token 搬进 `agent_runtime.usage_daily(user_id, day, tokens, reserved_tokens)`，只存用户日额度；任务用量存在任务行上。
  两者都与 `usage` 事件在同一事务里累加，准入读 `tokens + reserved_tokens`，因此并发调用不会超发；重启后不再清零。进程内的频率限制和熔断仍留在内存（短周期、重启归零可接受）。
- **模型调用前预留、调用后结算。** 发起调用前在同一事务里把单次响应上限加进 `reserved_tokens`，记 `attempt` 为 open；结算时扣掉预留、加上实际用量。
  恢复发现 open 的 attempt（用量未知）时，**按预留的上限计入**日额度和任务预算，并把同一数额计入月预算，
  宁可多记，不会少记。
- 全站月预算保持 `MonthlyBudget` 文件（单实例），不在本篇迁移；usage 事件可用于对账。共享月预算是多 worker 的前置条件，
  留给后续。

### 5. 恢复协议

**持久化先于执行。** 任务创建事务内先落库：原始用户消息事件、会话版本（上下文起点）、预算（任务 token/输出/工具/墙钟）、
`deadline_at`、`grant_id`、模型与提示词版本指纹、`epoch`、`attempt`、`recover_count`。
`Idempotency-Key` 记录与任务行在**同一事务**提交；重试命中时返回已提交的 taskId，不重复建任务、不重复换 grant、不重复计费。
202 在这笔事务提交之后才返回；未提交就崩溃的任务不存在，客户端用 `Idempotency-Key` 重试即可。

**epoch。** 每次实例获得租约时把全部未终态任务的 `epoch` 加 1（同一事务），之后该进程所有写事件、更新任务行、
追加 `checkpoint_committed` 都带 `WHERE epoch = :mine`，条件不满足就停止执行。租约保证旧进程已死，
epoch 是抵御「旧进程迟到写入」和后续多 worker 的防线。

**attempt。** 每次外部调用（模型、Java 工具、检索）发起前生成 `attempt_id` 并以 `attempt_open` 事件落库，
返回时写 `attempt_close`（成功/失败、用量）；调用 Java 时把它放进 `X-Agent-Attempt` 头，便于对账。
重试和恢复使用新的 attempt。

**interrupted 与可恢复的判定。** 启动并获得租约后，扫描 `queued`/`running` 任务。

**第 0 步：短路。** 已有 `final` 事件的任务不走下面任何判断（不续签、不查 checkpoint、不查预算），
只补写终态并撤销 grant（窗口 10）。

其余任务**同时满足**下列条件才恢复；不满足时按原因分别结束：条件 1 为 `cancelled`，条件 3 的 401 为
`failed(auth_expired)`，其余为 `interrupted` 并写明原因码：

1. 没有取消请求，会话未删除（取消标志也持久化，停机期间的取消在启动时生效为 `cancelled`）；
2. 未超过 `deadline_at`，且任务年龄在 1 天业务快照保留期内；
3. grant 未撤销且 `not_after` 未到，能成功续签；续签返回 401 才是 `failed(auth_expired)`；Java 5xx/超时则按退避重试，
   最多重试 5 分钟，仍失败标 `interrupted(auth_unavailable)`，不当成永久失败；
4. 存在被 `checkpoint_committed` 引用且能按允许列表反序列化的 checkpoint，或者尚无 checkpoint 但原始输入完整
   （此时从头开始新 attempt）；
5. 模型与提示词版本指纹兼容（不兼容时不恢复，避免换了提示词后接着旧状态跑）；
6. `recover_count < 2`（同一任务最多自动恢复两次，防止崩溃循环）；
7. 没有「写入未决」的写工具请求（第 6 条）；
8. 预算与额度仍有余量（含第 4 条按上限计入的未结算 attempt）。

恢复成功写 `task_recovered(epoch, from_checkpoint_id)` 事件，向重连的客户端发 `recovered` 与 `answer_reset`
（重启前已推送的 delta 不持久，部分回答作废，最终答案是权威）。

**故障窗口与处理**

| # | 故障发生在 | 重启后的状态 | 处理 |
|---|---|---|---|
| 1 | 任务创建事务提交前 | 任务不存在 | 无；客户端凭 `Idempotency-Key` 重试 |
| 2 | 创建已提交，尚未开始执行 | `queued`，无 checkpoint | 从头开始，新 attempt |
| 3 | 模型调用已发出，usage 未落库 | attempt 仍 open | 作废该 attempt，按预留上限计费（第 4 条），新 attempt 重调 |
| 4 | delta 已发给客户端，未落库 | 部分回答不持久 | 发 `answer_reset`，从最近的有效 checkpoint 重新生成 |
| 5 | 读工具已发出，未返回 | attempt 仍 open | 读工具幂等，新 attempt 重查 |
| 6 | 工具结果已返回，checkpoint 未写 | 最近的有效 checkpoint 早一步 | 同上，重查（数据反正要重查） |
| 7 | checkpoint 已写，`checkpoint_committed` 未写 | checkpoint 无引用 | 忽略该 checkpoint，退回上一个被引用的 |
| 8 | checkpoint 与事件都已写，任务未推进 | 有效 checkpoint | 从该点继续 |
| 9 | 最终消息已生成，终态事件未落库 | 无 `final` 事件 | 重新生成；最终消息追加受 `(task_id, 'final')` 唯一约束，保证只有一条 |
| 10 | 最终消息已落库，任务行未改终态 | 有 `final` 事件 | 只补写终态与撤销 grant，不再调模型 |
| 11 | 写工具请求已记录，结果未知 | 请求事件无结果 | 不重放；标 `interrupted(write_in_doubt)`（第 6 条） |
| 12 | 停机期间收到取消或会话删除 | 取消标志已持久 | 启动时按取消/删除处理，不恢复 |
| 13 | 旧进程在租约丢失后仍在写 | epoch 已加 1 | 带 epoch 的写全部失败，旧进程退出 |
| 14 | grant 到期/撤销 | 续签 401 | `failed`，原因码 `auth_expired`，不重试 |
| 15 | usage 已落库，月预算文件未更新 | 日额度已计，月预算偏低 | 启动时用 usage 事件对账补记月预算 |

### 6. 写工具恢复时不得重放

P4 写工具（propose 等）在未来出现时：请求发出前先落 `tool_write_requested` 事件并带写幂等键；
**恢复路径永远不重放写调用**。存在请求事件但无结果事件的任务，一律 `interrupted(write_in_doubt)`，
由用户在确认界面或 Java 订单/待确认列表里核对，Agent 不自行判断「应该已经成功」。
任务令牌不含 `propose` scope，所以本篇范围内写工具根本不可达，该规则是给 P4 留的硬约束并有测试占位。

### 7. 并发与幂等（D9）

沿用 0024 的统一任务入口：同会话单活动任务、`POST /v1/tasks` 的 `Idempotency-Key`（作用域 `(user_id, endpoint)`，
同 key 不同请求体 409）。恢复不产生新任务，不改变 taskId，客户端重连后按任务发现接口找回。

### 8. 分阶段交付

| 阶段 | PR | 内容 | 验收条件 | 估算 |
|---|---|---|---|---|
| 0 | 本 ADR PR | ADR、计划、索引同步 | 文档评审通过；只改文档，不跑 CI | 0.5 天 |
| 1 | 任务级令牌（Java + Agent） | `agent_task_grant` 迁移；委托加 `lexp`/`jti`；换取、续签、撤销接口；Agent 用任务令牌执行任务、自动续签、`auth_expired` | 任务令牌不能调交易、确认、签发、换取、propose 接口；`exp` 不超过登录剩余寿命；续签不延长 `not_after`；撤销后续签失败；委托 `jti` 换取幂等（同 task 返回同一 grant、异 task 409），任务创建回滚后同 `Idempotency-Key` 重试成功且不重复换 grant；撤销在 5 秒内对内部接口生效，用户取消后令牌不可再用；数据库与日志中无令牌原文；`AccessControlIT` 与 Agent 单测覆盖 | 4–5 天 |
| 2 | checkpoint 与恢复协议 | 迁移入口执行 saver DDL；`AsyncPostgresSaver`、允许列表序列化；epoch/attempt/`checkpoint_committed`；启动扫描与判定；恢复时数据过期占位；清理与删除级联 | 第 5 条故障窗口表 15 项各有测试，窗口 3–10 用 kill 注入真实 PG + FakeModel 验证，窗口 11 用合成写工具验证「不重放」规则（真实写工具留到 P4）；恢复后最终答案只有一条；旧 epoch 写入被拒；pickle 回退被拒；运行账号不能建表；会话删除与到期清理删除 checkpoint；迁移空库、升级两种路径 | 7–9 天 |
| 3 | 持久额度与长程 e2e 门禁 | `usage_daily`、预留/结算与未知用量按上限计入；月预算对账；长程 e2e 加「运行中重启」场景并纳入发布门禁；文档与部署说明 | 重启后日额度不清零；崩溃循环被 `recover_count` 截断；`--suite longrun --require-suite longrun` 含重启用例通过；AGENTS.md 完整本地 CI 通过并记录费用 | 4–6 天 |

阶段 1 → 2 → 3 顺序依赖（恢复需要令牌；额度结算依赖 attempt）。合计约 15–21 人日，
与计划里 Full 估算（+21–31）相比去掉了多 worker 租约转移与共享预算。

## 考虑过的其他方案

- **令牌加密后落库**：重启后直接解密使用，不需要 Java 参与续签。没选：数据库与加密密钥同时泄露就拿到可直接使用的
  令牌，撤销也只能靠到期；存引用 + Java 持有记录可以随时撤销、可审计，代价是恢复时依赖 Java 在线。
- **令牌只放内存、重启即失败**：就是 0024 现状，长任务重启后必丢，达不到本篇目标。
- **checkpoint 自研、写进事件日志**：不依赖 LangGraph 内部格式，但要重写图状态序列化与恢复，收益低于风险。
  官方 saver 配合「日志为权威」的引用规则足够。
- **saver 的表交给 Java Flyway**：违反 0007 隔离与 0024「独立迁移入口」，且 saver DDL 含
  `CREATE INDEX CONCURRENTLY`，不能放事务脚本。
- **恢复后复用 checkpoint 里的业务数据**：省 token，但会让结论基于重启前的持仓/行情，违反 0024 的新鲜度原则。
- **一并做多 worker 与共享月预算**：需要租约转移、预算原子预留、跨进程取消，范围翻倍；单实例已覆盖当前部署形态。

## 后果

- 好处：长任务在发布和崩溃后能继续；用户日额度不再因重启清零；恢复的每个窗口有明确且可测试的结论。
- 代价：Java 新增 grant 表与三个内部接口，任务运行期间 Java 成为恢复的依赖；
  checkpoint 增加一份短期业务数据存储面（终态即删，未终态 ≤1 天），备份与账号权限要求同 0024。
- 取舍：恢复后重查数据会多花 token；`recover_count` 上限和 `interrupted` 判定宁可保守，用户看到 `interrupted` 时重新提问。
- 文档同步：[database.md](../database.md)「规划中的表」一节 里「Agent 的待确认操作、审计日志、用量统计放 `biz`」仍指 Java 拥有的数据；
  `usage_daily` 与 checkpoint 属于 `agent_runtime`，P4 落地时再统一表述。
- 后续跟进：多 worker 租约转移与共享月预算（另开 ADR）；P4 写工具的写幂等键与确认流；
  LangGraph 升级时的 checkpoint 兼容策略（先跑恢复测试，不兼容就让存量任务 `interrupted`）。

## F2 实现记录（补充与取舍）

F2（checkpoint 与恢复协议）按上文实现，细节上做了下面这些取舍，ADR 的决策本身没有改：

- **恢复的是带任务授权的任务**：`/v1/chat` 的任务没有 grant，重启后没有可用身份，仍标 `interrupted(no_grant)`；它们也不做 checkpoint 和 attempt 记录，事件量不变。
- **优雅停机也走恢复**：能恢复的任务在停机时只停止 worker，状态留在 `running`、授权不撤销，下次启动按恢复协议处理（和崩溃一致）；无法恢复的任务停机时仍标 `interrupted`。
- **写工具与 checkpoint 的先后**：除了「有请求没有结果」，写工具请求出现在所选 checkpoint 之后（哪怕结果也已落库）同样按 `interrupted(write_in_doubt)`：从那个 checkpoint 恢复会再执行一遍写工具，恢复路径永远不重放写调用。
- **窗口 9 的判定**：图已经跑完、只差终态事件的 checkpoint（没有后续节点）不作为恢复点，退回上一个还有后续节点的，重新生成最终回答。同一任务的 `turn.completed` 在重新生成时覆盖旧的（先删后插，运行账号没有 UPDATE 权限），重新生成的任务读历史时排除自己。
- **attempt 不单独建列**：任务行没有 `attempt` 计数，attempt 以 `attempt_open` / `attempt_close` 事件为准（事件是权威）。
- **未结算 attempt 的计入**：按预留上限计入任务用量、进程内日额度和月预算；计入的部分不占任务输出预算（见 `ModelUsage.carried_output_tokens`），否则默认配置下恢复后的任务没有输出额度。预留只在 attempt 打开时写入事件，`usage_daily` 的持久预留与结算在 F3 完成（见文末「F3 实现记录」）。
- **窗口 15 与月预算对账**：只做到「月预算文件」这一层：用量在 `attempt_close` 落库之后才记月预算，已记账 attempt 随 `budget.json` 保存，启动时按 `saved_at` 对账补记。用户日额度当时仍在进程内存里、重启清零，F3 已持久化。
- **thread 清理走 SQL**：终态、到期、孤儿、会话删除的 thread 删除用和日志同一连接的 `DELETE`（与 saver 的 `adelete_thread` 等价，保证和终态写入同一事务），不通过异步 saver 调用。
- **恢复时不复用 pending writes**：恢复前清掉所选 checkpoint 上挂着的 pending writes，同一步里已完成节点的结果（含旧的工具结果）不复用，从该 checkpoint 起整个节点重新执行。
- **新增 SSE 事件**：`recovered`、`answer_reset`（任务事件流，Agent README 记录），前端（`AgentService.ts`、`AssistantPage.vue`）已处理：`answer_reset` 清空已显示的回答，`recovered` 在状态栏提示；重连时 seq 不超过 snapshot 边界的回放事件（含 `answer_reset`）不再分发，以 `snapshot.partialAnswer` 为准；终态以 `done.answer` 为准。
- **运行时开关**：`AGENT_RECOVERY_ENABLED`（默认开），关闭后回到「重启即 `interrupted`」，用于紧急回退。

## F3 实现记录（补充与取舍）

F3（持久额度与长程 e2e 门禁）按第 4、8 条实现，决策本身没有改，下面是落地时的取舍：

- **表与迁移**：`agent_runtime.usage_daily(user_id, day, tokens, reserved_tokens)`，迁移 V4（`python -m app.journal_migrate`），运行账号授 DML，审计账号不授权。`day` 是北京时间（固定 +08:00，与 `app.quota.TZ` 一致）的自然日，由 Agent 传入，不用数据库时区；跨零点的调用记在它开始的那一天。
- **预留是条件更新**：每次模型调用前一条 `UPDATE ... WHERE tokens + reserved_tokens < 额度` 加上预留（单次响应上限），行锁让并发预留逐个判断，没有余量就不发请求；只差一点的最后一笔可能越过额度至多一个预留量（输入 token 调用前未知，预留只覆盖输出上限），之后全部拒绝。并发测试用多个独立连接同时预留，断言成功数和总预留量精确。
- **轮中用尽的行为变化**：以前轮开始时有余量就能跑完整轮，现在额度在轮中用完时，下一次模型调用前任务以 `daily_quota_exceeded` 结束（已产生的回答保留）。这是「不超卖」的直接结果，不是单独的新规则。
- **结算口径**：成功按实际用量；失败（模型报错、超时）没有用量，按 0 结算；被取消的调用（用户取消、客户端断开、停机）有没有计费未知，按预留上限计入。第三条是与 F3 之前的偏差（以前被取消的调用不记日额度）。
- **预留与结算不和事件同一事务**（偏离第 4 条「与 usage 事件在同一事务里累加」的字面写法）：F2 没有给任务行加用量列，`/v1/chat` 的调用也没有 attempt 事件，所以预留和结算是各自独立的事务。取而代之的是单向的对账规则：取得租约后（此刻不会有别的实例）把库里所有残留的 `reserved_tokens` 按上限转成 `tokens`。任何崩溃窗口（预留后未开始、调用中、attempt_close 已写未结算）都只会让日额度偏多，不会偏少，且最多多一个预留量。
- **和 F2 对账逻辑的衔接**：恢复任务里未结算的 attempt 仍在 `TaskRegistry._settle_open_attempts` 里作废并记月预算、计入任务预算（`carried_output_tokens`），但**不再**记日额度——启动时的统一转换已经计入，重复记会双倍。不能恢复的任务同理，所以窗口 3 里「按预留上限计入日额度」只发生一次。
- **保留与清理**：超过 7 天的行由 `purge` 删除（只有当天的行会被读，更早的只留作排障）；行不属于任何会话，删除会话不改变额度。
- **没有持久化的**（ADR 没有要求，保持不变）：频率限制（10 次/分钟）、熔断（60 秒）；全站月预算仍是 `budget.json`。没有 `AGENT_DB_URL` 的测试应用用进程内计数，接口相同。
- **门禁**：`evals` 的用例支持 `transport: tasks`（`POST /v1/tasks` + 事件流 + `Last-Event-ID` 重连）和 `restart`（收到第 N 个 `tool_result` 后 `SIGKILL` Agent 进程组再拉起），Agent 由 `evals/agent_proc.py` 监督。`longrun/portfolio-review-restart-001` 断言恰好恢复一次、事件序号跨重启严格递增且终结事件唯一、`/v1/quota` 的增量不少于回答报告的用量也不超出太多（`quota_overcount_max_tokens`）。`fault-restart-001` 不再是「MVP 跳过」：进程内驱动（FakeModel + 真实 PG，重启 uvicorn）断言恢复一次并完成、游标衔接、终结事件唯一、授权撤销、日额度精确等于报告的用量；真实服务驱动在有重启控制时同样执行，没有时显式跳过。
- **不在本阶段**：多 worker、租约转移、共享月预算；审计账号对 `usage_daily` 的读取。
