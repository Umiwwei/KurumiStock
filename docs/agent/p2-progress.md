# P2 进度

- 当前阶段：**P2（RAG + 对外 MCP）全部完成并验收**（A 基础设施、B 入库与检索、C 混合检索、D 引用、E 新闻、F MCP）；
  下一步 P3 记忆 / P4 写操作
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

## 阻塞 / 待维护者

- 无。观察项：PR #48（M3）、#45（历史待办）与本阶段无关，未动。
- 遗留（不阻塞 P2 验收，进后续）：
  - 新闻阈值 `RAG_MIN_SCORE_NEWS=0.5842` 来自 24 条 fixture 小语料：真实 RSS 新闻语料上线前要按
    `agent/evals/rag/news/queries.yaml` 的口径重新标定（语料条数变化时也要重标）；fixture 上的新闻指标偏乐观，
    不能直接当线上 SLA。
  - 新闻检索使每轮多一次检索（帮助/新闻两路各编码一次查询、各开一次连接）；接入更大语料或打开 RAG 前，
    评估混合检索「每请求全量扫描 + 重建 BM25」的成本（`app/rag/search.py` 与 `hybrid.py` 已标注）。
  - 真实 RSS 新闻行只按 id 幂等 upsert、不删除过时文章：长期运行需要单独的过期清理策略。
  - `--api` 只取最近 N 条新闻，两次运行之间新增超过 N 条会漏；上线前需要 `beforeId`/`since` 游标或定时任务（T7 PR 已注明）。
  - 新闻块只存标题 + 摘要、没存发布时间：按时间过滤的查询需要给 `rag.chunk` 加列并定义检索时间语义，后续评估。
  - 新闻查询仍沿用帮助文档场景的 Qwen3 检索指令（`app/rag/search.py` 的 `QUERY_INSTRUCTION`）；真实新闻语料上线后评估新闻专用指令（会改检索行为，单独立项）。
  - MCP 没有 OAuth/scope、默认只听本机；对外暴露要走反向代理或内网控制，升级 `mcp` SDK 后重跑越权用例。
  - 2:1 权重下混合模式实质是「用 BM25 重排向量候选」，不负责捞回向量漏召（数学上必然，代码注释与 PR #54 已写明）；
    如需捞回能力要调权重（BM25:向量 > 0.76:1，即向量:BM25 < 1.31:1）或改融合结构，另行评估。
  - 检索延迟对机器负载敏感（T5 测量窗口 1 纯向量 160/190 ms、混合 166/254 ms；高负载时曾到秒级；
    T7 两路检索又增加约一次检索耗时），部署前需在目标机复测。

遗留项清理：`agent/app/rag/__init__.py` 模块说明缺 `news.py` / `news_ingest.py` 一项已由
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

- P3 记忆：用户画像 + 长期记忆，记忆管理页；记忆抽取评测达到基线后进入。
- P4 写操作：下单、挂单、撤单、加自选；待确认操作、幂等键、审计日志；红队用例 100% 通过才对用户开放。
