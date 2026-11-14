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
Agent 启动时校验版本为 2，先迁移再启动新版本。Java 的 `agent_task_grant`（V15）由 Java 自己的 Flyway 迁移。
任务授权依赖 Java：`/v1/tasks` 创建任务要 Java 在线（不可用时 503 `backend_unavailable`）；撤销失败的授权由每分钟的清扫补撤销，
排障时看日志里的「撤销」「清扫任务授权」警告（只有错误类型，没有令牌）。

`AGENT_DB_URL` 是运行账号，只需 `agent_runtime` 的 USAGE、版本表 SELECT、投影表 DML（含 `grant_id` 列）、事件表
SELECT/INSERT/DELETE，不需要 CREATE 或历史事件 UPDATE。部署 compose 的 `runtime-init` 和 `runtime-grants`
自动执行迁移与授权，均不进入 Java 的迁移链。

独立检索进程需要 `RAG_DB_URL`、`RETRIEVAL_SERVICE_TOKEN`；Agent API 需要 `AGENT_DB_URL`、
`RETRIEVAL_URL`、同一个检索令牌、`KURUMI_API_URL`、`AGENT_SERVICE_TOKEN` 和当前发布配置要求的模型 Key。
远程服务使用 HTTPS；compose 私网显式允许内部 HTTP。检索端口不发布到宿主机或公网。

```bash
uv run --extra rag uvicorn --factory app.retrieval_service:create_app --host 127.0.0.1 --port 8100
env -u JWT_SECRET -u AGENT_DELEGATION_PRIVATE_KEY_BASE64 -u AGENT_DELEGATION_PRIVATE_KEY_FILE -u RAG_DB_URL \
  uv run uvicorn --factory app.main:create_app --port 8000
```

本版本单实例。启动第二个使用同一状态库的 Agent 会失败；重启保留记录，未完成任务转为中断，不自动恢复执行。
`/v1/chat` 也创建任务，断开后任务继续；同会话不能同时经 chat 和 tasks 启动两轮。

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
