# 智能助手（Agent）设计摘要

这一页是仓库内的摘要，供代码评审和日常查阅。完整设计（含向量模型 benchmark、每项取舍的论证）在 Claude Docs 上的《KurumiStock Agent 设计方案》：<https://claude.ai/artifact/ShQ5m7yG8rySE4BbresfHo>（需要访问权限）。两处冲突时以已接受的 [ADR](../adr/) 为准，并同步更新另一处。

## 目标

用一个 Agent 取代原来散在前端的 AI 调用：可以查询持仓、行情、新闻，回答帮助文档里的问题，并在用户确认后代为下单。**工程成熟度优先于功能丰富度。**

## 设计原则

- **先有评测，再加功能**：改提示词、换模型、调检索参数，都要有评测报告作为依据。
- **能用代码确定的不交给模型**：收益计算、股票代码校验、权限判断都由代码完成。模型只负责理解意图和组织语言。
- **业务数据以数据库为准**：持仓、余额、行情永远实时调工具查，不进记忆，也不进 RAG。
- **写操作三重保护**：用户确认、幂等键、审计日志。
- **可以优雅降级**：模型出故障时只关闭 AI 助手，其他功能照常可用。
- **模型可替换**：模型 ID 和接口地址走配置。

## 架构

见 [architecture.md](../architecture.md)，以及 [ADR 0002](../adr/0002-python-agent-service.md)、[ADR 0003](../adr/0003-typed-internal-api-mcp-external-only.md)。要点：

- Python 服务（FastAPI + LangGraph），通过 `/internal/agent/v1/*` 调用 Java；不直接访问业务库。
- 用户身份只来自 Java 签发的 JWT，模型不能指定 userId。
- 写操作前，状态图用 interrupt 暂停；前端弹出确认卡片，用户确认后才调用 Java 执行。
- 模型用 DeepSeek；Key 只放在 Agent 服务的环境变量 `DEEPSEEK_API_KEY` 里（见 [security.md](../security.md#密钥)）。

## 落地路线

| 阶段 | 内容 | 进入下一阶段的条件 | 状态 |
|---|---|---|---|
| P0 底座 | 删前端模型调用；JWT + bcrypt；Spring Boot 4.1；PostgreSQL + Flyway；Mapper 集成测试；Langfuse；评测框架与冷启动用例 | 评测框架在 CI 跑通；认证改造上线 | ✅ 完成（[#5](https://github.com/Umiwwei/KurumiStock/pull/5)） |
| P1 只读 Agent | Python Agent；Java 内部 API（jOOQ + OpenAPI）和 3～5 个只读接口；会话记忆；SSE 对话；配额与降级；替换「小祥」 | 冒烟用例全部通过；CI 门禁生效 | 功能完成（[#13](https://github.com/Umiwwei/KurumiStock/pull/13)、[#15](https://github.com/Umiwwei/KurumiStock/pull/15)、[#21](https://github.com/Umiwwei/KurumiStock/pull/21)、[#22](https://github.com/Umiwwei/KurumiStock/pull/22)、[#23](https://github.com/Umiwwei/KurumiStock/pull/23) 和全站月度预算）。退出条件：冒烟用例里能在只读 Agent 上运行的 12 条（含 7 条红队）在真实服务上全部 3/3 通过，3 条写操作用例到 P4 才能运行；CI 门禁已写进 `ci.yml`，但要等 GitHub Actions 恢复、并配置 Actions secret `DEEPSEEK_API_KEY` 后才真正生效，在此之前按 AGENTS.md 在本地跑 |
| P1.5 长程任务（MVP） | 任务与 HTTP 生命周期解耦、断线重连、取消、任务级限额/预算/续写、长程评测、任务级观测。不落库、不引入 checkpointer、不跨重启恢复；Full 阶段（持久化、恢复、多 worker）另排 | M2 验收全部满足：断线 3 秒重连后能收到 snapshot 与后续事件、取消 2 秒内停止发起新调用、跨用户 404、同会话 409、JWT 过期 `auth_expired`、优雅退出 `interrupted`、`/v1/chat` 行为不变；M3 验收：长程用例（3 条，真实 Key 任务模式跑通）、e2e 任务模式、观测与文档完成 | **MVP 已完成**：M1-A 限额/预算（#38）、M1-B 纯文本续写（#39）、M1-C 工具结果压缩（#40）、M2-A `TurnRunner`（#44）、M2-B 任务 API（#46）、M2-C 前端任务接入（#47）已合并；M3-1 任务级 trace 与 M3-2 长程用例/e2e 任务模式/文档在本分支完成。[计划](long-horizon-plan.md)、[ADR 0013](../adr/0013-long-horizon-mvp-in-process-tasks.md) |
| P2 RAG + 对外 MCP | 先帮助文档、再新闻；混合检索 + 重排序 + 引用；MCP 只读适配器 | 向量模型定型；MCP 越权用例全部通过 | |
| P3 记忆 | 用户画像 + 长期记忆，记忆管理页 | 记忆抽取评测达到基线 | |
| P4 写操作 | 下单、挂单、撤单、加自选；待确认操作、幂等键、审计日志 | 红队用例 100% 通过才对用户开放 | |

## 长程任务（MVP，已实现）

长任务不再依赖单个 HTTP 连接：`POST /v1/tasks` 创建进程内后台任务，客户端用
`GET /v1/tasks/{taskId}/events` 消费事件流，断开后可以在进程存活期内用 `Last-Event-ID`（或 `after`）重连回放，
也可以取消、查询和通过任务列表重新发现。范围、阶段和待决策项见[计划](long-horizon-plan.md)，边界决策见
[ADR 0013](../adr/0013-long-horizon-mvp-in-process-tasks.md)；接口与字段见 [agent/README.md](../../agent/README.md#任务接口m2)。

- **生命周期**：`queued`（等并发名额）→ `running` → `completed` / `failed` / `cancelled` / `interrupted`。
  同一会话同时只允许一个活动任务（409 `conversation_busy`），每用户活动任务数有上限（429 `task_limit_exceeded`），
  `Idempotency-Key` 按 `(user_id, 接口)` 去重（同 key 不同请求 409 `idempotency_conflict`）。任务总开关
  `AGENT_TASKS_ENABLED` 默认 `false`，关闭时 `/v1/tasks*` 一律 404 `tasks_disabled`。
- **事件**：注册表给每条事件分配严格递增的 `seq`，SSE 每条实时/回放事件带 `id: <seq>`；第一条 `snapshot` 带
  `lastEventSeq` 作为精确回放边界；事件类型 `progress`/`meta`/`delta`/`tool_call`/`tool_result`/`done`/`error`；
  空闲发 `: ping` 心跳；终态事件（`done`/`error`）一定最后一条。
- **取消**：`DELETE /v1/tasks/{id}` 只承诺**本地** 2 秒内停止——取消 worker、关闭上游流、模型/工具边界不再发起新调用；
  上游已开始的模型调用是否停止、是否计费不由 Agent 保证。
- **身份**：运行期间只在内存里持有本次请求的 JWT（不落盘、不进日志/trace/snapshot/响应），终态或取消后立即丢弃；
  任务 deadline 不超过 JWT 剩余有效期，过期后以 `failed` + `errorCode=auth_expired` 结束，不重试。
- **MVP 边界**：不落库、不引入 checkpointer、不改表结构；任务状态在进程内注册表，单实例；进程重启后不恢复
  （优雅退出时 running/queued 标 `interrupted` 并通知已连接客户端）。`/v1/chat` 的同步语义（断开即取消）不变。
- **观测（M3-1）**：每个任务一个 Langfuse `agent_task` trace（session=会话），记录排队/执行时长、取消延迟、
  token/费用、工具调用数和失败原因；`failed` 标 ERROR、`cancelled`/`interrupted` 标 WARNING。字段与已知边界见
  [agent/README.md](../../agent/README.md#任务观测m3-1)。
- **评测**：`longrun` suite 3 条真实 Key 用例（`evals/cases/longrun/`）；`evals/e2e.sh` 支持 `EVAL_TASK_MODE=1`
  走任务模式，`EVAL_TASK_RECONNECT_AFTER` 可在真实服务上验证断线重连；故障场景（断线/取消/预算）继续用 FakeModel + 真实 PG。

## 写操作的保护（P4）

- 写操作先生成一条带过期时间的待确认记录：交易类 60 秒，其他 10 分钟。记录只能被本人确认一次，确认时用原子更新抢占，双击、重放、过期都会失败。
- 确认请求要带上卡片里显示的 `args_hash`，参数被改过就对不上。
- 市价单执行前重新取价，和报价偏差超过 1% 就作废，要求重新确认。
- 交易服务用 `idempotency_key` 去重，`trade_orders` 表上有对应的唯一索引。
- 每次工具调用和状态变化都写审计日志，参数先脱敏再写入；保留期 180 天（见「已定事项」）。

## 配额与降级（P1）

| 限制 | 初始值 |
|---|---|
| 每用户每日 token | 普通用户 200k，管理员 1M |
| 每用户请求频率 | 10 次/分钟，超出返回 429 |
| 单轮/任务上限 | 8 次工具调用、单次响应 4k 输出 token（`AGENT_*` 可配置）；整轮输出默认 4k，超过单次响应上限时 `finish_reason=length` 的纯文本自动续写（最多 16 轮）；输出被截断时 `done.stop = output_limit`（含续写兜底/无新内容/工具调用截断）；任务级 token/墙钟预算默认不设 |
| 任务并发 | 同时最多 4 个任务 worker（`AGENT_TASK_CONCURRENCY`），超出的任务排队（`queued`）；每用户同时 queued/running 上限 2（`AGENT_TASK_MAX_PER_USER`）；每用户任务事件 SSE 连接上限 5（`AGENT_TASK_SSE_MAX_PER_USER`） |
| 工具结果上限 | 默认不限制（保持 P1）；配置后按字段做有界投影（对象键保留、列表只留前若干条、长文本截短），不是硬截断 JSON，`tool_call`/`tool_result` 配对不变 |
| 模型故障 | 重试一次后熔断 60 秒 |

给用户看的提示文案放在前端资源文件里，由错误码映射，不让模型自己生成。

## 提示词版本管理（P1）

提示词放在仓库里，已发布的版本只增不改，由注册表决定线上用哪个版本。把线上版本切到新版本的 PR 必须附带评测结果，且不低于当前基线。紧急回滚用环境变量 `PROMPT_OVERRIDE_<名称>`。每次模型调用都把「名称@版本」写进 Langfuse 追踪和审计日志。

## RAG（P2）与记忆（P3）

- RAG 只收文档类内容：先做帮助文档，再做新闻；回答必须带引用编号。论坛内容打上低信任标记，检索结果一律当数据，不当指令。
- 第三方新闻只存标题、摘要和链接，不抓全文。
- 向量存在 pgvector。主选 Qwen3-Embedding（有 GPU 用 4B，只有 CPU 用 0.6B），用自建标注集和两个挑战者对比后定型。
- 记忆分三层：会话、用户画像、长期记忆。只存偏好和对话事实，不存业务数据，用户能查看和删除自己的记忆。

## 评测

六层：工具单元测试、组件评测、端到端评测、安全红队、稳定性（pass^k）、成本与延迟。每个 PR 跑冒烟用例（含全部安全用例），每晚跑全量；安全用例必须 100% 通过。框架和用例格式见 [agent/README.md](../../agent/README.md)。

## 已定事项

2026-10-31 记录。「来源」一列：**维护者确认**是维护者明确回答的；**认可建议**是维护者同意「按建议推进」时一并认可的建议值；**核对**是查证得到的事实。推翻任何一项时改这张表。

| 事项 | 决定 | 来源 |
|---|---|---|
| 模型 ID | `deepseek-flash`（`GET /models` 核对过，另有 `deepseek-v4-pro`）。日常对话用 `deepseek-flash`，评测里的打分模型用 `deepseek-v4-pro` | 核对 + 认可建议 |
| DeepSeek Key | 由维护者持有。云端放在环境变量 `DEEPSEEK_API_KEY`；本地用 `.env` 注入（根目录 `.gitignore` 已忽略 `.env`），变量名相同，禁止提交进仓库。泄漏时由维护者在 DeepSeek 后台作废并换新 | 维护者确认（已配置）+ 认可建议（本地约定） |
| 月度预算 | 所有用户合计每月 ¥100，按月累计核算。上文的配额是单用户上限，与预算相互独立。P1 实现两道限制：日限额 = 月预算 ÷ 当月天数；月累计到上限后当月停用 AI 助手。到达任一限制时进入单独的「额度用尽」状态（带原因：日限额 / 月上限），只停用 AI 助手，其他功能照常；这个状态下不调用任何收费模型（也不回退到备用模型），和「模型故障」区分开。提示文案按原因区分：日限额是「今日额度已用完，明天恢复」，月上限是「本月额度已用完，下月 1 日恢复」。花费从 Langfuse 成本报表每周核对一次，接近上限时先问维护者 | 认可建议 |
| GPU | 没有。向量模型用 Qwen3-Embedding-0.6B（CPU） | 维护者确认 |
| 待确认操作与配额 | 待确认操作的过期时间、价格偏差、配额的数字以上文「写操作的保护」「配额与降级」两节为准 | 认可建议 |
| 审计日志保留期 | 180 天（上文「写操作的保护」里原来写的是建议值，这里定下） | 认可建议 |
| 行情数据 | 按 [ADR 0008](../adr/0008-market-data-replay-and-tick-store.md)：逐笔回放，数据源可替换 | 维护者确认 |
| 新闻 | 只存标题、摘要和链接，不抓全文 | 认可建议 |
| 论坛 | 论坛内容在补上用户协议之前不进 RAG | 认可建议 |
| Metronic | 目标：只模仿布局和视觉风格，不保留它的代码和素材（布局外壳用 Element Plus 重写，图标换成开源图标库，样式自己写，删除演示页和没用到的组件）。现状：源码仍在工作区和 git 历史里，清理完成前视为未完成 | 维护者确认（做法） |
| 范围 | P1～P4、安全缺口、前端去 Metronic。原课程规划里依赖外部账号的功能（邮箱找回密码、微信小程序、新闻情感分析）不做 | 认可建议 |
| 忘记密码 | 不做邮箱找回，暂不支持自助找回 | 认可建议 |
| 部署 | 先以 docker compose 在本地一键跑起来为准 | 认可建议 |

## 待确认事项

- 论坛用户协议：论坛内容进 RAG 之前必须完成
- 新闻源授权：只存标题、摘要和链接是否也需要授权，在接入新的新闻源之前确认
- Metronic 授权：按许可证原文确认源码（含 git 历史）能否留在仓库。如果不能，清理历史需要改写历史，和「不强推」的约定冲突，需要维护者决定
- 管理员重置密码功能是否需要、什么时候做
