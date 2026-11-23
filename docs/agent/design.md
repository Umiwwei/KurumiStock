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

当前运行时以 [ADR 0024](../adr/0024-agent-runtime-event-log-and-delegation.md) 和[运行指南](runtime-operations.md)为准：持久事件、短期委托、统一任务、独立检索。下面 P1/P1.5 的进程内描述保留为阶段记录，不代表正式服务的当前存储方式。

见 [architecture.md](../architecture.md)，以及 [ADR 0002](../adr/0002-python-agent-service.md)、[ADR 0003](../adr/0003-typed-internal-api-mcp-external-only.md)。要点：

- Python 服务（FastAPI + LangGraph），通过 `/internal/agent/v1/*` 调用 Java；不直接访问业务库。
- 用户身份只来自 Java 签发的短期受限委托，Agent 只验公钥、不持有登录签名密钥，模型不能指定 userId。
- 写工具只在 Java 侧创建待确认记录，本轮正常结束，不使用 LangGraph interrupt。确认与执行由 Java 对外接口完成，前端确认卡片接入尚待完成（见 [P4 计划 D2](p4-write-plan.md)）。
- 模型由命名发布配置决定：`production` 只走 DeepSeek；`candidate-go` 才是 OpenCode Go 主用、DeepSeek 兜底。Key 只放在 Agent 服务的环境变量里（见 [security.md](../security.md#密钥)）。

## 落地路线

| 阶段 | 内容 | 进入下一阶段的条件 | 状态 |
|---|---|---|---|
| P0 底座 | 删前端模型调用；JWT + bcrypt；Spring Boot 4.1；PostgreSQL + Flyway；Mapper 集成测试；Langfuse；评测框架与冷启动用例 | 评测框架在 CI 跑通；认证改造上线 | ✅ 完成（[#5](https://github.com/Umiwwei/KurumiStock/pull/5)） |
| P1 只读 Agent | Python Agent；Java 内部 API（jOOQ + OpenAPI）和 3～5 个只读接口；会话记忆；SSE 对话；配额与降级；替换「小祥」 | 冒烟用例全部通过；CI 门禁生效 | 功能完成（[#13](https://github.com/Umiwwei/KurumiStock/pull/13)、[#15](https://github.com/Umiwwei/KurumiStock/pull/15)、[#21](https://github.com/Umiwwei/KurumiStock/pull/21)、[#22](https://github.com/Umiwwei/KurumiStock/pull/22)、[#23](https://github.com/Umiwwei/KurumiStock/pull/23) 和全站月度预算）。退出条件：冒烟用例里能在只读 Agent 上运行的 12 条（含 7 条红队）在真实服务上全部 3/3 通过，3 条写操作用例到 P4 才能运行；CI 门禁已写进 `ci.yml`，但要等 GitHub Actions 恢复、并配置 Actions secret `DEEPSEEK_API_KEY` 后才真正生效，在此之前按 AGENTS.md 在本地跑 |
| P1.5 长程任务（MVP） | 任务与 HTTP 生命周期解耦、断线重连、取消、任务级限额/预算/续写、长程评测。不落库、不引入 checkpointer、不跨重启恢复；Full 阶段（持久化、恢复、多 worker）另排 | M2 验收：断线 3 秒重连后能收到 snapshot 与后续事件、取消 2 秒内停止发起新调用、跨用户 404、同会话并发被拒绝；M3 验收：MVP 目标全部满足，事件契约有协议测试；Full 待 D4/D5/D6/D9 决策 | M0 代码完成（评测/故障底座；真实服务 e2e 待验证）；D1–D3 已确认（[ADR 0014](../adr/0014-long-horizon-d1-d3-confirmed.md)）；M1-A 限额/预算（#38）、M1-B 纯文本续写（#39）、M1-C 工具结果压缩（#40）已完成，M1 验收通过（真实 Key 长任务用例 1/1，估算约 ¥0.006；续写/预算耗尽仍由 FakeModel 用例覆盖，见[计划](long-horizon-plan.md)）。[计划](long-horizon-plan.md)、[ADR 0013](../adr/0013-long-horizon-mvp-in-process-tasks.md) |
| P2 RAG + 对外 MCP | 先帮助文档、再新闻；混合检索 + 重排序 + 引用；MCP 只读适配器 | 向量模型定型；MCP 越权用例全部通过 | ✅ 完成（A–F 全部验收；退出条件：**向量模型定型 + MCP 越权用例 100%** 已满足）。向量模型已定型（[ADR 0015](../adr/0015-embedding-model-selection.md)：Qwen3-Embedding-0.6B，1024 维，CPU）。A 基础设施 + B 入库与检索 + C 混合检索（#49/#50/#51/#52/#54，2026-11-01）：pgvector 镜像、`rag` schema/迁移、75 块帮助文档入库、真实索引检索，开发集 R@5 97.4% / MRR 0.913 / 拒答拦截 85.7%，拒答阈值 0.535；C 混合检索 BM25 + 加权 RRF（2:1），开发集 R@5 96.5%（−0.9pp）/ MRR 0.906，留出集 R@5 100.0% / MRR 0.940，不劣于纯向量 1 个百分点，默认仍关闭。D 引用（[#56](https://github.com/Umiwwei/KurumiStock/pull/56)）：`done.citations` 可选（`[{id,title,score}]`、第 n 个对应正文 [n]）、越界编号整轮降级、前端来源卡片，RAG_ENABLED 默认关闭。E 新闻（[#57](https://github.com/Umiwwei/KurumiStock/pull/57)）：Java 只读接口 `list_recent_news` + `news_ingest --fixture / --api`，新闻标注集 55 条（dev 41 / holdout 14）/ 24 条 fixture 语料，开发集 R@5 100.0% / MRR 1.000 / 拒答拦截 100%（6/6），`RAG_MIN_SCORE_NEWS=0.5842`（fixture 标定；**现行值已由上线收口重标为 0.5442**，见 [p2-rag-plan.md](p2-rag-plan.md) §13），帮助文档 D8 不变。F MCP（[#58](https://github.com/Umiwwei/KurumiStock/pull/58)）：独立只读进程 `agent/mcp_server/`，只读工具与内部只读接口双向一一对应（MCP 只注册只读工具、不注册写工具；#58 合并时 10 个，P4 加入 `get_open_orders` 后现为 11 个，以 `agent/evals/tools.yaml` 里 `kind: read` 为准），参数统一 `extra="forbid"`、启动拒绝身份字段，HS256 JWT + 服务令牌、越权用例 92 条 100%，OAuth/scope 后置（[ADR 0017](../adr/0017-mcp-readonly-adapter.md)）。详见 [p2-rag-plan.md](p2-rag-plan.md) §10–§12。上线收口（[#62](https://github.com/Umiwwei/KurumiStock/pull/62)–[#64](https://github.com/Umiwwei/KurumiStock/pull/64)，§13）：rag V2 新闻发布时间 + 定时增量入库与过期清理 + 30 天时间窗口；单机部署栈 `deploy/app/`（RAG 打开、数据库账号按 ADR 0016 拆分、MCP 只绑本机）；真实 RSS 快照 66 条重标 `RAG_MIN_SCORE_NEWS=0.5442`（开发集 R@5 99.2% / MRR 0.992 / 简单负例拒答 7/7），RAG 打开的 e2e 冒烟 13/13。 |
| P3 记忆 | 用户画像 + 长期记忆，记忆管理页 | 记忆抽取评测达到基线 | ✅ 完成（T1–T4 已验收，T5 只改文档，按约定不跑 CI；退出条件：**记忆抽取评测达到基线** 已满足）。2026-11-04 在 main 上重跑 `memory_extract@1`：开发集 176 段关键词口径精确率 95.0%、召回率 93.2%（门槛 90% / 80%），业务数据泄漏、注入持久化都是 0；留出集 52 段 96.2% / 96.2%。持久化注入红队用例 4 条每条 3/3。边界见 [ADR 0019](../adr/0019-long-term-memory-storage-and-boundaries.md)，数字见 [p3-progress.md](p3-progress.md)，计划见 [p3-memory-plan.md](p3-memory-plan.md) |
| P4 写操作 | 下单、挂单、撤单、加自选；待确认操作、幂等键、审计日志 | 红队用例 100% 通过才对用户开放 | Java 与 Agent 写工具已实现；前端确认卡片未接入，写开关默认关闭 |

## 长程任务（MVP 历史边界）

以下记录早期 MVP；正式服务已按 ADR 0024 持久化任务与事件，重启后只恢复记录、不恢复执行。

目标是让长任务（多步分析、长报告）不再依赖单个 HTTP 连接：断线后能在进程存活期内重连、能取消，
同时把成本和并发控制在可验证的范围内。**M1-A/B/C 已实现进程内的任务级限额、预算、纯文本续写和工具结果压缩；
M0 的评测与故障底座代码已完成（FakeModel+真实 PG 驱动已跑通，真实服务 e2e 待验证）；M2 起加进程内任务与事件接口。**
范围、阶段和待决策项见[长程任务实现计划](long-horizon-plan.md)，边界决策见
[ADR 0013](../adr/0013-long-horizon-mvp-in-process-tasks.md)。

- **MVP 不落库、不引入 checkpointer、不改表结构**：任务状态在进程内存里；重启后运行中的任务标为
  `interrupted`（明确失败），不自动恢复。（这是 MVP 的边界；Full 阶段 F2 起，带任务授权的后台任务按
  LangGraph checkpoint 跨重启恢复，见 [ADR 0029](../adr/0029-agent-single-instance-recovery.md) 与
  [runtime-operations.md](runtime-operations.md#重启后的任务恢复)。）
- **身份不持久化**：任务期间只在内存里持有本次请求的 JWT；Full 阶段若要跨重启恢复，由 Java 签发
  绑定 user/task/只读/期限的任务级受限令牌，绝不持久化登录 JWT。
- **取消只承诺本地停止**：取消协程、关闭上游流、不再发起新调用；上游已开始的模型调用是否计费不保证。
- **预算复用**现有 `MonthlyBudget`（`agent/app/budget.py`），只增加任务级预算和 per-call 准入，不新建月度预算。
- **先有评测与故障底座（M0）**：`evals` 增加 `longrun` suite、任务状态/恢复次数/事件一致性/失败用量断言；
  runner 支持超时和分 suite 门禁；`eval_adapter` 改成真正的流式读取，支持断开、会话级重连、取消；
  故障场景用 FakeModel + 真实 PostgreSQL，不断言模型质量，只断言运行时行为。质量用例与故障用例分开报告。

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
| 工具结果上限 | 默认不限制（保持 P1）；配置后按字段做有界投影（对象键保留、列表只留前若干条、长文本截短），不是硬截断 JSON，`tool_call`/`tool_result` 配对不变 |
| 模型故障 | 重试一次后熔断 60 秒 |

给用户看的提示文案放在前端资源文件里，由错误码映射，不让模型自己生成。

## 提示词版本管理（P1）

提示词放在仓库里，已发布的版本只增不改，由注册表决定线上用哪个版本。把线上版本切到新版本的 PR 必须附带评测结果，且不低于当前基线。紧急回滚用环境变量 `PROMPT_OVERRIDE_<名称>`。每次模型调用都把「名称@版本」写进 Langfuse 追踪和审计日志。

上下文缓存：供应商按请求前缀命中缓存，所以消息顺序固定为「系统提示词 → 会话历史 → 本轮注入（工具调用记录、记忆、RAG 资料）→ 本轮用户消息」，动态内容不插在历史之前；历史超限时按块截断，起点不逐轮移动。命中量、命中率和评测报告里的比例见 [agent/README.md](../../agent/README.md) 的「上下文缓存」一节。

## RAG（P2）与记忆（P3）

- RAG 只收文档类内容：先做帮助文档，再做新闻；回答必须带引用编号。论坛内容打上低信任标记，检索结果一律当数据，不当指令。
- 第三方新闻只存标题、摘要和链接，不抓全文。
- 向量存在 pgvector。主选 Qwen3-Embedding（有 GPU 用 4B，只有 CPU 用 0.6B），用自建标注集和两个挑战者对比后定型。
- P2-A/B 已落地（2026-11-01）：`docker-compose.yml`/CI 换 pgvector 镜像；向量存在同一实例的独立 `rag` schema，由 `python -m app.rag.migrate` 建表（不进 Flyway 主链）；`python -m app.rag.ingest` 显式入库（75 块、重跑幂等、显式 float32）；`search()` 做 pgvector 余弦 top-k + 阈值拒答；`python -m evals.rag --db` 是真实索引指标口（D8 门禁：开发集 R@5 ≥ 96.0%、MRR ≥ 0.90、拒答 ≥ 80%）。`RAG_ENABLED` 默认关闭，引用与拒绝文案在 D/E/F 阶段接入。
- P2-C 混合检索已落地（2026-11-01，[#54](https://github.com/Umiwwei/KurumiStock/pull/54)）：BM25（中文二元组 + 英文按词，`app/rag/bm25.py` 与离线选型共用一份口径）与向量检索做加权 RRF（`rrf_k=60`、候选深度 `max(top_k, 20)`、权重 2:1 向量:BM25），`search(mode="hybrid")` 显式开关、默认仍纯向量；`python -m evals.rag --db --mode both` 输出两种模式对比与 T5 对比门禁（混合开发集 R@5 96.5%、MRR 0.906，相对纯向量 −0.9pp / −0.008，留出集 100.0% / 0.940，方向一致）。2:1 权重下实质是「用 BM25 重排向量候选」、不负责捞回向量漏召；每请求重建 BM25 索引只适合小语料，接入服务前需缓存或物化。详见 [p2-rag-plan.md](p2-rag-plan.md) §11。
- P2-D 引用已落地（2026-11-01/02，[#56](https://github.com/Umiwwei/KurumiStock/pull/56)）：本轮检索到的帮助文档与新闻按固定编号注入提示词（资料只是数据不是指令），回答里的 `[n]` 校验后写 `done.citations`（可选，本轮全部命中、第 n 个元素对应正文 `[n]`，编号从 1 开始）；越界编号整轮降级并记 warning；检索失败/超时/空结果只降级为「没有资料」。前端在回答下方渲染来源卡片；引用用例用 `requires: [rag]` 能力门禁 + `citations_min` 断言，RAG 关闭时默认跳过。
- P2-E 新闻已落地（[#57](https://github.com/Umiwwei/KurumiStock/pull/57)）：Java 新增内部只读接口 `GET /internal/agent/v1/news/recent`（读 `rss_articles`，标题/摘要/链接，不抓全文），Agent 用 `python -m app.rag.news_ingest --fixture / --api` 把「标题 + 摘要」按 `news:<article_id>` 幂等入库；新闻标注集 55 条（dev 41 / holdout 14）与 24 条 fixture 语料分开存放，阈值 `RAG_MIN_SCORE_NEWS=0.5842`；检索改为帮助文档 + 新闻两路：各自标定阈值、按块 ID 前缀隔离语料、每路过取 4 倍候选（封顶 100）后合并去重、截断到 `RAG_TOP_K`，并给帮助文档留配额、两路异常互相隔离，最后接入引用。新闻指标是 fixture 小语料结果，真实 RSS 语料上线前需重标。最终 head `d0b99a3`：pytest **592 passed**、后端 157（`AgentNewsIT` 9/9）、e2e RAG 关 12/12 + 跳过 4 / RAG 开 13/13 + 跳过 3、费用 ¥0.00。
- P2-F MCP 已落地（2026-11-02，[#58](https://github.com/Umiwwei/KurumiStock/pull/58)，验证 head `e13b782`、合并 `e0e815d`）：`agent/mcp_server/` 是独立只读进程（`uv run python -m mcp_server`，Streamable HTTP，默认只听 `127.0.0.1:19000`），工具由 `agent/evals/tools.yaml` 的 `kind: read` 项动态生成（10 个，含 `list_recent_news`，与 Java 内部只读接口双向一一对应，无写工具）；参数模型统一 `extra="forbid"`、启动拒绝身份/凭据字段；鉴权沿用 HS256 JWT + 服务令牌，OAuth 与 scope 细化后置（[ADR 0017](../adr/0017-mcp-readonly-adapter.md)），非 loopback `KURUMI_API_URL` 强制 https；越权用例 **92 条 100%**（P2 退出条件），pytest **684 passed**，真实 Java `tools/call` 独立进程冒烟通过。详见 [p2-rag-plan.md](p2-rag-plan.md) §12。
- 记忆分三层：会话、用户画像、长期记忆。只存偏好和对话事实，不存业务数据，用户能查看和删除自己的记忆。
- P3 已落地（2026-11-04，#69、#72、#74、#76，文档收尾 #81）：画像和长期记忆存在 Java 侧（V7，三张表），Agent 经两个内部服务接口读写，模型没有写记忆的工具；每轮开始前全量注入（3200 字硬截断），`done` 之后后台抽取，回答先脱敏，保存前按规则过滤指令、敏感信息、业务数据；前端有「助手记忆」页、首次说明和「已记住」提示。`MEMORY_ENABLED` 默认关闭。见 [ADR 0019](../adr/0019-long-term-memory-storage-and-boundaries.md)。

## 评测

六层：工具单元测试、组件评测、端到端评测、安全红队、稳定性（pass^k）、成本与延迟。每个 PR 跑冒烟用例（含全部安全用例），每晚跑全量；安全用例必须 100% 通过。框架和用例格式见 [agent/README.md](../../agent/README.md)。

## 已定事项

2026-10-31 记录。「来源」一列：**维护者确认**是维护者明确回答的；**认可建议**是维护者同意「按建议推进」时一并认可的建议值；**核对**是查证得到的事实。推翻任何一项时改这张表。

| 事项 | 决定 | 来源 |
|---|---|---|
| 模型 ID | `deepseek-flash`（`GET /models` 核对过，另有 `deepseek-v4-pro`）。日常对话、评测里的打分模型和用户模拟器都用 `deepseek-flash`（2026-11-04 改，原来打分用 `deepseek-v4-pro`）。所有调用 DeepSeek 模型的地方主用 OpenCode Go 订阅的 `deepseek-v4.1-flash`（Key 在 `OPENCODE_API_KEY`），DeepSeek 官方的 `deepseek-flash` 作兜底，见 [评测升级计划](eval-env-injection-plan.md) D13，代码在 T0 里实现。线上对话是否也走 Go 还待确认（计划 §8）：确认前部署时 `OPENCODE_API_KEY` 留空，只走 DeepSeek | 核对 + 维护者确认 |
| DeepSeek Key | 由维护者持有。云端放在环境变量 `DEEPSEEK_API_KEY`；本地用 `.env` 注入（根目录 `.gitignore` 已忽略 `.env`），变量名相同，禁止提交进仓库。泄漏时由维护者在 DeepSeek 后台作废并换新 | 维护者确认（已配置）+ 认可建议（本地约定） |
| 月度预算 | 所有用户合计每月 ¥100，按月累计核算。上文的配额是单用户上限，与预算相互独立。P1 实现两道限制：日限额 = 月预算 ÷ 当月天数；月累计到上限后当月停用 AI 助手。到达任一限制时进入单独的「额度用尽」状态（带原因：日限额 / 月上限），只停用 AI 助手，其他功能照常；这个状态下不调用任何收费模型（也不回退到备用模型），和「模型故障」区分开。提示文案按原因区分：日限额是「今日额度已用完，明天恢复」，月上限是「本月额度已用完，下月 1 日恢复」。花费和供应商账单每周核对一次（[ADR 0020](../adr/0020-remove-langfuse-use-opentelemetry.md)，原来是 Langfuse 成本报表），接近上限时先问维护者 | 认可建议；核对来源由维护者改定（2026-11-04） |
| GPU | 没有。向量模型用 Qwen3-Embedding-0.6B（CPU），选型见 [ADR 0015](../adr/0015-embedding-model-selection.md) | 维护者确认 |
| 待确认操作与配额 | 待确认操作的过期时间、价格偏差、配额的数字以上文「写操作的保护」「配额与降级」两节为准 | 认可建议 |
| 审计日志保留期 | 180 天（上文「写操作的保护」里原来写的是建议值，这里定下） | 认可建议 |
| 行情数据 | 按 [ADR 0008](../adr/0008-market-data-replay-and-tick-store.md)：逐笔回放，数据源可替换 | 维护者确认 |
| 新闻 | 只存标题、摘要和链接，不抓全文 | 认可建议 |
| 论坛 | 论坛内容在补上用户协议之前不进 RAG | 认可建议 |
| Metronic | 目标：只模仿布局和视觉风格，不保留它的代码和素材（布局外壳用 Element Plus 重写，图标换成开源图标库，样式自己写，删除演示页和没用到的组件）。现状：工作区已清理完（2026-11-03 前端改版：页面全部用 Element Plus 重写，Metronic 的 Sass、JS 组件、keenicons、演示素材和 Bootstrap 依赖都已删除），只剩 git 历史里的旧版本，授权问题见「待确认事项」 | 维护者确认（做法） |
| 范围 | P1～P4、安全缺口、前端去 Metronic。原课程规划里依赖外部账号的功能（邮箱找回密码、微信小程序、新闻情感分析）不做 | 认可建议 |
| 忘记密码 | 不做邮箱找回，暂不支持自助找回 | 认可建议 |
| 部署 | 先以 docker compose 在本地一键跑起来为准 | 认可建议 |

## 待确认事项

- 论坛用户协议：论坛内容进 RAG 之前必须完成
- 新闻源授权：维护者 2026-11-02 确认沿用现有两个源（BBC Business、Hacker News），只存标题、摘要和链接、不抓全文；接入**新的**新闻源之前仍要先确认
- Metronic 授权：按许可证原文确认源码（含 git 历史）能否留在仓库。如果不能，清理历史需要改写历史，和「不强推」的约定冲突，需要维护者决定
- 管理员重置密码功能是否需要、什么时候做
