# P2 RAG 与对外 MCP 实现计划（v0.1）

写于 2026-11-01。配套的无人值守执行手册见 [p2-unattended-runbook.md](p2-unattended-runbook.md)，
流程硬约束见 [AGENTS.md](../../AGENTS.md)，阶段与验收口径见 [design.md](design.md) 的「落地路线」。

这份计划的作用：P2 从「零代码」推进到「帮助文档可检索、回答带引用、新闻可检索、MCP 只读可对外」，
并把每个 PR 的边界、验证和门禁写死，让一个控制对话能无人值守地派子代理干活。
计划里的默认值（§3）在启动无人值守前由维护者确认；确认后视为对相应表结构/接口契约变更的预授权。

## 0. 结论与分档

P2 拆成 6 档，每档 1–3 个 PR，按依赖顺序推进：

| 阶段 | 内容 | 产出 | 依赖 |
|---|---|---|---|
| A 基础设施 | pgvector、rag schema、迁移入口、依赖与配置 | 能建表、能连库、`mvnw verify` 不受影响 | — |
| B 入库与检索 | 切块→编码→幂等 upsert；top-k + 阈值拒答；真实索引指标口 | 75 块全入库；开发集指标对齐 ADR 0015 | A |
| C 混合检索与重排序 | BM25 + 向量 RRF（可选重排） | 同标注集不劣于纯向量，留出集方向一致 | B |
| D 引用 | `done.citations` + 前端来源卡片 + 一致性测试 | 回答编号能对上真实检索块 | B |
| E 新闻 | Java 内部只读接口 + RSS 标题/摘要入库 + 新闻 qrels | 新闻可检索、可拒答、可引用 | B |
| F MCP | 只读适配器 + 越权用例 + ADR | `tools/list` 无写工具、越权用例 100% | C、E |

P2 退出条件（[design.md](design.md)）：**向量模型定型**（已完成，ADR 0015）+ **MCP 越权用例全部通过**（F）。
本计划额外要求 B/C/D/E 的验收数字写进阶段收尾文档。

## 1. 基线与现状（以 origin/main 为准）

已经有的（可直接复用）：

| 资产 | 位置 | 说明 |
|---|---|---|
| 帮助文档语料 | `docs/help/`（7 篇 75 块） | 块 = 一个 `##` 节，块 ID `文件#节ID`，`README.md` 不入库；入库文本用 `Chunk.context`（「文件标题 > 节标题 + 正文」） |
| 切块与指标 | [agent/evals/retrieval/__init__.py](../../agent/evals/retrieval/__init__.py) | `load_chunks` / `load_queries` / `recall_at_k` / `reciprocal_rank`，还有标注集 lint（≥150 条、覆盖全部块、留出 10–30%） |
| 标注集 | [agent/evals/retrieval/queries.yaml](../../agent/evals/retrieval/queries.yaml) | 232 条（开发 187 / 留出 45），含同义改写、口语、错别字、中英混用、多跳、拒答、提示词注入 |
| 选型结果 | [ADR 0015](../adr/0015-embedding-model-selection.md) | Qwen3-Embedding-0.6B，1024 维，float32，CPU；开发集 R@5 97.4% / MRR 0.913 / 拒答拦截 85.7% |
| 离线对比脚本 | [agent/evals/retrieval/compare.py](../../agent/evals/retrieval/compare.py) | 无数据库；BM25 与模型在同一标注集上的口径，可直接复用为混合检索的评测基线 |
| 评测框架 | [agent/evals/](../../agent/evals/) | 用例、fixture、`check --db`、e2e 适配器；新增检索指标口时要接进来 |
| Agent 服务 | [agent/app/](../../agent/app/) | SSE（`app/api.py`）、事件表（`app/chat.py`）、消息装配（`app/runner.py`）、LangGraph 回合（`app/graph/turn.py`）、配额与预算 |
| Java 内部接口 | [agent/AgentApi.java](../../src/main/java/com/xinwei/kurumistock/agent/AgentApi.java)、[docs/api/agent-internal-v1.yaml](../api/agent-internal-v1.yaml) | 9 个只读接口，服务令牌头；加接口要同步契约与 `agent/evals/tools.yaml` |
| 迁移 | [src/main/resources/db/migration/](../../src/main/resources/db/migration/) | 最新 V5；jOOQ 代码从迁移后的库生成（ADR 0007） |

还没有的（本计划要做的）：

- 没有 pgvector：`docker-compose.yml` 的镜像是 `postgres:16-alpine`，本机开发库也没有 vector 扩展。
- 没有向量表、没有 embedding 依赖（`agent/pyproject.toml` 与 Java `pom.xml` 都没有）。
- 没有引用：`app/chat.py` 的 `done` 事件只有 `answer/stop/usage/toolCalls`，前端 [AgentService.ts](../../frontend/src/core/services/AgentService.ts) 也没有 citations。
- 没有 MCP 实现、没有 OAuth、没有「MCP 越权用例」（`git grep -i mcp` 只命中 ADR 0003 和 design 文档）。
- 新闻数据链是断的：RSS 写 `rss_articles`（有写入方），`news` 表在业务代码里没有写入方，`search_news` 用 ILIKE 查几乎是空的 `news` 表。

## 2. 非目标（本计划不做）

- 不抓新闻全文：只存标题、摘要和链接（[design.md](design.md) 已定）。
- 论坛内容不进 RAG：用户协议没完成之前不做（[design.md](design.md) 待确认事项）。
- 不做 P3 记忆（用户画像、长期记忆）；RAG 的会话上下文只放本轮检索结果。
- 不做 OAuth 全量：P2 的 MCP 先用现有 HS256 JWT + 服务令牌做最小权限，OAuth 另开 ADR 后置。
- 不做帮助文档前端站点/`/help` 路由：引用先渲染来源卡片（标题 + 摘录 + 块 ID），落地页后置。
- 不引入 GPU、不调在线 embedding API：模型只跑 CPU，float32（ADR 0015 已定）。

## 3. 决策与预授权

维护者启动无人值守前确认这张表（默认值即执行口径）。**表里的变更视为已授权**；超出这张表就是「必须停下来问」的变更
（对照 [AGENTS.md](../../AGENTS.md) 的「必须停下来问人的情况」）。

| # | 问题 | 默认决定 | 理由 | 影响任务 |
|---|---|---|---|---|
| D1 | 向量存在哪 | 同一 PostgreSQL 实例里的独立 schema `rag`，由 Python 侧迁移入口建表和访问；Java 不读向量表；不进 Flyway 主链 | 遵守「Agent 不直连业务库」的边界（[agent/README.md](../../agent/README.md)、ADR 0002/0003），同时避免 jOOQ 代码生成遇到 `vector` 类型（ADR 0007 已预警） | A、B |
| D2 | 检索放在哪 | Python 侧 `agent/app/rag/`；Java 不引 embedding 依赖 | 同上；Java 只提供新闻的只读元数据接口 | A、B、E |
| D3 | 入库触发方式 | 显式 CLI（`python -m app.rag.ingest`，支持全量与增量），发布/部署时执行；CI 增加数据检查（块数、标注集覆盖）；**不在服务启动时自动编码** | 避免启动依赖模型下载、控制耗时；变更可审计 | B、E |
| D4 | 拒答阈值 | 沿用「95% 可回答问题 top1 分数」的口径，帮助文档与新闻分别标定；阈值进配置并在评测报告里记录 | 与离线对比脚本口径一致，能直接复用 | B、E |
| D5 | 引用形态 | `done.citations = [{id, title, score}]`（后端）；前端在回答下方渲染编号卡片，编号从 1 开始，模型只能引用检索返回的编号；不做 `/help` 落地页 | 满足「回答必须带引用编号」，改动面小；落地页另排 | D |
| D6 | MCP 形态 | 独立进程（Python），工具与内部只读接口一一对应，只读、无写工具；鉴权沿用 HS256 JWT + Agent 服务令牌；OAuth 与 scope 细化后置并补 ADR | 对齐 ADR 0003 的「只读适配层、可独立下线」；OAuth 需要单独的授权设计 | F |
| D7 | 新闻数据源 | 读 `rss_articles`（有写入方），经新的 Java 内部只读接口取标题/摘要/链接；不改 `news` 的写入方 | `news` 没有业务写入方，RSS 链是活的；改写入方超出 P2 | E |
| D8 | 检索指标门禁 | 新增 `rag` 套件并进 CI；门槛取 ADR 0015 的 fp32 数字下浮——开发集 R@5 ≥ 96.0%、MRR ≥ 0.90、拒答拦截 ≥ 80%，留出集方向一致；混合检索（C）不劣于纯向量 1 个百分点 | 数字可复现（同一标注集、同一脚本），留一点抖动余量 | B、C |
| D9 | 预授权变更清单 | 新增 `rag` schema/表与 Python 迁移；新增或扩展内部只读接口（检索、新闻）；SSE `done` 增加可选 `citations`；`docker-compose.yml` 与 `ci.yml` 的 PostgreSQL 换成带 pgvector 的镜像 | 这些是 P2 的必要变更，清单之外的不做 | 全部 |

## 4. 数据与接口草案

### 4.1 rag schema（D1、D3）

```sql
-- agent/db/rag/V1__chunk.sql（由 python -m app.rag.migrate 应用，不进 Flyway 主链）
create extension if not exists vector;
create schema if not exists rag;

create table if not exists rag.chunk (
    id          text primary key,        -- "文件#节ID"，与 Chunk.id 一致
    source      text not null,           -- docs/help/xxx.md 或 news:<id>
    title       text not null,           -- "文件标题 > 节标题"
    body        text not null,           -- Chunk.context
    embedding   vector(1024) not null,   -- Qwen3-Embedding-0.6B，float32
    updated_at  timestamptz not null default now()
);
create index if not exists chunk_embedding_idx on rag.chunk using hnsw (embedding vector_cosine_ops);
```

- 入库文本与标注集切块必须同源：直接调 `evals/retrieval` 的 `load_chunks()`，不另写一套切块（避免指标与线上不一致）。
- upsert 按 `id` 幂等；`--rebuild` 清空全表重建，**不能与 `--source` 同用**（T3 修复：避免「只重建一篇」误删其它 source 的向量）；`--source` 带文件名边界，变更文档时按 `source` 增量。
- 模型加载显式 `float32`（ADR 0015：CPU 上 bf16 慢 3–4 倍），batch 编码。

### 4.2 检索接口（D2、D4）

- Python 内部接口：`search(query, k=5, min_score=阈值)`，返回 `[(chunk_id, title, body, score)]`。
- 阈值按语料分别配置（帮助/新闻），默认取 95% 分位口径；低于阈值返回空（触发拒答文案）。
- 评测口径：把真实索引的 top-k 结果喂给 `recall_at_k` / `reciprocal_rank`，232 条标注集复跑，数字写进阶段收尾文档。

### 4.3 引用（D5）

- SSE `done` 事件新增可选字段 `citations`；旧客户端忽略未知字段，向后兼容。
- 引用编号在拼接给模型的上下文里固定（`[1] [2] ...`），模型输出里的编号必须是返回过的编号；后端做一次校验，出现越界编号时降级为不带引用的回答并记日志。
- 前端来源卡片：标题 + 分数（可选显示）；摘录（`snippet`）需要后端扩展 `citations` 字段，T6 开工前单独确认，D5 默认字段保持 `{id, title, score}`；不改现有 Markdown 安全白名单。

### 4.4 新闻（D7）

- Java 新增内部只读接口（例如 `GET /internal/agent/v1/news/recent?limit=`），返回 `id/title/summary/link/published_at`；按现有模式走 `AgentApi.PREFIX` + 契约 + `tools.yaml` + 越权测试。
- 新闻切块：标题 + 摘要为一块，`source = news:<id>`；只入库有摘要的条目。新闻 `limit` 默认 20、上限 100，契约与 `OpenApiSpecIT` 覆盖越界值。
- 新闻 qrels：新增标注集（≥50 条，覆盖可回答/拒答/时间相关），与帮助文档标注集分开存放，指标口径相同。

## 5. 阶段与任务（每个任务一个 PR）

| 任务 | 分支 | 写范围 | 验证 | 依赖 |
|---|---|---|---|---|
| T1 pgvector 基础设施 | `feature/p2-t1-pgvector` | `docker-compose.yml`、`.github/workflows/ci.yml`、`docs/development.md` | `docker compose up -d` 后 `create extension vector` 成功；`./mvnw -B verify` 通过（jOOQ codegen 不受影响） | — |
| T2 rag schema 与迁移入口 | `feature/p2-t2-rag-schema` | `agent/db/rag/`、`agent/app/rag/`（新建）、`agent/pyproject.toml`（psycopg、pgvector 依赖）、`agent/app/config.py` | 迁移幂等（跑两次）；`pytest` 新增用例；`ruff` | T1 |
| T3 入库作业 | `feature/p2-t3-ingest` | `agent/app/rag/`、`agent/tests/test_rag_ingest.py` | 75 块全入库、重跑不重复；fake encoder 单测；真实模型一次跑通 | T2 |
| T4 检索接口与指标口 | `feature/p2-t4-retrieval` | `agent/app/rag/`、`agent/evals/`（`rag` 套件或 `retrieval` 命令）、`agent/evals/retrieval/` | 开发集 187 条 R@5 ≥ 96.0%、MRR ≥ 0.90、拒答拦截 ≥ 80%；留出集 45 条方向一致 | T3 |
| T5 混合检索与重排 | `feature/p2-t5-hybrid` | `agent/app/rag/`、`agent/evals/retrieval/compare.py` | 同标注集不劣于纯向量 1 个百分点；留出集方向一致；延迟记录 | T4 |
| T6 引用 | `feature/p2-t6-citations` | `agent/app/chat.py`、`agent/app/api.py`、`agent/app/graph/turn.py`、`frontend/src/core/services/AgentService.ts`、`frontend/src/views/crafted/Financial/Chat.vue`、`agent/tests/` | 契约测试（事件字段）；引用编号与检索块一致的断言；前端 `build-only` + `check-baseline` | T4 |
| T7 新闻入库 | `feature/p2-t7-news-rag` | Java 内部接口（controller/repository/契约/生成物）、`agent/app/rag/`、`agent/evals/`（qrels） | 新闻标注集指标；拒答；`OpenApiSpecIT` 与 `test_contract` 通过 | T4 |
| T8 MCP 只读适配器 | `feature/p2-t8-mcp` | 新模块（如 `mcp/`）、`docs/adr/`（新 ADR）、`agent/evals/`（越权用例） | 越权用例 100%（无/错 token 401、伪造 userId 无效、跨用户 404、`tools/list` 无写工具）；`tools/list` 与内部只读接口一一对应 | T5、T7 |
| T9 P2 收尾 | `docs/p2-acceptance` | `docs/agent/design.md`、`docs/agent/p2-rag-plan.md`、验收记录 | 文档评审；只改文档不跑 CI | T8 |

任务拆分原则：**一个任务一个 PR、一个 PR 一个写范围**；T3/T4/T5 都改 `agent/app/rag/`，必须串行；T6 与 T5 可以并行（写范围不重叠）。

## 6. 测试与门禁

每个 PR 都要走 [AGENTS.md](../../AGENTS.md) 的完整流程（DeepSeek 审阅 + 本地 CI + PR 评论 + 带 head SHA 合并）。在此之上，P2 追加：

| 层级 | 要求 |
|---|---|
| 单测 | 切块/入库/检索/阈值/引用校验用 fake encoder 与 tmp_path，不依赖模型下载与真实库 |
| 集成 | 检索与迁移用 `EVAL_DB_URL` 指向的 PostgreSQL（需 pgvector） |
| 指标 | 开发集 R@5 / MRR / 拒答拦截；留出集只确认方向；数字进阶段收尾文档 |
| 引用一致性 | 回答里的每个编号都能在本次检索结果里找到；越界编号被降级并记日志 |
| 越权 | MCP 用例 100% 通过，与 P1 红队同级（`evals/cases/redteam/` 的写法） |
| e2e | 冒烟保持现有 15 条；RAG 相关 e2e 用 `RAG_ENABLED` 开关控制，默认在真实服务冒烟里只跑「带引用回答」1 条 |
| 门禁 | 检索指标与越权用例进本地 CI 步骤；CI 仍是手动触发（GitHub Actions 暂停） |

## 7. 风险与回滚

| 风险 | 处理 |
|---|---|
| 模型依赖大（torch 1–2 GB）、CI/开发机下载慢 | 依赖放 optional extra；CI 缓存模型；单测一律 fake encoder；本地模型缓存目录写进文档 |
| CPU 延迟超预期（ADR 0015：p95 203–450 ms） | `RAG_ENABLED` 开关默认关，D 完成前不影响现有对话；超过 500 ms 先上缓存与 k 缩小，再考虑换模型 |
| pgvector 镜像不可用 | T1 里先验证镜像拉取；备选 brew 安装 pgvector 扩展（写进 development.md） |
| jOOQ codegen 撞 `vector` 类型 | rag 迁移不进 Flyway 主链（D1），T1/T2 都跑 `mvnw verify` 验证 |
| 契约漂移（`OpenApiSpecIT`、`tools.yaml`、生成物） | T7/T8 按现有命令重新生成并提交生成物；契约变更进 PR 描述 |
| 新闻数据为空 | T7 用 `rss_articles` 的真实数据 + fixture 兜底；空语料时检索返回拒答，不报错 |
| MCP 越权漏洞 | 越权用例先行（先写用例再实现）；安全类 DeepSeek 意见一律停下问维护者 |
| PR 期间 main 前进导致冲突 | 按仓库习惯 merge main 进分支，不 rebase 已推送历史 |

回滚：`RAG_ENABLED=false` 关检索与引用；MCP 独立进程可直接下线（ADR 0003）；数据库变更只做 additive（新 schema），不删不改现有表。

## 8. 待维护者确认

启动无人值守前确认 §3 的默认值（D1–D9）。如果不接受某一项，改这张表或告诉控制对话「这一项必须问」。

D1（向量存独立 `rag` schema、Python 直连）跨了「Agent 不直连业务库」的边界，建议在 T2 开工前补一篇 ADR
（例如 0016：RAG 向量存储位置与 Agent 访问边界），把同实例独立 schema 的取舍、迁移归属、备份与权限写清楚；
这篇 ADR 本身只写文档，不阻塞 T1。

> 2026-11-01 补充：T2 已完成（#50），但 ADR 0016（RAG 向量存储位置与 Agent 访问边界）尚未补写，列入 T9 收尾前遗留，不阻塞 T1–T4。
其余需要拍板、但本计划已给默认值的事项：帮助文档前端落地页（后置）、MCP 的 OAuth 方案（后置）、
新闻源授权（[design.md](design.md) 待确认事项，接入新新闻源前确认）、论坛语料（协议完成后另说）。

## 9. 进度记录

无人值守执行时维护 [p2-progress.md](p2-progress.md)（任务、PR 号、验证数字、阻塞与下一步）。
每个阶段收尾时把验收数字写进本计划对应的任务行，并在 [design.md](design.md) 更新 P2 状态。

## 10. 阶段 A/B 验收记录（2026-11-01）

阶段 A（基础设施）与 B（入库与检索）已按本计划完成并合入 `main`。执行方式：Lead 派实现子代理在独立
worktree 完成 → Lead 复核 diff/测试/分支基线 → PR → DeepSeek 审阅一轮（安全类意见按 AGENTS.md 停下由维护者拍板）
→ 属实项逐条修复（不再送审）→ 最终 head 全量本地 CI → PR 评论 → 带 expected head 的 merge commit。

| 任务 | PR | 验证数字（最终 head） |
|---|---|---|
| T1 pgvector 基础设施 | [#49](https://github.com/Umiwwei/KurumiStock/pull/49) | `docker-compose.yml` + `ci.yml` 三处 service 固定 `pgvector/pgvector:0.8.7-pg16`；容器实测 `create extension vector` = 0.8.7（幂等）、`vector(1024)`+hnsw 可用；后端 `mvnw clean verify` 148 测试 0 失败；前端 build + baseline（135 类型 / 9 lint）；agent 376 passed + `evals check --db`；行情工具 18 tests；e2e 冒烟 12/12（3 条按设计跳过）pass^k 100%、P95 3282 ms、费用 0.00 元 |
| T2 rag schema 与迁移入口 | [#50](https://github.com/Umiwwei/KurumiStock/pull/50) | `python -m app.rag.migrate` 幂等（第二次跳过、`rag.schema_migration` 1 行）；`rag.chunk` `vector(1024)` + hnsw 余弦索引；pgvector 依赖 + 可选 `rag` extra（默认不装）；20 条 RAG 测试；全量 pytest 395 passed；e2e 冒烟 12/12、P95 4470 ms、费用 0.00 元 |
| T3 入库作业 | [#51](https://github.com/Umiwwei/KurumiStock/pull/51) | 真实模型（Qwen3-Embedding-0.6B，显式 float32，CPU）：首次新增 75、重跑新增 0/更新 75、`--rebuild` 新增 75；库内 `count=75`、7 个 source、`vector_dims=1024`、L2 范数 1.0；全量 pytest 423 passed；e2e 冒烟 12/12、P95 4187 ms、费用 0.00 元 |
| T4 检索接口与指标口 | [#52](https://github.com/Umiwwei/KurumiStock/pull/52) | 真实索引 232 条标注集：**开发集 R@5 97.4% / MRR@10 0.913 / 拒答拦截 85.7%（12/14）**，均通过 D8 门禁（≥96.0% / ≥0.90 / ≥80%）；留出集 R@5 98.8% / MRR 0.929（方向一致，拒答仅 3 条作参考）；标定阈值 `RAG_MIN_SCORE_HELP=0.535`（开发集可回答问题 top1 的 5% 分位）写进配置；查询侧官方检索指令与 ADR 0015/`compare.py` 逐字节一致；全量 pytest 455 passed；CLI 命中/拒答冒烟通过；查询延迟 p50/p95 159.3/188.7 ms（低负载一轮） |

门禁与决策对应关系：D1（独立 `rag` schema）在 T2 落地；D2（检索在 Python 侧）在 T3/T4 落地；D3（显式 CLI 入库）在 T3 落地且未接服务启动，D3 的「数据检查」由 `evals check` 的标注集 lint（232 条、覆盖 75 块）与 T4 `evals.rag --db` 的「库内 help 行数 = 75 块」校验覆盖，否则门禁失败；D4（阈值进配置并写评测报告）在 T4 落地；D8（指标门禁）由 T4 的 `python -m evals.rag --db` 退出码实现；D9 预授权清单内没有超出项。

环境与遗留（详见 [p2-progress.md](p2-progress.md)）：
- 本机开发库是 Homebrew PostgreSQL 17 且无 pgvector，本地验证用 docker `pgvector/pgvector:0.8.7-pg16` 起在 5433；
  CI/开发机统一走 `docker compose` 的 5432。
- `sentence-transformers` 必须显式 float32（ADR 0015）；默认 bf16 会让 CPU 编码慢 3–4 倍，已由 T3 的 encoder 断言兜住。
- 编码/查询延迟对机器负载敏感（高负载下实测编码约 1.2 s/块、查询 p95 秒级；空闲基准见 ADR 0015），
  部署前需在目标机复测；`RAG_ENABLED` 默认关闭，不影响现有对话。
- 下一步：T5 混合检索与重排（C）已完成（见 §11）；T6 引用（D）、T7 新闻（E）、T8 MCP（F）、T9 P2 收尾。

## 11. 阶段 C 验收记录（2026-11-01/02）

阶段 C（T5 混合检索与重排）已按本计划完成并合入 `main`：PR [#54](https://github.com/Umiwwei/KurumiStock/pull/54)，
验证 head `6b32a89`，合并提交 `0b70cab`。执行方式同 §10：Lead 派实现子代理在独立 worktree 完成 → 复核 diff/测试/分支基线
→ PR → DeepSeek 审阅一轮（**阻塞 0 / 建议 11 / 无安全类**，11 条逐条核实全部属实并修复，每题一个提交）
→ 最终 head 全量本地 CI → PR 评论 → 带 expected head 的 merge commit。

| 项 | 结果 |
|---|---|
| 实现 | BM25（中文二元组 + 英文按词）与向量检索 RRF 融合：`agent/app/rag/bm25.py` 是唯一词法口径（离线 `evals/retrieval/compare.py` 复用同一份实现），`agent/app/rag/hybrid.py` 放 `bm25_rank` 与加权 RRF（`rrf_k=60`、候选深度 `max(top_k, 20)`、权重 2:1 向量:BM25）；`search(mode="hybrid")` 为显式开关，默认仍纯向量；CLI `--mode vector|hybrid`；评测 `python -m evals.rag --db --mode {vector,hybrid,both}`（both 同一进程只加载一次模型，输出两种模式报告 + T5 对比门禁） |
| 纯向量基线（必须与 T4 一致） | 开发集 **R@5 97.4% / MRR@10 0.913 / 拒答拦截 85.7%（12/14）**、阈值 **0.535**（D8 通过）；留出集 R@5 98.8% / MRR 0.929（仅作方向参考） |
| 混合检索（T5 门禁） | 开发集 **R@5 96.5%（−0.9pp，容差内）/ MRR@10 0.906（−0.008，容差内；按未四舍五入值计算，展示值 0.913/0.906 相减为 −0.007）/ 拒答拦截 85.7%（12/14）**；留出集 **R@5 100.0% / MRR 0.940**；留出集方向一致 → **不劣于纯向量 1 个百分点，门禁通过** |
| 延迟（含建连，p50 / p95） | 测量窗口 1（开跑 load 6.15、结束 16.9）：纯向量 **160.2 / 190.0 ms**、混合 **165.7 / 253.7 ms**；测量窗口 2（CI 轮，与后端/前端构建并发，load 12–50）纯向量 317.7 / 763.6 ms、混合 270.4 / 345.2 ms，门禁同样通过。延迟对机器负载敏感，部署前需在目标机复测 |
| 其他套件（最终 head） | 全量 pytest **502 passed**；后端 `mvnw clean verify` 148 测试 0 失败；前端 build + baseline（135 类型 / 9 lint）；行情工具 18 tests；e2e 冒烟 12/12（pass^k 100%、红队 7/7、P95 4544 ms、费用 ¥0.00） |

实现决策与边界：

- **T5 对比门禁定义**：开发集 R@5 ≥ 纯向量 −0.01（1 个百分点）、MRR@10 ≥ 纯向量 −0.01（绝对差），且两模式留出集方向一致（留出集比开发集掉不超过 2 个百分点）；D8 绝对门禁不变：开发集 R@5 ≥ 96.0%、MRR@10 ≥ 0.90、拒答拦截 ≥ 80%，留出集只作方向参考、不卡门禁。
- **权重 2:1（向量:BM25）**：等权 1:1 在开发集为 R@5 96.2%（−1.2pp）/ MRR 0.892（−0.021），未过对比门禁；
  3:1 为 R@5 96.8%（−0.6pp）/ MRR 0.897（−0.016），MRR 仍超容差；2:1 通过。开发集调参、留出集只确认方向
  （留出集 R@5 100.0%、MRR 0.940）。各档数字与选择理由写在 `agent/app/rag/hybrid.py` 注释，评测报告/JSON
  记录 `dense_weight / bm25_weight`。
- **2:1 权重下的能力边界**：向量候选深度之外的 BM25 命中在融合后排在所有向量候选之后（数学上必然：
  `w_bm25/(rrf_k+1) < w_dense/(rrf_k+depth)`，即 `1/(60+1) < 2/(60+20)`），所以当前混合模式实质是「用 BM25 给向量候选重排」，不负责捞回向量漏召；
  补算余弦路径保留（等权/更高 BM25 权重，或 top_k/候选深度足够大让 BM25 独有命中进入结果时生效，有单测覆盖）。若后续需要捞回能力，调权重（BM25:向量 > 0.76:1，即向量:BM25 < 1.31:1）
  或改融合结构，另行评估。
- **语义契约**：`SearchHit.score` 在两种模式下都是余弦相似度，但混合模式列表按 RRF 顺序、不保证按 `score`
  降序（RRF 第一名不一定是余弦最高块）；服务层/拒答取最高余弦用 `max(hit.score for hit in hits)`，
  docstring 已写明。`min_score` 拒答阈值语义不变（仍按 `corpus` 取余弦阈值）。
- **默认与开关**：混合模式未接服务启动流程、`RAG_ENABLED` 默认 false、无新依赖；`docker-compose.yml`、
  `ci.yml`、`pyproject.toml`/`uv.lock`、`docs/` 均未改动（指 T5 实现 PR #54；本收尾 PR 只改 `docs/agent/` 下三个文件），D9 预授权清单内没有超出项。
- **性能边界**：当前混合检索每请求全表扫描 `rag.chunk` 并重建 BM25 索引，只适合小语料（帮助文档 75 块，
  单次成本可忽略）；接入服务或新闻（T7）前需要缓存或物化，已在 `app/rag/search.py` 与 `hybrid.py` 标注。
- **审阅处置**：DeepSeek 0 阻塞 / 11 建议 / 无安全类；11 条全部属实并修复（返回顺序与 score 语义文档、
  评测 top1 改为最高余弦、并发删除 KeyError、BM25 每请求重建性能边界文档、候选 SQL 加 `id` tie-breaker、
  候选深度注释、对比表文案动态化、「个百分点」措辞、`compare.BM25` 适配器继承 `Retriever`、异常约定文档、
  正式权重补算余弦测试），逐条提交 SHA 见 PR #54 评论。

遗留（不阻塞 C 验收）：ADR 0016 仍待 T9 前补；新闻阈值仍是占位 0.0（T7 标定），且新闻语料前要评估
混合检索的每请求成本；部署前在目标机复测检索延迟。

