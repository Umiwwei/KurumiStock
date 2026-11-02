# 0016. RAG 向量存独立 rag schema，Agent 只访问该 schema

- 状态：已接受
- 日期：2026-11-02

## 背景

P2 要存帮助文档和新闻的向量，并让 Agent 在对话里做检索与引用。先要定四件事：向量存在哪、谁负责建表和升级、
Agent 的数据库访问边界、备份与权限怎么划分。P2 计划（[p2-rag-plan.md](../agent/p2-rag-plan.md) §3 D1）已给出默认值，
本 ADR 把它落成正式决策。

已有的边界约定：[ADR 0002](0002-python-agent-service.md) 规定 Agent 是独立的 Python 服务；
[ADR 0003](0003-typed-internal-api-mcp-external-only.md) 规定 Agent 通过 Java 内部类型化 HTTP API 访问业务功能，
接口参数里没有 userId、身份只来自 JWT；[ADR 0007](0007-jooq-codegen-from-flyway-schema.md) 规定 jOOQ 代码在构建时
从一个专用 schema 生成。本决策是「Agent 不直连业务库」的细化，不是例外。

## 决策

- **向量存同一 PostgreSQL 实例里的独立 schema `rag`**，与业务 schema 隔离。`rag.chunk` 存块 ID（主键）、
  source（`docs/help/<文件>.md` 或 `news:<article_id>`）、标题、入库文本、`vector(1024)` 向量和更新时间；
  余弦检索用 HNSW 索引（`vector_cosine_ops`）。1024 维由 [ADR 0015](0015-embedding-model-selection.md) 的
  Qwen3-Embedding-0.6B 决定；pgvector 镜像固定在 `pgvector/pgvector:0.8.7-pg16`（T1 起 `docker-compose.yml`
  与 CI 共 4 处）。
- **Agent 只许访问 `rag` schema**：Agent 进程用 `RAG_DB_URL` 直连同一实例，只对 `rag` schema 做迁移、入库和检索
  （读写向量表），不读、不写任何业务表；业务数据仍然只经 `/internal/agent/v1/*`（ADR 0002/0003）。
- **建表与升级归 Agent 侧**：`agent/db/rag/*.sql` 由 `python -m app.rag.migrate` 应用，版本记录在
  `rag.schema_migration`（按版本号数字顺序、同一版本只执行一次）；**不进 Flyway 主链，Java 不读写向量表**，
  jOOQ 代码生成也不会遇到 `vector` 类型。
- **迁移只做 additive**：只新建 schema/表/列，不改不删业务表；迁移入口按「版本号 → `rag.schema_migration`」幂等（V1 用
  `create ... if not exists`），重复执行结果相同。回滚方式是关闭 `RAG_ENABLED` 或重建 `rag` schema，不影响业务数据。
- **连接串与凭据只走环境变量**：`RAG_DB_URL` 由 `RagSettings` 以 `SecretStr` 读取，不写进日志、提交、PR 或追踪；
  迁移/入库/检索 CLI 在生产与 CI 只读这个环境变量。CLI 的 `--db-url` 参数只用于本机调试（密码会进 shell history
  和 `ps`），不能用于生产或 CI。
- **新闻只经 Java 的只读接口**：新闻元数据（标题/摘要/链接/发布时间）由 Java 新增的
  `GET /internal/agent/v1/news/recent?limit=` 提供（读 `rss_articles`，双鉴权，`limit` 默认 20、上限 100，
  摘要截断到 300 字，只返回标题非空的条目）。Agent 侧把「标题 + 摘要」切成一块，块 ID 与 source 都是
  `news:<article_id>`，按 id 幂等 upsert；Java 不引入 embedding 依赖、不读 `rag`。
- **备份与权限**：`rag` 与业务 schema 在同一实例，共用同一份备份/恢复策略。权限按两个账号区分：
  - **迁移账号**（执行 `python -m app.rag.migrate`）：数据库级 `CONNECT` + `CREATE`（PostgreSQL 的 `CONNECT` /
    `CREATE` 是数据库级权限，不是 schema 级）；`CREATE EXTENSION vector` 需要数据库级权限，由迁移账号或 DBA 执行
    （也可以在受控环境由 DBA 预装 pgvector、预建 `rag` schema）；
  - **运行账号**（Agent 检索/入库）：数据库级 `CONNECT` + `rag` schema 的 `USAGE` + `rag.chunk` 的
    `SELECT`/`INSERT`/`UPDATE`/`DELETE`；不需要 schema 级 `CREATE`，也不要业务 schema 的任何权限，避免误碰业务表。
- **MCP 不接数据库**：对外 MCP 只读适配器是独立进程，只调 Java 内部只读接口，不直连业务库，也不读 `rag`
  （[ADR 0017](0017-mcp-readonly-adapter.md)）。

## 考虑过的其他方案

- **把 rag 表放进 Flyway 主链**：jOOQ codegen 会撞 `vector` 类型（ADR 0007 已预警），而且向量表只有 Agent 读写、
  迁移归属在 Agent 更自然；否决。
- **单独一个 PostgreSQL 实例或第三方向量库**：多一套实例的运维、备份与网络开销，当前语料规模（帮助文档 75 块 +
  新闻几条到几十条）不值得；第三方向量库还会把用户问题发到外部，并新增外部依赖；否决。检索已封装在
  `app/rag/search.py`，将来需要换独立向量库时替换这一层并另写 ADR。
- **Agent 直连业务库**：违反 ADR 0002/0003 的身份与鉴权边界（userId 只能来自 JWT、业务规则在 Java），
  也会绕开 jOOQ 的访问路径；否决。
- **把向量放进业务表或业务库的 JSON 列**：会把 Agent 的读写和迁移耦合进业务 schema，jOOQ codegen、Flyway 主链
  和业务备份都要跟着变；否决。

## 后果

- 运维要区分两套迁移归属：业务 schema 走 Flyway（Java 启动/构建时），`rag` schema 走 `python -m app.rag.migrate`
  （显式 CLI，发布时执行）。发布顺序是先迁移、再入库（帮助文档 `app.rag.ingest`、新闻 `app.rag.news_ingest`），
  服务启动时不迁移、不编码（D3）。
- 配置上新增 `RAG_ENABLED`（默认关闭）、`RAG_DB_URL`、`RAG_TOP_K`、`RAG_MIN_SCORE_HELP`、`RAG_MIN_SCORE_NEWS`、
  `RAG_EMBEDDING_MODEL`/`RAG_EMBEDDING_DIM`；关闭时对话行为与 P1 完全一致。
- 权限上区分迁移账号（数据库级 `CONNECT`/`CREATE`，用于建扩展、schema 和迁移）与运行账号（只对 `rag` schema 和
  `rag.chunk` 有读写）；`AGENT_SERVICE_TOKEN` + 用户 JWT 的接口边界不变。
- jOOQ codegen 不受 `vector` 类型影响：`mvnw verify`（含 jOOQ codegen）通过，`OpenApiSpecIT` 验证 OpenAPI 契约。
- 备份恢复时 `rag` 与业务数据在同一份备份里；语料变更后要重跑入库，并按
  [p2-rag-plan.md](../agent/p2-rag-plan.md) D4/D8 的口径复核标定阈值与检索指标。新闻阈值目前由 24 条 fixture 语料
  标定（`RAG_MIN_SCORE_NEWS=0.5842`），真实 RSS 语料上线前要按同一口径重新标定。
- 本决策只约束 P2 的向量存储；将来换独立向量库、或把检索挪到 Java 侧，需要新的 ADR 并替换 `app/rag/search.py`
  后面的实现。
