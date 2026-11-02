# P2 进度

- 当前阶段：**P2（RAG + 对外 MCP）全部完成并验收**（A 基础设施、B 入库与检索、C 混合检索、D 引用、E 新闻、F MCP），
  **上线收口完成**（#62–#64：新闻发布时间与定时入库、单机部署栈、真实 RSS 语料重标阈值，见下文「上线收口」）；
  下一步：在云服务器上按 `deploy/app/README.md` 部署，然后 P3 记忆 / P4 写操作
- 最近更新：2026-11-02
- 本轮参数：目标阶段 D 引用 / E 新闻 / F MCP（T6–T8）+ T9 收尾；并行度 2（T6 与 T7 写范围不重叠）；
  预算 ¥10 / 8 小时；实际支出：DeepSeek 审阅 4 轮（T6 输入 17,649 / 输出 28,936 token；T7 输入 46,774 /
  输出 38,462 token；T8 输入 59,298 / 输出 110,689 token；T9 输入 29,189 / 输出 84,566 token）；
  e2e 冒烟费用全部 ¥0.00；未超预算

## 已完成

| 任务 | PR | 验证过的 head SHA | 合并提交 | 验证数字 |
|---|---|---|---|---|
| T1 pgvector 基础设施 | #49 | 53b8001 | ad88600 | 镜像固定 `pgvector/pgvector:0.8.7-pg16`；容器实测 `create extension vector` 0.8.7（幂等）、`vector(1024)`+hnsw 可用；后端 `mvnw clean verify` 148 测试 0 失败；前端 build + baseline（135 类型 / 9 lint）；agent 376 passed + `evals check --db`；行情工具 18 tests；e2e 冒烟 12/12（3 条设计跳过）pass^k 100%、P95 3282 ms、费用 0.00 元 |
| T2 rag schema 与迁移入口 | #50 | 78a25c6 | 9c134b6 | 迁移幂等（第二次跳过、`rag.schema_migration` 1 行）；`rag.chunk vector(1024)` + hnsw 余弦索引；pgvector 依赖 + 可选 `rag` extra（默认不装）；20 条 RAG 测试；全量 pytest 395 passed；e2e 冒烟 12/12、P95 4470 ms、费用 0.00 元 |
| T3 入库作业 | #51 | 765ce74 | 58b3377 | 真实模型（Qwen3-Embedding-0.6B，显式 float32，CPU）：首次新增 75、重跑新增 0/更新 75、`--rebuild` 新增 75；库内 `count=75`、7 个 source、`vector_dims=1024`、L2 范数 1.0；全量 pytest 423 passed；e2e 冒烟 12/12、P95 4187 ms、费用 0.00 元 |
| T4 检索接口与指标口 | #52 | d78adb4 | 0691c1b | 真实索引 232 条标注集：**开发集 R@5 97.4% / MRR@10 0.913 / 拒答拦截 85.7%（12/14）**（D8 门禁 ≥96.0%/≥0.90/≥80% 全部通过）；留出集 R@5 98.8% / MRR 0.929（方向一致，拒答仅 3 条作参考）；标定阈值 `RAG_MIN_SCORE_HELP=0.535`；查询侧官方检索指令与 ADR 0015/`compare.py` 逐字节一致；全量 pytest 455 passed；查询 p50/p95 159.3/188.7 ms（低负载一轮） |
| T5 混合检索与重排（C） | #54 | 6b32a89 | 0b70cab | BM25（中文二元组 + 英文按词，`app/rag/bm25.py` 唯一口径，`compare.py` 复用）与向量 RRF 融合（k=60、候选深度 20、**权重 2:1 向量:BM25**，开发集比较 1:1/2:1/3:1 后选定）；`search(mode="hybrid")` 默认仍纯向量、`SearchHit.score` 仍是余弦；真实索引 232 条：纯向量开发集 **97.4% / 0.913 / 85.7% / 阈值 0.535**（与 T4 一致），混合开发集 **R@5 96.5%（−0.9pp）/ MRR 0.906（−0.008，未四舍五入值）/ 拒答 85.7%**，留出集 **R@5 100.0% / MRR 0.940** → **T5 门禁通过**（不劣于纯向量 1 个百分点 + 留出集方向一致）；延迟（含建连，p50/p95，清闲窗口）：纯向量 160.2/190.0 ms、混合 165.7/253.7 ms；全量 pytest **502 passed**；后端 148、前端 baseline 135/9、行情工具 18、e2e 冒烟 12/12（pass^k 100%、红队 7/7、P95 4544 ms、费用 ¥0.00） |
| T6 引用（D） | #56 | 6ab6817 | db9b296 | `done.citations` 可选字段 `[{id,title,score}]`（本轮全部命中、按检索顺序，第 n 个对应正文 `[n]`）；越界编号整轮降级为不带引用并记 warning；解析排除代码块/行内代码/Markdown 链接；`RAG_ENABLED` 默认 false、关闭时与 P1 行为一致；检索超时 20 s 且计入本轮墙钟预算；前端来源卡片；引用一致性测试（`citations_min` + 能力门禁 `requires: [rag]`）；**全量 pytest 533 passed**；后端 148（surefire 14 + failsafe 134）；前端 build + baseline 135/9；行情工具 18；e2e RAG 关 **12/12 + 跳过 4**（RAG 能力 1 + 写工具 3，P95 3644 ms）、RAG 开 **13/13 + 跳过 3**（`help-citations-001` 3/3，P95 4461 ms），费用均 ¥0.00；审阅 **0 阻塞 / 6 建议 / 无安全类**，5 条属实修复、1 条不成立 |
| T7 新闻（E） | #57 | d0b99a3 | b3979bd | Java 内部只读接口 `GET /internal/agent/v1/news/recent?limit=`（读 `rss_articles`，`limit` 默认 20/上限 100，摘要截断 ≤300 字，只返回标题非空；`link` 只放行 http/https）；`app.rag.news_ingest --fixture / --api` 幂等入库（块 ID 与 source 都是 `news:<article_id>`，标题/摘要去 HTML，没有 `--rebuild`、不删帮助文档 75 行）；新闻标注集 55 条（dev 41 / holdout 14）+ 24 条 fixture 语料；真实索引新闻指标：开发集 **R@1 94.3% / R@3 100.0% / R@5 100.0% / MRR@10 1.000 / 拒答拦截 100.0%（6/6）**，留出集 **R@1 94.4% / R@3 100.0% / R@5 100.0% / MRR@10 1.000 / 拒答 2/2**；标定 `RAG_MIN_SCORE_NEWS=0.5842`（fixture 语料，真实 RSS 语料上线前重标）；帮助文档 D8/T5 复核不变（纯向量 97.4% / 0.913 / 85.7%，混合 96.5% / 0.906，T5 门禁通过）；检索接入引用（帮助文档 + 新闻两路、按 id 前缀隔离语料、overfetch + 配额 + 两路异常隔离，各自阈值、按 id 去重、截断到 `RAG_TOP_K`）；**pytest 592 passed**；后端 157（surefire 14 + failsafe 143，`AgentNewsIT` 9/9、`OpenApiSpecIT` 2/2）；前端 baseline 135/9；行情工具 18；e2e RAG 关 **12/12 + 跳过 4**（P95 4094 ms）、RAG 开 **13/13 + 跳过 3**（`help-citations-001` 3/3，P95 4866 ms），费用均 ¥0.00；审阅 **1 阻塞 + 13 建议含 3 条安全类**，维护者拍板安全项全部修，2 条不修、1 条不成立 |
| T8 MCP 只读适配器（F） | #58 | e13b782 | e0e815d | `agent/mcp_server/` 独立进程（`uv run python -m mcp_server`，Streamable HTTP，默认 `127.0.0.1:19000`）；工具从 `agent/evals/tools.yaml` 的 `kind: read` 动态生成（**10 个**，含 T7 新增的 `list_recent_news`），与 Java 内部只读接口**双向**一一对应（任一边多出都启动失败），`kind: write` 一律不注册；参数统一 `extra="forbid"`、启动拒绝参数里的身份/凭据字段；鉴权 HS256 JWT + 服务令牌，OAuth 与 scope 后置（ADR 0017）；`MCP_PUBLIC_URL`/`MCP_ISSUER_URL` 是 OAuth 前公开地址占位，非 loopback `KURUMI_API_URL` 强制 https（本地开发需 `ALLOW_INSECURE_INTERNAL_HTTP=true`）；越权用例 `agent/tests/test_mcp_adapter.py` **92 条 100% 通过**（无/错/过期 token 401、10 工具×4 种伪造身份参数被拒且 Java 0 请求、合法 session+坏凭据 401、跨用户 session 404、Java 4xx/5xx/兜底异常转 `isError` 不泄露、日志无 token），P2 退出条件满足；**pytest 684 passed**、`evals check --db` 31 用例；后端 157（surefire 14 + failsafe 143）BUILD SUCCESS、前端 135/9、行情 18、e2e RAG 关 12/12（跳过 4，P95 4178 ms、¥0.00）；独立进程真实 Java `tools/call` 冒烟（`get_account` / `get_positions` / `get_realtime_quote`）成功；审阅 **1 阻塞 + 6 建议含 4 条安全类**，维护者拍板安全项全部修 |

阶段 A–F 验收数字已写进 [p2-rag-plan.md](p2-rag-plan.md) §10（A/B）、§11（C）与 §12（D/E/F），以及
[design.md](design.md) 的 P2 行。

## 审阅与安全事项（AGENTS.md：每个 PR 只审一轮，修复不再送审）

| PR | DeepSeek 结论 | 安全类意见与维护者决定 | 处置 |
|---|---|---|---|
| #49 T1 | 阻塞 0 / 建议 6 | 镜像 tag 浮动（供应链）→ 维护者定：按建议固定版本 | 4 处固定 `0.8.7-pg16`；其余属实项修复、Testcontainers 项不成立（理由见 PR 评论） |
| #50 T2 | 阻塞 0 / 建议 10 | CLI `--db-url` 密码可能进 shell history/进程列表 → 维护者定：保留参数但明确标注仅本地调试 | 其余属实项修复（含迁移版本记录表、数字排序、异常处理等）；2 条不成立（pgvector 依赖提前加、uv.lock revision） |
| #51 T3 | 1 阻塞 / 建议 14 | 无安全标记 | 阻塞（`--rebuild`+`--source` 清表丢数据）已修；12 条属实项修复；2 条不修（私有 `_redact` 跨模块、CREATEDB skip 说明） |
| #52 T4 | 阻塞 0 / 建议 11 | search() 异常未脱敏（连接串可能进日志）→ 维护者定：按建议修复 SearchError 脱敏 | 1 条安全项修复；其余属实项修复；#9 私有导入不修（同 T3 处理） |
| #54 T5 | 阻塞 0 / 建议 11 / **无安全类** | 无（无需维护者拍板） | 11 条逐条核实全部属实、全部修复（每题一个提交，提交说明注明「（DeepSeek 审阅）」）：返回顺序/score 语义文档、collect top1=max 余弦、并发删除 KeyError、BM25 每请求重建的性能边界文档、候选 SQL 加 id tie-breaker、候选深度注释、对比表文案动态化、「个百分点」措辞、compare.BM25 适配器继承 Retriever、异常约定文档、正式权重补算余弦测试 |
| #56 T6 | 阻塞 0 / 建议 6 / **无安全类** | 无（无需维护者拍板） | 5 条属实、各一个提交修复：检索超时并计入墙钟预算（`RAG_RETRIEVAL_TIMEOUT_S`）、`CitationHit` 协议补 `body`、引用解析排除代码块/行内代码/`[n](url)`、`retrieve` 显式透传 k 与阈值、去掉 `answer_contains ["[1]"]` 断言；1 条不成立：RAG 依赖不是硬依赖（torch/sentence-transformers 构造函数内惰性 import，基础依赖 `uv sync --locked` 下 `base-import-ok`）；联动 2 个提交（上下文措辞涵盖新闻、引用问句显式要求按资料编号给出依据） |
| #57 T7 | **1 阻塞 / 13 建议 / 含 3 条安全类** | 阻塞：help/news 两路检索没有语料隔离（`search(corpus=...)` 只选阈值、不过滤 source，新闻阈值失效、两路重复）→ `6b4a2c7` 服务路径按块 ID 前缀隔离 + 每路 overfetch 4 倍 + 帮助文档配额 + 两路异常隔离；`d0b99a3` 给 `search()` 加 keyword-only `source_prefix`（默认 None），评测 CLI 在 SQL 侧隔离（混合模式的 BM25 IDF 也受另一份语料影响，只在客户端过滤恢复不了 T5 的 0.906）；3 条安全类：`rss_articles.link` scheme 白名单（`2401a51`）、CLI 打印 `KURUMI_API_URL` 脱敏（`4b0f0b6`）、摘要去 HTML（`00a3c24`）——维护者拍板全部修 | 其余属实修：空白标题 trim（`844c6a7`）、`--limit` 仅 `--api` 校验（`bf8316d`）、删死代码 + `Corpus` 类型（`b0f5132`）、报告 JSON `schema_version=2` + `threshold`（`5b69bb6`）、非法 articleId 可读错误（`3db8d8d`）；不修 2 条：`--api` 无分页/游标、新闻块未存发布时间（记遗留）；不成立 1 条：标注集总数 55 = dev 41 + holdout 14（`nq-044` 在 holdout） |
| #58 T8 | **1 阻塞 / 6 建议 / 含 4 条安全类** | 阻塞：工具目录与契约只做单向一致性校验 → `e92e7a0` 补反向差集，tools.yaml↔契约双向漂移都启动失败；4 条安全：参数统一 `extra="forbid"` + 启动拒绝身份/凭据字段（`1f2d8bd`）、tools/call 兜底异常固定错误码且不泄露细节（`210a0c5`）、`MCP_PUBLIC_URL`/`MCP_ISSUER_URL` 公开地址与 URL 校验（`0c0dae4`）、非 loopback 内部接口强制 https + `ALLOW_INSECURE_INTERNAL_HTTP`（`af12a3d`）——维护者拍板全部修 | 其余属实修：SDK 收窄 `mcp>=2.3,<2.4`（`29b65c8`）、补 tools/call 初始化后鉴权用例（`b10cc15`）、ADR 0017 补公开地址/明文传输策略/SDK 版本/身份边界（`e13b782`）；无「不成立的安全项」，无安全遗留 |

每次安全类意见都按停止条件先停下报告、由维护者拍板后才继续；没有跳过维护者自行放行的安全项。

## 环境与前置事实（本轮实测）

- 本机 5432 是 Homebrew PostgreSQL 17（无 pgvector，且沙箱不允许写系统目录），本地 RAG/评测库统一用
  docker `pgvector/pgvector:0.8.7-pg16` 起在 `127.0.0.1:5433`（容器 `p2-pgvector`，kurumi/kurumi）；CI 与
  `docker compose` 走 5432。
- 沙箱不允许写 `~/.m2`、`~/.npm`、`~/.cache/uv`：Maven 本地库 `/tmp/p2-m2`、npm 缓存 `/tmp/p2-npm-cache`、
  uv 缓存 `/tmp/p2-uv-cache`；agent 的 rag extra venv 复用 `/tmp/p2-rag-venv`
  （torch 2.15.0 / sentence-transformers 6.2.0 / transformers 5.22.1）。
- Qwen3-Embedding-0.6B 缓存在 `/tmp/p2-hf-cache/Qwen3-Embedding-0.6B`（真实模型验证用，不入库）。
- `sentence-transformers` 默认按模型 config 加载 bfloat16（CPU 上慢 3–4 倍），T3 encoder 已强制 float32 并断言。
- 已知环境 flake：`agent/tests/test_faults.py::test_live_agent_abort_interrupts_running_conversation`
  在高负载（load average 20+）下偶发失败，main 基线同样复现；负载回落后通过，CI 记录如实写明。
- 这台机器同时有其它项目负载（load 一度 50–200），高负载下 docker 5433 的端口转发会偶发
  `connection timeout expired`（本地评测失败均为环境问题，重试即恢复；数据未受影响、库里帮助文档仍是 75 块）。
  延迟数字对负载敏感：T5 最终延迟取自测量窗口 1（开跑 load 6.15、结束 16.9）；测量窗口 2（CI 轮，与后端/前端构建并发，load 12–50）只用于门禁确认。
- D/E/F 轮次新增：T6 的 RAG 冒烟在隔离端口（18181/18101）跑，避免与残留进程冲突；T7 新闻入库后库内是
  75 条帮助文档 + 24 条新闻 fixture（共 99 行，`source like 'news:%'` 用于新闻评测）；T8 的 MCP 适配器是独立进程，
  用真实 Java 后端做 `tools/call` 冒烟（`get_account` / `get_positions` / `get_realtime_quote`），不接入对话 e2e。
- 本轮所有写操作都在独立 worktree（/tmp/p2-t6、/tmp/p2-t7、/tmp/p2-t8、/tmp/p2-docs-t9）完成，主工作区只 fetch；
  合并均为带 expected head 的 merge commit，无 force push、无历史改写。

## 上线收口（2026-11-02）

验收后复查发现：RAG 与 MCP 只在本地评测里跑过（没有部署配置、新闻阈值来自 fixture、新闻没存发布时间、
不清理过期文章）。收口分三个 PR，都走完 AGENTS.md 流程（DeepSeek 审阅一轮 + 本地全量 CI + 带 head SHA 的 merge commit）：

| PR | 内容 | 验证过的 head | 合并提交 | 验证数字 |
|---|---|---|---|---|
| [#62](https://github.com/Umiwwei/KurumiStock/pull/62) | rag 迁移 V2 `rag.chunk.published_at`（维护者同意改表）；新闻入库写发布时间（无时区按北京时间）、`--only-changed`、`--prune-older-than-days`、漏取告警、`KURUMI_INGEST_EMAIL/PASSWORD` 登录换 JWT、非本机 `KURUMI_API_URL` 强制 https；Agent 侧 `RAG_NEWS_MAX_AGE_DAYS`（默认 30，`app/rag_retrieval.py` 在检索结果上过滤）新闻时间窗口，资料上下文标发布时间 | `e121804` | `2cdeac7` | pytest **710 passed**；后端 157；前端 135/9；行情 18；e2e RAG 关 12/12（跳过 4）¥0.00 |
| [#63](https://github.com/Umiwwei/KurumiStock/pull/63) | `deploy/app/` 单机 compose 栈（pgvector、后端 prod、rss-seed、rag-init、rag-grants、Agent RAG 开、news-ingest 定时入库、web nginx 同源反代、MCP 可选）+ 部署手册；数据库账号按 ADR 0016 拆分（postgres / kurumi / kurumi_rag）；前端去掉 31 处写死的 `localhost:8080`；无变化时定时入库不加载模型 | `c7a5c41` | `929e964` | 本地 docker 全栈冒烟（详见 PR）；pytest **711 passed**；后端 157；前端 135/9；行情 18；e2e RAG 关 12/12 ¥0.00 |
| [#64](https://github.com/Umiwwei/KurumiStock/pull/64) | 真实 RSS 快照 66 条（BBC Business + Hacker News）+ 93 条标注（含 8 条近似负例 `hard_negative`）；`evals.rag --news-set real`；`RAG_MIN_SCORE_NEWS` 0.5842 → **0.5442** | `b4c2e62` | `b4fd280` | 真实模型纯向量：开发集 **R@1 95.2% / R@5 99.2% / MRR 0.992 / 简单负例 7/7**，留出集 R@5 100% / MRR 0.952 / 1/1；近似负例 3/6、1/2（参考）；误拒 4/63、2/14（旧阈值 11/77）；帮助文档 D8 不变；pytest **716 passed**；后端 159；e2e RAG 关 12/12、**RAG 开 13/13**（`help-citations-001` 3/3），¥0.00 |

审阅与维护者决定：

| PR | DeepSeek 结论（token 输入/输出） | 安全类与维护者决定 | 不成立 |
|---|---|---|---|
| #62 | 阻塞 0 / 建议 13（18,832 / 70,461） | 定时任务高频发送登录密码 → 非本机 http 一律拒绝、私有网络显式 `ALLOW_INSECURE_INTERNAL_HTTP=true`：**维护者接受** | #10 基本不成立（Java 抓取时用抓取时间兜底 publish_date，文档补后端时区要求） |
| #63 | 阻塞 4 / 建议 6（14,381 / 108,787） | 环境变量最小权限、数据库账号拆分、nginx 挡 `/backend/internal` 全前缀：**维护者接受** | 阻塞 3（清理在 `main` 里执行，补回归用例证明） |
| #64 | 阻塞 0 / 建议 9（21,842 / 53,170），无安全类 | 近似负例单列、不进 D8 拒答门禁：**维护者定口径** | #9（加载函数本来就接受路径参数） |

## 阻塞 / 待维护者

- 无。观察项：PR #48（M3）、#45（历史待办）与本阶段无关，未动。
- 遗留（不阻塞 P2 验收，进后续）：
  - **还没真正上云**：部署栈只在本沙箱用 docker 验证过（沙箱容器不能出网：模型离线加载、RSS 写库模拟、
    没测容器内 DeepSeek 对话与 Java 抓 RSS）；`TORCH_VARIANT=cpu`（默认）因连不上 download.pytorch.org 没实际构建过，
    本地用 `locked` 构建（镜像 9.8 GB）。首次在服务器部署时按 `deploy/app/README.md` 验证一遍。
  - 近似负例（语料里有相关报道、问到摘要没写的细节）检索层只拦住 4/8（#64），其余 4 条要靠模型回答时说明
    「资料里没有」。模型这一步已由帮助文档上的 e2e 用例 `help-no-info-001` 覆盖（见下方「遗留项清理」）；
    新闻上没有对应的 e2e 用例：e2e 的新闻语料随环境变化，又受 30 天窗口过滤，用例不稳定。
  - 新闻阈值在留出集误拒 2/14（开发集 4/63），样本少，换源或语料规模明显变化时按 `--news-set real` 重标；
    快照会过时，定期刷新快照与标注。
  - `--api` 仍没有游标：靠每 10 分钟 `--limit 100` + 漏取告警兜底，真要补齐要扩展接口（改契约，另立项）。
  - 新闻查询仍沿用帮助文档场景的 Qwen3 检索指令（`app/rag/search.py` 的 `QUERY_INSTRUCTION`）；新闻专用指令另立项评估。
  - 新闻检索使每轮多一次检索（帮助/新闻两路各编码一次查询、各开一次连接）；混合检索「每请求全量扫描 + 重建
    BM25」的成本在语料变大前要评估（服务默认纯向量）。
  - MCP 没有 OAuth/scope、只映射宿主机 127.0.0.1；对外暴露要加 TLS 反代与访问控制，升级 `mcp` SDK 后重跑越权用例。
  - 2:1 权重下混合模式实质是「用 BM25 重排向量候选」，不负责捞回向量漏召；真实新闻上混合也不如纯向量（MRR 0.966 vs 0.992）。
  - 检索延迟对机器负载敏感，部署后在目标机复测：低负载下纯向量单路检索 p50/p95 约 190/220 ms（#64 新闻评测，
    含建连）；服务每轮是帮助 + 新闻两路，耗时约翻倍；T5 时高负载曾到秒级。
  - 内存：Agent 第一次检索时加载模型并常驻一份（约 2.5 GB）；定时入库只在有新闻变化的轮次临时再加载一份（约 2.5 GB，
    跑完退出释放）。8 GB 起步是估算（两份模型峰值 + PostgreSQL、后端 JVM、nginx），没在目标机实测。

遗留项清理（上线收口，#62–#64）：
- 已解决：新闻阈值来自 fixture（→ 真实快照重标 0.5442）；新闻没存发布时间（→ rag V2 `published_at` + 时间窗口）。
- 已解决：缺一条带引用的「资料里没有」e2e 用例（→ `agent/evals/cases/rag/citations.yaml` 的 `help-no-info-001`，
  冒烟、`requires: [rag]`）。问「限价单最多能同时挂多少张」：检索 top-5 全是交易章节（余弦 0.68–0.73，过阈值 0.535），
  帮助文档没写挂单上限；断言回答说明资料没写、不出现「没有上限」「最多 N 张」类编造（新的正则断言 `answer_matches` / `answer_not_matches`）、
  `citations_min: 1`。真实服务 RAG 开冒烟 3/3。默认冒烟（RAG 关）会跳过它，改 RAG 提示词/模型/阈值/检索与引用逻辑时
  按 `agent/README.md` 手动跑 RAG 开冒烟。
- 已缓解（靠部署的定时命令，`deploy/app/docker-compose.yml` 的 `news-ingest` 每 10 分钟跑一次
  `python -m app.rag.news_ingest --api --limit 100 --only-changed --prune-older-than-days 30`）：过时文章不清理
  （→ `--prune-older-than-days`，不在部署栈里跑的话要自己配这条命令）；`--api` 漏取（→ 高频 `--limit 100` + 漏取告警，
  仍没有游标，见上面遗留项）。

`agent/app/rag/__init__.py` 模块说明缺 `news.py` / `news_ingest.py` 一项已由
[#60](https://github.com/Umiwwei/KurumiStock/pull/60) 补上，移出遗留列表（模块说明现已覆盖 `migrate.py`、`encoder.py`、
`ingest.py`、`search.py`、`bm25.py` / `hybrid.py`、`news.py`、`news_ingest.py` 全部子模块）；同一 PR 还修了验收复查发现的两处引用问题：

1. 写入会话历史前去掉本轮引用编号：多轮对话不再串号；「降级轮次」（回答里出现超出本轮检索结果的编号、
   `done` 不带 citations 的那一轮）里的越界编号也一并去掉；
2. 大于 `MAX_TOP_K`（检索条数上限常量，100，见 `agent/app/config.py`）的数字（如 `[2026]`）不再被当成引用编号，
   不再触发整轮降级。

实现见 `agent/app/citations.py` 的 `parse_citations` / `strip_citations`。

ADR 0016（rag schema 与 Agent 访问边界）已由 T9 补写；ADR 0017（MCP 只读适配器）已随 T8（#58）合入 main；
两项均已「已接受」，不在本收尾 PR 的遗留项里。

## 下一步

- 部署：在云服务器上按 [deploy/app/README.md](../../deploy/app/README.md) 起整套服务（TLS 反代、注册入库账号、设管理员），
  复测检索延迟与真实 RSS 抓取。
- P3 记忆：用户画像 + 长期记忆，记忆管理页；记忆抽取评测达到基线后进入。
- P4 写操作：下单、挂单、撤单、加自选；待确认操作、幂等键、审计日志；红队用例 100% 通过才对用户开放。
