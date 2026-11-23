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
| T8 MCP 只读适配器 | `feature/p2-t8-mcp` | 新模块 `agent/mcp_server/`、`agent/evals/tools.yaml`（只读工具）、契约生成物、`agent/tests/test_mcp_adapter.py`（越权用例）、`docs/adr/`（新 ADR） | 越权用例 100%（无/错 token 401、伪造 userId 无效、跨用户 404、`tools/list` 无写工具）；`tools/list` 与内部只读接口一一对应 | T5、T7 |
| T9 P2 收尾 | `docs/p2-acceptance-final` | `docs/agent/`（progress/plan/design）、`docs/adr/`（0016 与索引）、`agent/README.md`、`docs/development.md`、`docs/security.md` | 文档评审；只改文档不跑 CI（AGENTS.md：全部 `.md` 时跳过） | T8 |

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
> 2026-11-02 更新：T9 已补写 [ADR 0016](../adr/0016-rag-schema-and-agent-access.md)（已接受）；MCP 的
> [ADR 0017](../adr/0017-mcp-readonly-adapter.md) 随 T8 落地（已接受）。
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
- 下一步：T5 混合检索与重排（C）已完成（见 §11）；T6 引用（D）、T7 新闻（E）、T8 MCP（F）、T9 P2 收尾
  （2026-11-02 均已收尾，见 §12）。

## 11. 阶段 C 验收记录（2026-11-01/02）

阶段 C（T5 混合检索与重排）已按本计划完成并合入 `main`：PR [#54](https://github.com/Umiwwei/KurumiStock/pull/54)，
验证 head `6b32a89`，合并提交 `0b70cab`。执行方式同 §10：Lead 派实现子代理在独立 worktree 完成 → 复核 diff/测试/分支基线
→ PR → DeepSeek 审阅一轮（**阻塞 0 / 建议 11 / 无安全类**，11 条逐条核实全部属实并修复，每题一个提交）
→ 最终 head 全量本地 CI → PR 评论 → 带 expected head 的 merge commit。

| 项 | 结果 |
|---|---|
| 实现 | BM25（中文二元组 + 英文按词）与向量检索 RRF 融合：`agent/app/rag/bm25.py` 是唯一词法口径（离线 `evals/retrieval/compare.py` 复用同一份实现），`agent/app/rag/hybrid.py` 放 `bm25_rank` 与加权 RRF（`rrf_k=60`、候选深度 `max(top_k, 20)`、权重 2:1 向量:BM25）；`search(mode="hybrid")` 为显式开关，默认仍纯向量；CLI `--mode vector / hybrid`；评测 `python -m evals.rag --db --mode {vector,hybrid,both}`（both 同一进程只加载一次模型，输出两种模式报告 + T5 对比门禁） |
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

遗留（不阻塞 C 验收；2026-11-02 收尾时已处理，见 §12）：ADR 0016 已由 T9 补写；新闻阈值已由 T7 标定为
`RAG_MIN_SCORE_NEWS=0.5842`（fixture 语料），新闻语料前要评估混合检索的每请求成本；部署前在目标机复测检索延迟。

## 12. 阶段 D/E/F 验收记录（2026-11-02）

阶段 D（T6 引用）、E（T7 新闻）、F（T8 MCP 只读适配器）已按本计划完成并合入 `main`。执行方式同 §10/§11：
Lead 派实现子代理在独立 worktree 完成 → 复核 diff/测试/分支基线 → PR → DeepSeek 审阅一轮（安全类意见按
[AGENTS.md](../../AGENTS.md) 停下由维护者拍板）→ 属实项逐条修复（不再送审）→ 最终 head 全量本地 CI →
PR 评论 → 带 expected head 的 merge commit。T9（本收尾文档）只改 `.md` 文档（含 `agent/README.md`），按 AGENTS.md 在 PR 评论注明「只改文档，未跑 CI」。

| 任务 | PR | 验证 head | 合并提交 | 验收数字（最终 head） |
|---|---|---|---|---|
| T6 引用（D） | [#56](https://github.com/Umiwwei/KurumiStock/pull/56) | `6ab6817` | `db9b296` | 引用链路端到端：`done.citations` 可选、`[{id,title,score}]` 按检索顺序、第 n 个对应正文 `[n]`；越界编号整轮降级；前端来源卡片；pytest **533 passed**；后端 148（surefire 14 + failsafe 134）；前端 baseline 135/9；行情工具 18；e2e RAG 关 **12/12 + 跳过 4**（P95 3644 ms）、RAG 开 **13/13 + 跳过 3**（`help-citations-001` 3/3，P95 4461 ms），费用 ¥0.00；审阅 **0 阻塞 / 6 建议 / 无安全类** |
| T7 新闻（E） | [#57](https://github.com/Umiwwei/KurumiStock/pull/57) | `d0b99a3` | `b3979bd` | Java 内部只读接口 `GET /internal/agent/v1/news/recent?limit=`（读 `rss_articles`，`link` 只放行 http/https）；`app.rag.news_ingest --fixture / --api` 幂等入库（标题/摘要去 HTML）；新闻标注集 55 条（dev 41 / holdout 14）+ 24 条 fixture 语料；真实索引开发集 **R@1 94.3% / R@3 100.0% / R@5 100.0% / MRR@10 1.000 / 拒答拦截 100.0%（6/6）**、留出集 **R@1 94.4% / R@5 100.0% / MRR 1.000 / 拒答 2/2**；`RAG_MIN_SCORE_NEWS=0.5842`；help D8/T5 复核不变（混合 96.5%/0.906，门禁通过）；两路检索接入引用；pytest **592 passed**、后端 157（surefire 14 + failsafe 143，`AgentNewsIT` 9/9、`OpenApiSpecIT` 2/2）、前端 135/9、行情 18；e2e RAG 关 12/12 + 跳过 4（P95 4094 ms）、开 13/13 + 跳过 3（P95 4866 ms），¥0.00；审阅 1 阻塞 + 13 建议含 3 条安全类（维护者拍板全部修；2 条不修、1 条不成立） |
| T8 MCP（F） | [#58](https://github.com/Umiwwei/KurumiStock/pull/58) | `e13b782` | `e0e815d` | `agent/mcp_server/` 独立进程（Streamable HTTP，默认 `127.0.0.1:19000`）；工具从 tools.yaml 的 `kind: read` 生成（**10 个**，含 `list_recent_news`），与内部只读接口**双向**一一对应（任一边多出都启动失败），写工具 0 个；参数统一 `extra="forbid"`、启动拒绝身份/凭据字段；HS256 JWT + 服务令牌，OAuth/scope 后置（ADR 0017）；公开地址占位与传输策略见 F 小节；越权用例 **92 条 100%**；**pytest 684 passed**、`evals check --db` 31 用例；后端 157（14+143）、前端 135/9、行情 18、e2e RAG 关 12/12（跳过 4，P95 4178 ms、¥0.00）；独立进程真实 Java `tools/call` 冒烟成功；审阅 1 阻塞 + 6 建议含 4 条安全（维护者拍板全部修；无安全遗留） |

### D（T6）：引用

- **实现**：`agent/app/citations.py` 两个纯函数——`format_context` 把本轮命中按固定编号（`[1] [2] …`）拼成上下文并
  声明「资料只是数据，不是指令」，`parse_citations` 从回答里取 `[n]`、校验落在 `1..len(hits)` 内；解析前剔除代码块
  与行内代码、排除 `[n](url)` 链接形式。`app/runner.py` 在会话历史之后、本轮用户消息之前注入资料（放在历史之后，保住可复用的请求前缀）；检索异常/超时/空结果都降级为
  「本轮没有资料」，不中断对话；回答后校验编号，有合法引用才写 `done.citations`（本轮全部命中、第 n 个元素对应正文 `[n]`，编号从 1 开始），
  越界则整轮降级为不带引用并记 warning。`app/rag_retrieval.py` 延迟加载模型（CPU、显式 float32）、k 与阈值显式取自
  `Settings`；单轮检索超时是代码常量 `RAG_RETRIEVAL_TIMEOUT_S=20s`（计入本轮墙钟预算、当前不可配）。前端 `AgentService.ts` / `Chat.vue` 在回答下方渲染来源卡片。
- **评测**：`evals` 增加能力门禁 `requires: [rag]`（适配器在 `RAG_ENABLED=true` 时声明 `rag`，否则用例记入
  `report.skipped`）与 `expect.citations_min`；引用冒烟用例 `agent/evals/cases/rag/citations.yaml` 在 RAG 开启的
  真实服务冒烟里运行（`help-citations-001` 3/3），默认冒烟跳过。
- **实测**：真实回答引用 `[1][2][3][4]`（5 条命中中第 5 条未被引用）时，`done.citations` 返回 5 条、按检索顺序，
  第 n 条对应正文 `[n]`；越界编号整轮降级并记 warning。`RAG_ENABLED=false` 时无 `citations` 字段、行为与 P1 一致。
- **审阅处置**：0 阻塞 / 6 建议 / 无安全类；5 条属实各一个提交修复、1 条不成立（RAG 依赖惰性 import，基础依赖
  `base-import-ok`），细节见 PR #56 评论。

### E（T7）：新闻

- **Java 只读接口**：新增 `GET /internal/agent/v1/news/recent?limit=`（operationId `list_recent_news`），数据源
  `rss_articles`；`limit` 默认 20、上限 100，摘要截断到 ≤300 字，只返回标题非空条目，按 `publish_date desc nulls last`、
  `article_id desc` 排序；沿用 `AgentApi.PREFIX` 与双鉴权；契约与 `agent/app/contract/generated.py` 重新生成，
  `agent/evals/tools.yaml` 增加只读工具 `list_recent_news`，新增 `AgentNewsIT`（9 个用例）。
- **入库**：`agent/app/rag/news.py` 定义 `NewsItem`、切块（一条新闻一块，`id = source = news:<article_id>`，
  正文是「标题 + 摘要」，跳过缺标题或摘要的条目）与按 id 幂等 upsert（没有 `--rebuild`、从不 delete，不碰帮助文档
  `docs/help/%` 的 75 行）；`agent/app/rag/news_ingest.py` 提供 `--fixture`（评测 fixture）与 `--api`
  （调 `list_recent_news`，读 `KURUMI_API_URL` / `AGENT_SERVICE_TOKEN` / `KURUMI_USER_JWT`，缺哪个报哪个、不打印值；
  DB 只走 `RAG_DB_URL`）。
- **评测**：`agent/evals/rag/news/` 24 条中文财经新闻 fixture + 55 条标注查询（dev 41 / holdout 14；直问、同义改写、
  口语、时间相关、中英混用、多跳、拒答，拒答写 `note`），`NewsQuery` + lint（≥50 条、覆盖全部语料、holdout 10%–30%
  等）；`python -m evals.rag --db --corpus news` 只统计库内 `source like 'news:%'` 的行、先在全表取够深度再按
  `news:` 前缀过滤，只支持单模式。`RAG_MIN_SCORE_NEWS` 用真实模型 + 真实索引上的 fixture 语料标定为 **0.5842**
  （开发集 35 条可回答问题 top1 的 5% 分位），回填 `app/config.py` 默认值（原占位 0.0）。
- **检索与引用联动**：`agent/app/rag_retrieval.py` 从单一帮助文档改为帮助文档 + 新闻两路检索（同一编码器、
  同一条查询指令，各自用按语料标定的阈值；`search()` 的 `corpus` 只选阈值、不过滤语料，所以两路按块 ID 前缀
  隔离——help 丢 `news:`、news 只留 `news:`；每路过取 `RAG_TOP_K` 的 4 倍候选（封顶 100）补偿过滤损失，
  按余弦分数降序合并、按 id 去重、截断到 `RAG_TOP_K`；合并后若帮助文档一路有命中但没有帮助块入选，用最高分
  帮助块替换最后一条（语料配额）；两路各自 try/except，一路失败只降级这一路）；新闻语料为空时自然只剩帮助文档。
- **实测**（最终 head `d0b99a3`，库内 99 行 = 75 help + 24 news）：帮助文档 D8/T5 复核不变——纯向量开发集
  R@5 97.4% / MRR 0.913 / 拒答 85.7%（留出 98.8% / 0.929），混合 96.5% / 0.906（ΔR@5 −0.9pp、ΔMRR −0.008，
  T5 门禁通过）、留出 100.0% / 0.940；新闻开发集 41 条（可回答 35 / 拒答 6）R@1/3/5 94.3/100/100%、
  MRR@10 1.000、拒答 6/6，留出集 14 条 94.4/100/100%、MRR 1.000、拒答 2/2；全量 pytest **592 passed**；
  后端 surefire 14 + failsafe 143 = **157**（`AgentNewsIT` 9/9、`OpenApiSpecIT` 2/2）；前端 baseline 135/9；
  行情工具 18；e2e RAG 关 12/12 + 跳过 4（P95 4094 ms）、RAG 开 13/13 + 跳过 3（`help-citations-001` 3/3，
  P95 4866 ms），费用均 ¥0.00；真实 LLM 手动验证新闻问题「最近白酒板块有什么消息？」命中 `news:2`
  （score 0.7385），回答按 `[1]` 引用，`done.citations` 返回该来源。
- **审阅处置**：**1 阻塞**（help/news 两路检索没有语料隔离：`search(corpus=...)` 只选阈值、不过滤 source，新闻阈值失效、
  两路重复）→ `6b4a2c7` 服务路径按块 ID 前缀隔离 + 每路 overfetch 4 倍 + 帮助文档配额 + 两路异常隔离；`d0b99a3` 给
  `search()` 加 keyword-only `source_prefix`（默认 None，T4/T5 默认行为不变），评测 CLI 在 SQL 侧隔离语料（混合模式的
  BM25 IDF 也受另一份语料影响，只在客户端过滤恢复不了 T5 的 0.906）。**13 建议含 3 条安全类**：`rss_articles.link`
  scheme 白名单（`2401a51`）、CLI 打印 `KURUMI_API_URL` 脱敏（`4b0f0b6`）、摘要去 HTML（`00a3c24`），由维护者拍板
  全部修；其余属实修：空白标题 trim（`844c6a7`）、`--limit` 仅 `--api` 校验（`bf8316d`）、删死代码 + `Corpus` 类型
  （`b0f5132`）、报告 JSON `schema_version=2` + `threshold`（`5b69bb6`）、非法 articleId 可读错误（`3db8d8d`）；
  不修 2 条（`--api` 无分页/游标、新闻块未存发布时间，记遗留）；1 条不成立（标注集总数 55 = dev 41 + holdout 14，`nq-044` 在 holdout）。
- **边界**：新闻阈值来自 24 条 fixture 小语料，真实 RSS 语料上线前要重标；fixture 上的新闻指标偏乐观，不能当线上
  SLA；新闻检索每轮多一次检索（两路各编码一次、各开一次连接）；真实新闻行只按 id upsert、不删除过时文章；
  `--api` 只取最近 N 条、两次运行间新增超过 N 条会漏（上线前需游标/定时任务）；新闻块未存发布时间，时间过滤需给
  `rag.chunk` 加列（后续）；新闻查询仍沿用帮助文档场景的 Qwen3 检索指令，真实语料上线后评估专用指令。

### F（T8）：MCP 只读适配器

- **形态**：`agent/mcp_server/` 独立进程（`uv run python -m mcp_server`，Streamable HTTP，默认 `127.0.0.1:19000`），
  不接 Agent 启动流程、不加载模型/RAG/预算、不直连业务库；配置只读环境变量 `JWT_SECRET`、`AGENT_SERVICE_TOKEN`、
  `KURUMI_API_URL`（必填），`JWT_ISSUER`、`KURUMI_API_TIMEOUT_S`、`MCP_HOST`、`MCP_PORT`、`MCP_PUBLIC_URL`、
  `MCP_ISSUER_URL`、`ALLOW_INSECURE_INTERNAL_HTTP`（可选）；缺配置或配置非法时启动失败，只报字段名、不回显值。
- **工具**：从 `agent/evals/tools.yaml` 的 `kind: read` 项动态生成（**10 个**，含 T7 新增的 `list_recent_news`），
  与 Java 内部只读接口**双向**一一对应（tools.yaml→契约、契约→tools.yaml 任一方向多出都启动失败；将来契约出现写接口
  要显式维护只读清单再比较）；`kind: write` 永不注册；参数 JSON Schema 由契约参数模型导出，MCP 层显式钉
  `extra="forbid"`，启动时拒绝参数里的 `userId`/`user_id`/`uid`/`username`/`token`/`jwt`/`authorization`/
  `serviceToken` 等身份/凭据字段。
- **鉴权与传输**：官方 `mcp` SDK 2.3.x 的 `token_verifier` + `AuthSettings`；HS256、`iss=kurumistock`、必须带
  `sub/exp/iss`，无 token/错签名/错 issuer/过期一律 401；工具执行时把同一请求的 JWT 原文与服务令牌转发给 Java，
  Java 再校验一次、userId 只从 `sub` 取；跨用户 session 复用被拒（404）。`MCP_PUBLIC_URL`（resource server URL，
  默认按监听地址推导）与 `MCP_ISSUER_URL`（OAuth 前 issuer 占位）只用于受保护资源元数据，不是授权服务端点；
  非 loopback 的 `KURUMI_API_URL` 必须 https，本地开发确需明文时显式 `ALLOW_INSECURE_INTERNAL_HTTP=true`。
  OAuth 与 scope 细化后置（[ADR 0017](../adr/0017-mcp-readonly-adapter.md)）。
- **依赖与错误降级**：新增 `mcp>=2.3,<2.4`（用到了 SDK 内部模块，升级小版本前必须重跑 MCP 用例）；Java 的 4xx/5xx
  与 `KurumiApiError` 转固定错误码的 `isError` 文本（只含错误码和 HTTP 状态），`httpx.HTTPError` 记
  `backend_error`、其余异常记 `internal_error`，日志只写异常类型，不泄露 token/服务令牌/连接串；`CancelledError`
  继续向上传播。
- **测试（P2 退出条件）**：`agent/tests/test_mcp_adapter.py` **92 条全部通过**——无/错/过期 token 401（含初始化后
  合法 session 再带坏凭据调 `tools/call`、Java 0 请求）；`tools/list` 无写工具且与 tools.yaml/契约双向一致、
  `inputSchema` 与契约参数模型逐一相等；10 个工具 × 4 种伪造身份参数被拒且不发 Java 请求；身份只来自 JWT
  （转发头正确、两个用户的响应不串）；Java 4xx/5xx/连接失败/兜底异常都转 `isError` 且不泄露；日志不含 token。
  另做独立进程冒烟：缺配置只报字段名、无 token 401、合法 JWT `initialize`/`tools/list` 正常；用真实 Java 后端
  （评测现场库）验证 `get_account` / `get_positions` / `get_realtime_quote` 三个 `tools/call` 返回真实数据
  （`isError=false`，Java 侧 200）。MCP 是独立进程，不跑完整对话 e2e（RAG 关的 e2e 冒烟 12/12 照常作为全量 CI 一步）。
- **审阅处置**：**1 阻塞 + 6 建议（其中 4 条安全）**，维护者拍板安全项全部修。阻塞：`load_read_tools` 契约一致性
  只做 tools.yaml→契约单向校验 → `e92e7a0` 补反向差集，双向漂移都启动失败；4 条安全：MCP 层参数未统一拒绝
  身份/额外参数（`1f2d8bd`，统一 `extra="forbid"` + 启动身份字段检查 + 10 工具×4 字段参数化）、`tools/call` 只捕获
  `KurumiApiError`（`210a0c5`，兜底固定错误码、只记类型）、`public_url` 硬编码 http/用监听地址且 `rstrip` 会破坏 URL
  （`0c0dae4`，新增 `MCP_PUBLIC_URL`/`MCP_ISSUER_URL` + `urlparse` 校验）、非 loopback 明文 http 会明文转发凭据
  （`af12a3d`，强制 https + 显式放行开关）；其余属实修：SDK 收窄 `mcp>=2.3,<2.4`（`29b65c8`）、补 tools/call
  初始化后鉴权用例（`b10cc15`）、ADR 0017 补充公开地址/明文策略/SDK 版本/身份边界（`e13b782`）。无「不成立的安全项」，
  无安全遗留。
- **实测**（最终 head `e13b782`）：pytest **684 passed**（`test_mcp_adapter.py` 92 条）、`evals check --db` 31 用例、
  tools/list **10 个**（写工具 0、与 tools.yaml read == 契约 `OPERATIONS`、`inputSchema` 逐一相等）；后端
  surefire 14 + failsafe 143 = **157** BUILD SUCCESS；前端 baseline 135/9；行情工具 18；e2e RAG 关 12/12
  （跳过 4，P95 4178 ms、¥0.00）；独立进程真实 Java `tools/call` 冒烟通过。

### 门禁与决策对应

- D1（独立 `rag` schema、Python 迁移）与 D2（检索在 Python 侧）在 A/B 阶段落地，D 阶段补 [ADR 0016](../adr/0016-rag-schema-and-agent-access.md)。
- D3（显式 CLI 入库、不在服务启动时编码）在 T3/T7 落地；发布顺序是迁移 → 帮助文档入库 → 新闻入库。
- D4（阈值按语料分别标定并进配置）在 T4/T7 落地：`RAG_MIN_SCORE_HELP=0.535`、`RAG_MIN_SCORE_NEWS=0.5842`。
- D5（`done.citations = [{id,title,score}]`、编号从 1 开始、越界降级）在 T6 落地。
- D6（MCP 独立进程、只读、JWT + 服务令牌、OAuth 后置）在 T8 落地并补 ADR 0017。
- 与 [ADR 0003](../adr/0003-typed-internal-api-mcp-external-only.md) 的关系：0003 的「MCP 用 OAuth 限制权限」在 P2 由
  [ADR 0017](../adr/0017-mcp-readonly-adapter.md) 按 §2 非目标后置——P2 先用 HS256 JWT + 服务令牌做最小权限，OAuth 与 scope 细化
  另开 ADR；0003 正文不改（已接受的 ADR 不改内容）。
- D7（新闻读 `rss_articles`、经 Java 只读接口、不改 `news` 写入方）在 T7 落地。
- D8（检索指标门禁）在 T4（帮助文档）与 T7（新闻）落地；帮助文档开发集 R@5 ≥ 96.0% / MRR ≥ 0.90 / 拒答 ≥ 80%，
  新闻开发集 41 条（可回答 35 / 拒答 6）在同口径下通过。
- D9 预授权清单内没有超出项；T6/T7/T8 的契约变更（新增新闻只读接口）在 D9「新增或扩展内部只读接口」范围内。

### P2 退出条件

[design.md](design.md) 定义的两个退出条件均已满足：

1. **向量模型定型**：[ADR 0015](../adr/0015-embedding-model-selection.md) 已接受（Qwen3-Embedding-0.6B、1024 维、
   CPU、显式 float32），T1–T5 的实现与 D8 指标门禁通过。
2. **MCP 越权用例全部通过**：T8（[#58](https://github.com/Umiwwei/KurumiStock/pull/58)，验证 head `e13b782`）的
   `agent/tests/test_mcp_adapter.py` **92 条 100% 通过**（无/错/过期 token 401、`tools/list` 无写工具且与 tools.yaml/
   契约双向一致、10 工具×4 种伪造身份参数被拒且不发 Java 请求、合法 session+坏凭据 401、跨用户 session 404、
   Java 错误转 `isError` 不泄露、日志不含 token）；`tools/list` 的 10 个只读工具与内部只读接口一一对应、写工具 0 个；
   独立进程对真实 Java 后端的 `tools/call` 冒烟通过。

本计划额外要求的 B/C/D/E 验收数字已写进 §10、§11 与本节；ADR 0016/0017 已接受；P2 可以关闭，后续进入
P3 记忆与 P4 写操作。

## 13. 上线收口记录（2026-11-02）

验收后复查发现 RAG 与 MCP 只在本地评测里跑过，按维护者决定补三个 PR（明细与审阅处置见 [p2-progress.md](p2-progress.md) 「上线收口」）：

- **#62 新闻发布时间与定时入库**：rag 迁移 V2 给 `rag.chunk` 加可空 `published_at`（D9 之外的表结构变更，维护者在会话里同意）；
  `news_ingest` 写发布时间（无时区按北京时间，所以后端必须跑在 `Asia/Shanghai`：部署栈在 `deploy/app/backend.Dockerfile` 里固定
  `TZ=Asia/Shanghai` 与 `-Duser.timezone=Asia/Shanghai`；不用部署栈时要自己配，否则发布时间整体偏 8 小时）、`--only-changed`、`--prune-older-than-days`、
  取满 `--limit` 且全是新条目时告警可能漏取、`KURUMI_INGEST_EMAIL/PASSWORD` 每次登录换 JWT；Agent 侧新闻时间窗口
  `RAG_NEWS_MAX_AGE_DAYS`（默认 30；`app/rag_retrieval.py` 在检索结果上按 `published_at` 过滤，不改检索 SQL 与评测口径，Java 不参与），资料上下文标「（发布于 …）」。没有改接口契约（不加游标）。
- **#63 部署栈**：`deploy/app/`（docker compose），对外只开 nginx（默认绑 127.0.0.1:8088，TLS 由宿主机反代）；compose 内网
  http 显式 `ALLOW_INSECURE_INTERNAL_HTTP=true`（**只限 compose 私有网络或本机回环**：服务令牌、JWT、入库密码都经它发送，
  跨主机或公网部署禁止打开，改用 https）；定时入库用专用的普通权限账号，密码只放 `deploy/app/.env`（`chmod 600`、不提交，
  代码不打印凭据），见 [部署手册](../../deploy/app/README.md)；数据库账号按 [ADR 0016](../adr/0016-rag-schema-and-agent-access.md) 拆成
  超级用户 postgres（初始化与 rag 迁移）、业务属主 kurumi（后端）、rag 运行账号 kurumi_rag（只能读写 `rag.chunk`）。
- **#64 真实语料重标**：`evals/rag/news/real/`（BBC Business + Hacker News 66 条、93 条标注），`RAG_MIN_SCORE_NEWS`
  0.5842 → 0.5442（D4 同口径：开发集可回答 top1 的 5% 分位）。D8 门禁通过：开发集 R@5 99.2% / MRR 0.992 / 简单负例拦截 7/7。
  近似负例（`hard_negative`）单独报告、不进 D8 拒答门禁（维护者定口径）：它们检索到的正是相关报道，由模型回答时说明资料里没有。

