# Agent 运行时部署与验收

实现边界见 [ADR 0024](../adr/0024-agent-runtime-event-log-and-delegation.md)。

## 身份与启动

浏览器的登录 JWT 只发给 Java。调用 `POST /api/v1/agent/delegations` 得到 `{token, expiresAt}`，
再用此 token 调 Agent。MCP 客户端用 `?purpose=mcp` 换取只读委托。令牌最多 10 分钟，不落文件、日志或事件。
同一用户每分钟最多换取 30 次委托，超过返回 429；浏览器复用尚未过期的内存凭据。
Java 的公开验签地址是 `/.well-known/agent-jwks.json`。HS256 登录密钥、RSA 私钥均不得传给 Agent/MCP。

Java 的 dev/test/eval 配置可以生成进程内临时 RSA 密钥；prod 必须配置
`AGENT_DELEGATION_PRIVATE_KEY_BASE64`（PKCS#8 DER 的 Base64），或 `AGENT_DELEGATION_PRIVATE_KEY_FILE`，二选一。
在 `agent/` 下生成部署密钥，直接写入被忽略的本地 `.env`，不回显：

```bash
uv run python -m app.delegation_keys ../deploy/app/.env
```

部署栈用环境变量传递数据库连接串和服务密钥，Docker/宿主机管理员可通过容器环境读取；
这是当前单机部署的权限边界，必须限制 Docker 与宿主机管理权限。迁移凭据只进入短时初始化任务，
不进入 API/检索运行容器；关闭审计密码会同时清除旧密码并禁止审计角色登录。

状态迁移与运行使用不同身份：

```bash
AGENT_MIGRATION_DB_URL=... uv run python -m app.journal_migrate
```

迁移 V2 给 `task_projection` 增加 `grant_id`、`grant_not_after`（任务级授权的引用，[ADR 0029](../adr/0029-agent-single-instance-recovery.md)）；
V3 增加恢复协议的任务行字段和唯一约束（`epoch`、`recover_count`、`cancel_requested`、`deadline_at`、`fingerprint` 等，见
[database.md](../database.md)），并且**在迁移账号下、自动提交连接上**调用锁定版本的 LangGraph saver 的 `setup()`
创建 checkpoint 表（含 `CREATE INDEX CONCURRENTLY`，所以不进任何事务脚本）。
V4 新增 `usage_daily`（用户日额度，见下文「用户日额度」）。
Agent 启动时校验状态库版本为 4、saver 表的迁移版本与锁定的 `langgraph-checkpoint-postgres` 一致，先迁移再启动新版本；
运行账号没有建表权限，启动不会自己建表或升级。升级 `langgraph` / `langgraph-checkpoint(-postgres)` 任何一个，都要同步
`agent/app/checkpointing.py` 的 `PINNED_VERSIONS` 和 `pyproject.toml`，先重跑 `tests/test_app_recovery.py`；
checkpoint 不兼容时，让存量任务按 `interrupted` 结束，不要放宽反序列化允许列表。
Java 的 `agent_task_grant`（V15）由 Java 自己的 Flyway 迁移。
任务授权依赖 Java：`/v1/tasks` 创建任务要 Java 在线（不可用时 503 `backend_unavailable`）；撤销失败的授权由每分钟的清扫补撤销，
排障时看日志里的「撤销」「清扫任务授权」警告（只有错误类型，没有令牌）。

`AGENT_DB_URL` 是运行账号，只需 `agent_runtime` 的 USAGE、两张版本表 SELECT、投影表 DML（含新增列）、事件表
SELECT/INSERT/DELETE、checkpoint 三张表（`checkpoints`、`checkpoint_blobs`、`checkpoint_writes`）DML、`usage_daily` DML，
不需要 CREATE 或历史事件 UPDATE（`turn.completed` 的覆盖用先删后插）。部署 compose 的 `runtime-init` 和 `runtime-grants`
自动执行迁移与授权，均不进入 Java 的迁移链；已有部署升级时重跑 `runtime-init`、`runtime-grants`（授权脚本幂等）。
审计账号不授权 checkpoint 表和 `usage_daily`。

独立检索进程需要 `RAG_DB_URL`、`RETRIEVAL_SERVICE_TOKEN`；Agent API 需要 `AGENT_DB_URL`、
`RETRIEVAL_URL`、同一个检索令牌、`KURUMI_API_URL`、`AGENT_SERVICE_TOKEN` 和当前发布配置要求的模型 Key。
远程服务使用 HTTPS；compose 私网显式允许内部 HTTP。检索端口不发布到宿主机或公网。

```bash
uv run --extra rag uvicorn --factory app.retrieval_service:create_app --host 127.0.0.1 --port 8100
env -u JWT_SECRET -u AGENT_DELEGATION_PRIVATE_KEY_BASE64 -u AGENT_DELEGATION_PRIVATE_KEY_FILE -u RAG_DB_URL \
  uv run uvicorn --factory app.main:create_app --port 8000
```

本版本单实例。启动第二个使用同一状态库的 Agent 会失败。`/v1/chat` 也创建任务，断开后任务继续；
同会话不能同时经 chat 和 tasks 启动两轮。

## 重启后的任务恢复

ADR 0029 F2。`AGENT_RECOVERY_ENABLED=true`（默认）且配置了 `AGENT_DB_URL` 时，`/v1/tasks` 创建的带任务授权的任务会在每个
LangGraph 步骤后写 checkpoint，并追加 `checkpoint_committed` 事件。进程重启（崩溃、发布、优雅停机都一样）后，新实例取得租约，
把所有未终态任务的 `epoch` +1，然后逐个判定：

1. **短路**：已有 `final` 事件的任务，只补写终态并撤销授权，不续签、不查 checkpoint、不调模型。
2. 其余按顺序检查，**全部满足才恢复**，否则按下表结束：

| 条件不满足 | 结果 | 说明 |
|---|---|---|
| 取消请求（含停机期间收到的） | `cancelled` | 取消标志持久化 |
| 超过 `deadline_at`，或任务已超过 1 天 | `interrupted(deadline_passed)` / `interrupted(expired)` | |
| 没有任务授权（`/v1/chat` 的任务）、或关闭了恢复 | `interrupted(no_grant)` / `interrupted(recovery_disabled)` | 重启后没有可用身份 |
| 授权 `not_after` 已过，或续签返回 401 | `failed(auth_expired)` | 不重试；Java 5xx/超时按退避重试最多 5 分钟，仍失败 `interrupted(auth_unavailable)` |
| 模型与提示词指纹不一致 | `interrupted(version_mismatch)` | 不接着旧状态跑新提示词 |
| 已自动恢复 2 次 | `interrupted(recover_limit)` | 防崩溃循环 |
| 有写工具请求没有结果，或写工具请求出现在所选 checkpoint 之后 | `interrupted(write_in_doubt)` | 永远不重放写调用（后一种情况从那个 checkpoint 恢复会把写工具再执行一遍） |
| 没有一个被引用的 checkpoint 能读出来（含允许列表之外的类型） | `interrupted(checkpoint_unusable)` | |
| 日额度或全站月预算用尽 | `interrupted(quota_exhausted)` | |

   没有任何 checkpoint 但原始输入完整的（例如刚创建就崩溃），从头开始，用新的 attempt。

恢复成功会写 `task_recovered` 事件，任务 `recover_count` +1，并向订阅者发 `recovered` 和 `answer_reset`（见 [agent/README.md](../../agent/README.md)）；
客户端按原来的事件游标（`Last-Event-ID`）重连即可继续收到事件，`taskId` 不变。

- **优雅停机不再把任务写成 `interrupted`**：能恢复的任务在停机时只停止 worker，状态留在 `running`、授权不撤销，下次启动恢复；
  不能恢复的任务（无授权）仍和以前一样标 `interrupted`。所以发布期间同一个任务最多被「自动恢复」2 次，超过要用户重新提问。
- **恢复从被 `checkpoint_committed` 引用的 checkpoint 精确加载**，不读 thread 的 latest；写了 checkpoint 没写引用的（窗口 7）会被忽略，
  退回上一个被引用的。图已经跑完、只差终态事件的 checkpoint 不从那里恢复（窗口 9）：退回上一个还有后续节点的，重新生成最终回答。
- **业务、行情、长期记忆类工具结果恢复后不复用**，换成「结果已过期」占位，系统消息要求模型对依赖这些数据的结论重新调用工具；
  恢复后允许再调与原上限等量的工具，总 token 预算不放宽。
- **未结算的模型调用**（`attempt_open` 没有 close）：用量未知，按当时预留的上限计入月预算（启动时对所有未终态任务统一结算，
  不管任务最后能不能恢复）、日额度（取得租约时统一把库里未结算的预留按上限转成用量，见下文）和恢复后的任务用量，宁可多记。这笔预留计入总 token 预算和计费，但**不占任务输出预算**（否则默认配置下单次响应上限等于任务输出上限，
  恢复后任务马上没有输出额度）。`AGENT_TASK_MAX_TOKENS` 设得很小时，这笔预留可能让恢复后的任务立刻 `task_budget_exhausted`。
- **月预算对账**：模型调用的用量在 `attempt_close` 落库之后才记月预算，已记账的 attempt id 随 `budget.json` 保存；启动时把
  `budget.json` 的 `saved_at`（再往前 2 分钟）之后落库、文件里还没有的 attempt 补记。
- **清理**：终态同一事务删 thread；未终态超过 1 天的、任务行已不存在的孤儿 thread、被删除会话下的 thread，由每分钟的清理任务和删除接口删。
- 排障：事件表里 `kind in ('checkpoint_committed','attempt_open','attempt_close','task_recovered','final')` 是恢复判定的全部依据；
  Java 的访问日志里 `X-Agent-Attempt` 头能和 `attempt_open` 对上。用户日额度在 `usage_daily`，重启不清零。

## 用户日额度

ADR 0029 F3。每用户每日 token（输入 + 输出）额度（普通 200k、管理员 1M，`AGENT_DAILY_TOKENS_USER` / `AGENT_DAILY_TOKENS_ADMIN`，
按北京时间自然日）持久化在 `agent_runtime.usage_daily`（表结构见 [database.md](../database.md#agent-的用户日额度agent_runtimeusage_dailyv4)），重启后不清零。

- **准入**：`POST /v1/chat`、`POST /v1/tasks` 读 `已结算 + 已预留`，达到额度返回 429 `daily_quota_exceeded`；恢复时同样检查（`interrupted(quota_exhausted)`）。
- **每次模型调用前预留、调用后结算**：预留单次响应上限（`min(AGENT_MODEL_MAX_TOKENS, 任务输出预算余量, 总 token 预算余量)`），额度已经没有余量时这次调用不发出，
  任务（或 chat 这一轮）以 `daily_quota_exceeded` 结束，已产生的回答保留在事件里。**行为变化**：以前一轮开始时有余量就能跑完整轮，现在额度在轮中用完会在下一次模型调用前停下。
- **结算口径**：成功的调用按实际用量；失败的调用（模型报错、超时）没有用量，按 0 结算、释放预留；被取消的调用（用户取消、客户端断开、停机）有没有计费未知，按预留上限计入（宁可多记）。
  以前被取消的调用不计入。
- **崩溃与重启**：进程死在调用中间留下的预留，由新实例取得租约后统一按上限转成用量。恢复任务里这笔未结算 attempt 只记月预算和任务预算，**不再**记日额度（避免双倍）。
  预留和结算是各自独立的事务，不和 `attempt_open` / `attempt_close` 事件同一事务；任何崩溃窗口只会让日额度偏多（预留当用量），不会偏少，且最多多一个预留量。
- **没有持久化的**：频率限制（每用户 10 次/分钟）和熔断（60 秒）仍在进程内存，窗口只有几十秒，重启归零可以接受；全站月预算仍是 `AGENT_STATE_DIR/budget.json`（单实例文件，启动时按 attempt 对账）。
- 排障：`select * from agent_runtime.usage_daily where user_id = :id order by day desc`；`reserved_tokens` 长时间不为 0 说明有调用在进行或结算失败（日志里「日额度结算失败」），重启后会转成用量。

## 长程 e2e 门禁（含运行中重启）

真实模型的长程用例走 `/v1/tasks`，其中 `longrun/portfolio-review-restart-001` 在任务做到第一个工具结果后对 Agent 进程组发 `SIGKILL` 再拉起，
客户端按事件游标重连。命令、预计费用、报告怎么读见 [development.md](../development.md#长程-e2e-门禁含运行中重启)；
断言的是恢复语义（恰好恢复一次、事件序号严格递增且终结事件唯一、日额度不漏记不重复计），质量断言（数字、工具调用）和故障断言在同一条用例里分开列出。
运行在 `fault-restart-001`（`python -m evals.faults`，进程内驱动在 `tests/test_faults.py`）里另有授权撤销、游标衔接的专项断言。

## 发布配置与基线

| 配置 | 对话模型 | RAG / 记忆 | 用途 |
|---|---|---|---|
| `production` | DeepSeek `deepseek-flash` | 开 / 开 | 当前部署与发布验收，只要求 DeepSeek Key |
| `candidate-go` | Go `deepseek-v4.1-flash`，DeepSeek 兜底 | 开 / 开 | 候选验收，两个 Key 均必填，尚不能凭当前配置的结果宣称通过 |
| `smoke` | 记录本次实际配置的供应商 | 关 / 关 | 核心冒烟，不代表发布通过 |

两种发布配置都关闭写工具；前端确认卡片尚未接入。RAG/记忆可以用原有开关紧急关闭，
但这是降级状态，报告指纹会变化，不能沿用正常基线或通过发布能力门禁。

```bash
# 和 compose 默认相同的模型、RAG 和记忆；另要求 memory 套件全部通过
EVAL_DB_URL=... bash evals/release.sh production --out /tmp/production.json
# 候选模型及其兜底模型需要各自验证
EVAL_DB_URL=... bash evals/release.sh candidate-go --out /tmp/candidate.json
# 对应配置的基线；配置不同会在调用模型之前拒绝比较
EVAL_DB_URL=... bash evals/release.sh production --baseline /tmp/production.json --out /tmp/new.json
```

端到端脚本为状态、RAG 创建独立临时库，退出后清理，不使用部署状态库。打开 RAG 时会安装 rag extra，
迁移并入库帮助文档，再启动独立检索服务。核心 CI 仍可运行 `evals/e2e.sh --smoke`，报告标记为 `smoke`。
专项写工具或记忆试验使用 `AGENT_RELEASE_PROFILE=development` 加原有开关，不能与发布基线比较。
报告记录提示词版本及摘要、配置指纹、代码提交、实际供应商与切换情况；换模型、功能或调用上限需对应基线。

## 保留、删除与评测导出

原始业务/行情工具返回快照保留 1 天。用户原文、工具调用意图与完整参数（包括下单数量、价格、挂单 ID）、
回答、事件投递记录与投影保留 14 天，供用户回放和审计。这些参数属于敏感对话数据，并非一天后删除的返回快照；
导出草稿默认也可能包含它们，必须人工脱敏。任何调用参数、原始工具结果都不作为后续轮次的工具消息重新注入。
每条事件都有来源和过期时间，
过期后不读取，后台每分钟物理清理。删除会话会先停止活动任务，再删除该用户的会话记录；不会删除其他人的数据。
业务、行情、长期记忆和外部资料派生的回答也不进入下一轮模型上下文，只保留省略标记和工具名/成功状态。
业务与记忆需要每轮重新查询；用户原文与安全帮助资料的回答可以保留。
Java 的交易执行审计仍保留 180 天，按原有独立策略处理。

评测草稿只给具有只读数据库权限的维护者导出；需要补齐脱敏、fixture 和人工断言，不能直接当作现成用例：

```bash
AGENT_AUDIT_DB_URL=... uv run python -m evals export --user-id 123 --task-id <32位任务ID> --out /tmp/case-draft.json
```

输出文件权限为 0600，不覆盖已有文件，且不能写进仓库。默认不导出原始工具结果；确需查看时增加
`--include-tool-results`，同样按私有审计材料处理。不要把草稿贴进 PR、issue 或提交到仓库。

## 已有部署升级

先备份数据库，在 `deploy/app/.env` 补齐 `AGENT_DB_PASSWORD`、`AGENT_MIGRATION_DB_PASSWORD`、
`RETRIEVAL_SERVICE_TOKEN` 和 Java 的委托私钥；数据库密码使用十六进制，服务令牌至少 32 字节。
已有数据卷不会重跑 initdb，更新 postgres 容器环境后显式运行：

```bash
docker compose up -d postgres
docker compose exec postgres sh /docker-entrypoint-initdb.d/20-agent-roles.sh
docker compose up -d --build
```

不要删除已有数据库卷。检查 `runtime-init`、`runtime-grants` 成功退出，retrieval、backend、agent 健康，
再验证登录、委托换取、对话、断线后查询任务和删除会话。正式切换前按本页发布命令验证同一配置。
