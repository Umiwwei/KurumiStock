# 开发指南

当前 Agent 的身份、状态迁移、独立检索和发布命令见[运行指南](agent/runtime-operations.md)。登录签名密钥只给 Java；不要把旧的共用 JWT_SECRET 启动方式用于 Agent/MCP。

## 环境

| 工具 | 版本 | 用途 |
|---|---|---|
| JDK | 21 | 后端 |
| Docker | 任意较新版本 | 本地 PostgreSQL、集成测试（Testcontainers）、Langfuse |
| Node.js | 22 | 前端 |
| Python + [uv](https://docs.astral.sh/uv/) | 3.12+ | Agent 服务和评测框架；`tools/marketdata` 的转换脚本只要 Python 3.10+，不用 uv |

本地开发用的 PostgreSQL 由 [docker-compose.yml](../docker-compose.yml) 起，镜像 `pgvector/pgvector:0.8.7-pg16`
（pgvector 0.8.7 + 官方 `postgres:16`，见 [pgvector](https://github.com/pgvector/pgvector)）。数据目录和连接方式
和原来的 `postgres:16-alpine` 一样（同为 PostgreSQL 16），已有数据卷可以直接沿用：第一次用新镜像启动时，
容器会把数据目录的属主改成镜像里的 `postgres` 用户，数据本身不动。

不想装 Docker 的话，也可以用本机 PostgreSQL 16，建库 `kurumi`、账号 `kurumi/kurumi`；要跑 RAG 时再按
[启用 pgvector](#启用-pgvector) 给这个库装扩展。

## 启动

```bash
docker compose up -d                  # PostgreSQL（带 pgvector 扩展）
./mvnw spring-boot:run                # 后端 http://localhost:8080，dev profile 自动建表并装入演示数据
cd frontend && npm ci && npm run dev  # 前端 http://localhost:5173
```

要用智能助手「小祥」，再按 [agent/README.md](../agent/README.md#agent-服务) 启动 Agent 服务（:8000，需要 `OPENCODE_API_KEY` 或 `DEEPSEEK_API_KEY`）。

演示账号：`demo@kurumi.local / demo123`（普通用户），`admin@kurumi.local / admin123`（管理员）。

## 启用 pgvector

镜像自带 `vector` 扩展文件，但扩展要按库启用，所以第一次起库后手动执行一次（幂等，可重复执行）。不依赖宿主机
`psql`、也不受端口映射影响的做法是直接在容器里执行：

```bash
docker compose exec postgres psql -U kurumi -d kurumi -c "create extension if not exists vector"
docker compose exec postgres psql -U kurumi -d kurumi -c "select extversion from pg_extension where extname='vector'"
```

宿主机装了 `psql`、或者要连别的库时，也可以用连接串（改了端口映射/库名请替换成实际的）：

```bash
psql "postgresql://kurumi:kurumi@localhost:5432/kurumi" -c "create extension if not exists vector"
psql "postgresql://kurumi:kurumi@localhost:5432/kurumi" -c "select extversion from pg_extension where extname='vector'"
```

- Docker Compose 里 `kurumi` 是超级用户，能直接建扩展；扩展状态记在库里，换一个数据库（比如 `kurumi_test`）要再执行一次。
- 镜像固定为 `pgvector/pgvector:0.8.7-pg16`（pgvector 0.8.7）。升级 pgvector 时，`docker-compose.yml` 和 `.github/workflows/ci.yml` 里共 4 处镜像（compose 1 处 + CI 三个 job 各 1 处）要一起改，改完重跑本节的 `select extversion` 确认。
- P2 的 `rag` schema 和向量表由 Agent 侧迁移入口建，迁移里也写了 `create extension if not exists vector`；这里手动执行是为了本地调试和确认镜像可用。
- 后端和 jOOQ 代码生成不需要这个扩展，Flyway 主链里也没有它，所以换不换镜像不影响 `./mvnw verify`。
- 不想用 Docker：给本机 PostgreSQL 16 装 pgvector（`brew install pgvector`），再对目标库执行同样的 `create extension if not exists vector`。装完用 `pg_config --sharedir` 确认 `vector` 扩展文件落在实际运行的 PostgreSQL 16 的 `extension/` 目录（`brew` 可能装到别的版本）；版本不一致时按实际运行的版本安装或重编译 pgvector。

## 环境变量

| 变量 | 说明 | 默认值 |
|---|---|---|
| `DB_URL` / `DB_USERNAME` / `DB_PASSWORD` | 数据库连接 | `localhost:5432/kurumi`，kurumi / kurumi |
| `JWT_SECRET` | 令牌签名密钥，至少 32 字节；非 dev 环境必填 | dev 下有一个不安全的固定值 |
| `CORS_ALLOWED_ORIGINS` | 允许跨域的前端地址，逗号分隔 | `http://localhost:5173` |
| `AGENT_SERVICE_TOKEN` | Agent 内部接口的服务令牌，至少 32 字节；Agent 服务配同一个值。不配时内部接口拒绝所有请求 | dev 下有一个不安全的固定值 |
| `SPRING_PROFILES_ACTIVE` | 设成 dev 以外的值时，不装演示数据、不开放 OpenAPI | `dev` |
| `MARKETDATA_ZONE` | 行情读接口把 UTC 时间换算成本地时间（不带时区）用的时区 | `Asia/Shanghai` |
| `TRADING_QUOTE_MAX_AGE` | 报价超过多久算过期（过期后市价单 409、挂单不撮合）。`0s` 不检查；接上持续行情后再打开，见 [ADR 0025](adr/0025-funds-freeze-ledger-quote-freshness.md) | `0s` |
| `SCHEDULING_ENABLED` | 是否运行定时任务（挂单撮合每 10 秒、资金对账每 5 分钟、RSS 抓取每 10 分钟、Outbox 发布器）。测试里固定关闭 | `true` |
| `MARKETDATA_REPLAY_MODE` | 回放写哪里：`write` 直接写库，`publish` 只发 Kafka | `write` |
| `MESSAGING_EVENTS_ENABLED` | 业务事件是否写 `outbox_event` 并分发；不开 RocketMQ 时默认进程内消费 | `true` |
| `KAFKA_ENABLED` / `KAFKA_BOOTSTRAP_SERVERS` | 行情 Kafka 总开关与 broker 地址 | `false` / `localhost:9092` |
| `KAFKA_QUOTE_CONSUMER_ENABLED` / `KAFKA_QUOTE_CONSUMER_GROUP` | 独立报价消费组开关/身份；固定单实例推送，不能与写库组同名 | `true` / `kurumi-market-quotes` |
| `KAFKA_PRODUCER_ENABLED` / `KAFKA_CONSUMER_ENABLED` | 本实例只发 / 只收（两个都 `true` 时同进程收发，只用于学习演示） | `true` / `true` |
| `ROCKETMQ_ENABLED` / `ROCKETMQ_NAME_SERVER` | 业务事件 RocketMQ 总开关与 namesrv 地址 | `false` / `localhost:9876` |
| `ROCKETMQ_CONSUMER_ENABLED` | 本实例是否启动通知消费者 | `true` |
| `MANAGEMENT_SERVER_PORT` | 健康探针端口，绑定 `127.0.0.1`；本地需要时设置为独立端口，例如 `8081`。多套服务并行运行时各用一个端口 | `-1`（关闭监听），部署 Compose 设为 `8081` |

开启管理端口后，`GET /actuator/health/readiness` 在应用完成启动且数据库可连接时返回 HTTP 200，
数据库连接失败或应用停止接收请求时返回 503。`GET /actuator/health/liveness` 反映应用存活状态。
两者都只返回 `status` 字段。Flyway 启动迁移失败会阻止应用完成启动，就绪探针不会成功。
接口位于独立管理端口，业务 OpenAPI 契约由原有分组生成。

## 交易与定时任务

- 市价单按服务端最新价立即成交，请求里不带价格；没有行情返回 409，余额或持仓不足返回 422。
- 限价单写入 `pending_orders`，由撮合任务按最新价成交；没有行情时一直挂着。
- 价格来源见 [ADR 0009](adr/0009-server-side-pricing-from-latest-quote.md)：只读 `latest_quote`，演示股票的价格由 `db/gen_demo_data.py` 写进这张表。
- 测试不跑定时任务，需要撮合时直接调用 `PendingOrderService.executePendingOrders()`。

## 行情回放

后端可以在启动时把一个逐笔文件回放进 `market_tick`，用来产生和真实市场同样数据量、同样频率的行情（[ADR 0008](adr/0008-market-data-replay-and-tick-store.md)）。默认关闭。文件格式见 [database.md](database.md#行情tick)；仓库里不放数据文件。

```bash
./mvnw spring-boot:run -Dspring-boot.run.arguments="--app.marketdata.replay.enabled=true --app.marketdata.replay.file=/data/ticks-2026-10-27.csv.gz --app.marketdata.replay.speed=1"
```

| 配置 | 说明 | 默认值 |
|---|---|---|
| `app.marketdata.replay.enabled` | 是否回放 | `false` |
| `app.marketdata.replay.file` | 规范化逐笔文件，`.csv` 或 `.csv.gz` | 无，开启时必填 |
| `app.marketdata.replay.speed` | 倍速。大于 0 时时间平移到「现在」，按原始节奏（乘以倍速）播放；`0` 表示不等待、保留原始时间，用于导入历史数据或测吞吐 | `1.0` |
| `app.marketdata.replay.mode` | `write` 直接批量写库；`publish` 只发到 Kafka 的 `market.tick.v1`，需要同时打开 `app.messaging.kafka.enabled`（[ADR 0021](adr/0021-kafka-and-rocketmq.md)） | `write` |
| `app.marketdata.replay.loop` | 播完从头再来，每轮时间顺延 | `false` |
| `app.marketdata.ingest.batch-size` | 每批最多写多少笔 | `5000` |
| `app.marketdata.ingest.flush-interval` | 一批最多攒多久 | `200ms` |
| `app.marketdata.ingest.queue-capacity` | 读写之间的队列长度，满了读取端会等待 | `100000` |
| `app.marketdata.ingest.retention-days` | 除今天外保留几天的分区；`0` 表示不删除。用 `speed=0` 导入很早以前的数据时要设成 `0`，否则会被定时任务删掉 | `7` |
| `app.marketdata.ingest.maintenance-interval` | 分区维护间隔 | `1h` |
| `app.marketdata.ingest.stats-interval` | 吞吐日志间隔 | `10s` |

运行时每隔 `stats-interval` 打一条日志：已读、已写（新增和重复）、每秒笔数、队列长度、落后于计划的时间、失败次数。队列一直是满的，说明数据库写入跟不上。数据库断开时写入线程会退避重试，恢复后接着写；同一批数据重复写也只入库一次。

### 准备回放数据

`tools/marketdata/convert.py` 把厂商数据转换成规范化格式，只依赖标准库。多个文件（比如每只股票一个）会按时间合并成一个：

```bash
# Binance 现货逐笔：data.binance.vision 上的 data/spot/daily/trades/<SYMBOL>/ 下载 zip，不用解压
python3 tools/marketdata/convert.py binance-trades BTCUSDT-trades-2026-10-27.zip ETHUSDT-trades-2026-10-27.zip -o ticks.csv.gz

# Databento trades：下载时选 CSV 编码并打开 map_symbols（文件里要有 symbol 列）；
# 已经下载成 DBN 的，可以用官方 Python 客户端转成 CSV，例如 DBNStore.from_file(...).to_csv(..., map_symbols=True)
python3 tools/marketdata/convert.py databento-trades trades.csv -o ticks.csv.gz

# 看数据特征：笔数、symbol 数、时间跨度、每秒笔数的 p50/p99/最高、最活跃的 symbol
python3 tools/marketdata/convert.py describe ticks.csv.gz
```

- Binance 的 `is_buyer_maker=true` 表示卖方主动，转成 `side=S`；2025 年起的文件时间是微秒，之前是毫秒，脚本按数量级自动区分。
- Databento 默认用 `ts_recv`（文件按它排序）；`--ts event` 改用交易所时间，但可能乱序，乱序时脚本会报错。`seq` 取 `publisher_id << 32 | sequence`，避免不同交易所的序号相撞。没有价格（`INT64_MAX`）或数量为 0 的记录会跳过，并在最后说明跳过了多少条。
- 输入必须各自按时间排好序，否则报错并给出位置。转换速度约每秒 5 万行，Databento 全市场一天的数据要转十几分钟。

参考数字：本机 PostgreSQL 16，`speed=0` 回放 200 万笔合成数据（500 只股票），写入稳定在每秒约 5 万笔（加上 K 线聚合后约 3.5 万～4.5 万笔，见 ADR 0010）；`speed=1` 时从成交时间到入库的 p99 延迟约 0.23 秒，主要来自 `flush-interval`。

### Agent 服务

`agent/` 下的 Python 服务读这些变量，启动方法见 [agent/README.md](../agent/README.md#agent-服务)。

| 变量 | 说明 | 默认值 |
|---|---|---|
| `KURUMI_API_URL` | Java 后端地址，Agent 调它的 `/internal/agent/v1/*` | `http://localhost:8080` |
| `KURUMI_API_TIMEOUT_S` | 调 Java 内部接口的超时（秒） | `10` |
| `AGENT_SERVICE_TOKEN` | 和后端配同一个值，至少 32 字节 | 必填 |
| `AGENT_DB_URL` | 独立交互状态库运行身份；先用迁移身份建表 | 必填 |
| `AGENT_RELEASE_PROFILE` | `production` / `candidate-go` / `smoke`；专项开发用 `development` | 部署为 `production` |
| `RETRIEVAL_URL` / `RETRIEVAL_SERVICE_TOKEN` | 独立检索地址与至少 32 字节的服务令牌 | RAG 开启时必填 |
| `JWT_ISSUER` | JWT 的签发者，和后端 `TokenService` 一致 | `kurumistock` |
| `OPENCODE_API_KEY` | 主供应商 OpenCode Go 的 Key，只放在 Agent 服务的环境变量里。和 `DEEPSEEK_API_KEY` 至少配一个，只配一个就只用那一个 | 不走 Go |
| `OPENCODE_BASE_URL` / `OPENCODE_MODEL` | Go 的接口地址和模型 ID | `https://opencode.ai/inference/go/openai/v1` / `deepseek-v4.1-flash` |
| `DEEPSEEK_API_KEY` | 兜底供应商 DeepSeek 官方的 Key | 不走兜底 |
| `MODEL_BASE_URL` / `MODEL_NAME` | 兜底的接口地址和模型 ID | `https://api.deepseek.com` / `deepseek-flash` |
| `MODEL_SESSION_ID` | 发给 Go 的 `x-opencode-session`，评测填运行 ID（`e2e.sh` 自动生成） | 对话用会话 ID 的摘要 |
| `AGENT_REPORT_PROVIDER_USAGE` | `done.usage` 带上按供应商分开的用量，只给评测打开 | `false` |
| `LOG_FORMAT` | 日志格式，`text` 或 `json`。compose 部署用 `json` | `text` |
| `LOG_LEVEL` | Agent 自己代码的日志级别（`DEBUG` / `INFO` / `WARNING` / `ERROR`）；第三方库固定只输出 WARNING 以上 | `INFO` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | OTel Collector 的 OTLP/HTTP 基础地址，配了才采集，优先于 Langfuse | 不采集 |
| `AGENT_TRACE_CONTENT` | span 里是否带模型输入输出和工具参数（已脱敏） | `true` |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_HOST` | 链路追踪，三项都配了才启用 | 不启用 |
| `CORS_ALLOWED_ORIGINS` | 允许直接调对话接口的前端地址，逗号分隔 | `http://localhost:5173` |
| `AGENT_MONTHLY_BUDGET_CNY` | 全站每月预算（元），日限额 = 月预算 ÷ 当月天数 | `100` |
| `MODEL_PRICE_INPUT_CNY` / `MODEL_PRICE_CACHED_INPUT_CNY` / `MODEL_PRICE_OUTPUT_CNY` | DeepSeek 官方的单价（元 / 百万 token），用来估算花费，OpenCode Go 不计。默认值是 `deepseek-flash` 的高峰价，宁可早停 | `2` / `0.04` / `8` |
| `AGENT_STATE_DIR` | 需要跨重启保留的状态（预算记录 `budget.json`）放在这里 | `.agent-state` |
| `AGENT_MAX_TOOL_CALLS` | 一轮/单任务最多工具调用次数 | `8` |
| `AGENT_MODEL_MAX_TOKENS` | 单次模型响应的输出 token 上限 | `4096` |
| `AGENT_TASK_MAX_OUTPUT_TOKENS` | 一轮/单任务输出 token 合计上限（含自动续写）；不设表示跟随 `AGENT_MODEL_MAX_TOKENS`（默认 4096，保持 P1 行为，等于不续写）；设置得比单次响应大时，`finish_reason=length` 的纯文本回答会自动续写，最多 16 轮，续写段没有新内容或空返回时提前以 `output_limit` 收尾 | 不设（跟随单次响应） |
| `AGENT_TASK_MAX_TOKENS` | 一轮/单任务输入 + 输出 token 合计上限；不设表示不限（M2 任务接口按任务配置） | 不设 |
| `AGENT_TASK_WALL_CLOCK_S` | 一轮/单任务墙钟上限（秒）；不设表示不限，超时以 SSE error `task_timeout` 结束 | 不设 |
| `AGENT_TASKS_ENABLED` | M2 任务接口总开关（灰度）；关闭时所有 `/v1/tasks*` 返回 404 `tasks_disabled` | `false` |
| `AGENT_RECOVERY_ENABLED` | 重启后自动恢复满足条件的 `/v1/tasks` 任务（ADR 0029 F2）。关闭后任务不做 checkpoint，重启时未完成的任务标 `interrupted`（紧急回退用） | `true` |
| `AGENT_TASK_CONCURRENCY` | 同时执行的后台任务 worker 数（超出的任务排队，状态 `queued`） | `4` |
| `AGENT_TASK_MAX_PER_USER` | 每个用户同时 queued/running 的任务上限 | `2` |
| `AGENT_TASK_RETENTION_S` | 终态任务在内存里保留多久（秒），过期后在下一次 create/get/list 时清理 | `3600` |
| `AGENT_TASK_EVENT_MAX` | 每个任务最多保留多少条事件（超了丢最老的，seq 不回退） | `5000` |
| `AGENT_HEARTBEAT_S` | 任务事件 SSE 的空闲心跳间隔（秒），发 `: ping` 注释行 | `15` |
| `AGENT_TASK_SSE_MAX_PER_USER` | 每用户同时打开的任务事件 SSE 连接上限 | `5` |
| `AGENT_TOOL_RESULT_MAX_CHARS` | 单次工具结果交给模型前的字符上限；不设表示不限制（默认保持 P1 行为），下限 512（低于则启动失败，太小基本只剩压缩元数据）。超限时按字段做有界投影：保留对象键、列表只留前若干条并记录省略条数、截短过长文本，附加 `_compacted` 元数据和重新调用提示，不会硬截断 JSON | 不设 |
| `AGENT_DAILY_TOKENS_USER` / `AGENT_DAILY_TOKENS_ADMIN` | 每用户每日 token 额度（输入 + 输出，北京时间自然日）。持久化在 `agent_runtime.usage_daily`，重启不清零；每次模型调用前预留、调用后结算（[runtime-operations.md](agent/runtime-operations.md#用户日额度)） | `200000` / `1000000` |
| `AGENT_REQUESTS_PER_MINUTE` | 每用户每分钟请求数 | `10` |
| `PROMPT_OVERRIDE_<名称>` | 紧急回滚提示词版本，例如 `PROMPT_OVERRIDE_SYSTEM=1` | 用 `registry.yaml` 的版本 |
| `MEMORY_ENABLED` | 打开长期记忆（P3）：每轮开始前注入本人记忆，`done` 之后后台抽取并保存。关闭时不调记忆接口、提示词不变 | `false` |
| `MEMORY_EXTRACT_TIMEOUT_S` | 一轮记忆抽取（读记忆、调模型、写入）的超时（秒）；下一轮开始前、清空会话前最多等上一轮抽取这么久 | `15` |
| `RAG_ENABLED` | 打开 RAG 检索与引用（P2）；打开时必须配 `RAG_DB_URL` | `false` |
| `RAG_DB_URL` | 向量库连接串（同一 PostgreSQL 实例的 `rag` schema）；只从环境变量读，生产/CI 不写进命令 | 打开时必填 |
| `RAG_TOP_K` | 每轮检索返回条数（帮助与新闻两路合并后截断） | `5` |
| `RAG_MIN_SCORE_HELP` | 帮助文档拒答阈值（余弦相似度，T4 用 232 条标注集标定） | `0.535` |
| `RAG_MIN_SCORE_NEWS` | 新闻拒答阈值（余弦相似度；上线收口用真实 RSS 快照 66 条 + 85 条标注标定，`evals/rag/news/real/`；RSS 源或语料规模变化时重标） | `0.5442` |
| `RAG_NEWS_MAX_AGE_DAYS` | 新闻时间窗口（天）：服务只用发布时间在最近 N 天内的新闻，`0` 不限；没有发布时间的新闻（rag 迁移 V2 前入库、未回填）在窗口打开时不参与检索。窗口在检索结果上过滤（每路 4×k 过取），依赖定时 `news_ingest --prune-older-than-days`（≥ 窗口天数）清掉过期新闻，否则过期新闻会占掉候选 | `30` |
| `RAG_EMBEDDING_MODEL` / `RAG_EMBEDDING_DIM` | 向量模型与维度（[ADR 0015](adr/0015-embedding-model-selection.md)；改维度要同步改 `agent/db/rag` 列宽） | `Qwen/Qwen3-Embedding-0.6B` / `1024` |

## RAG 与新闻（P2）

RAG（检索增强）默认关闭。打开前先准备好带 pgvector 的 PostgreSQL：`docker compose up -d` 起的库已带 pgvector
（镜像 `pgvector/pgvector:0.8.7-pg16`，扩展启用见上文「启用 pgvector」；本机 PostgreSQL 没装扩展时另起一个
pgvector 容器，把 `RAG_DB_URL` 指过去），`rag` 迁移里也会 `create extension if not exists vector`。再准备向量模型缓存：
torch / sentence-transformers 在可选依赖 `rag` extra 里，
首次运行会下载 Qwen3-Embedding-0.6B，建议用 `HF_HOME` 指向已有缓存目录（模型缓存不要提交进仓库）。

```bash
cd agent
uv sync --locked --extra rag
export RAG_DB_URL="${RAG_DB_URL:?}"   # 只放环境变量，不要写进命令、脚本或文档
export HF_HOME="${HF_HOME:-}"         # 可选：模型缓存目录

uv run --extra rag python -m app.rag.migrate                    # 建 rag schema/表（幂等，不进 Flyway）
uv run --extra rag python -m app.rag.ingest                     # 帮助文档 78 块入库（幂等）
uv run --extra rag python -m app.rag.news_ingest --fixture evals/rag/news/corpus.yaml   # 新闻 fixture
uv run --extra rag python -m app.rag.search "怎么下市价单"       # 检索冒烟
uv run --extra rag python -m evals.rag --db                     # 帮助文档 D8 门禁
```

- 新闻生产入库：`app.rag.news_ingest --api` 会调 Java 内部只读接口 `list_recent_news`（读 `rss_articles`），
  需要 `KURUMI_API_URL`、`AGENT_SERVICE_TOKEN`，以及用户身份二选一：`KURUMI_USER_JWT`，或
  `KURUMI_INGEST_EMAIL` + `KURUMI_INGEST_PASSWORD`（每次运行先 `POST /login` 换 JWT，定时任务用这组，免得维护
  12 小时就过期的令牌）；缺哪个报哪个，不打印值。`KURUMI_API_URL` 指向非本机地址时必须 https（服务令牌、JWT、
  登录密码都经它发送，与 MCP 适配器同一规则）；同一私有网络（如 compose 内网）里确需明文 http 时显式设置
  `ALLOW_INSECURE_INTERNAL_HTTP=true`。登录用专用的普通权限账号，密码只放受限权限的 env 文件或 secret store。
- 定时入库（上线口径）：每 10 分钟跑一次
  `news_ingest --api --limit 100 --only-changed --prune-older-than-days 30`——`--only-changed` 跳过正文与发布时间
  都没变的新闻（不重新编码），`--prune-older-than-days` 删掉发布时间早于 N 天前的新闻行（只删 `news:*`）。
  接口没有游标，取满 100 条且没有一条是库里已有的会打印「可能漏取」警告（退出码仍是 0），出现时缩短间隔。
  只清理不入库：`news_ingest --prune-older-than-days 30`（不加载模型）。
  `--only-changed` 只比较正文与发布时间、不记录生成向量的模型：**换 `RAG_EMBEDDING_MODEL` 后必须跑一次不带
  `--only-changed` 的全量新闻入库**（帮助文档 `app.rag.ingest --rebuild`），否则新旧模型的向量混在一起比较。
- rag 迁移 V2 给 `rag.chunk` 加了可空的 `published_at`（新闻发布时间，无时区的时间按北京时间解释）；
  升级后重跑一次新闻入库回填，否则旧新闻在 `RAG_NEWS_MAX_AGE_DAYS` 窗口打开时不参与检索。
- 没有发布时间的新闻行在窗口打开时不参与检索，`--prune-older-than-days` 也不删它（不知道多旧）。正常不会出现：
  Java 的 RSS 抓取（`RssFetchService`）在条目没有 `pubDate` 时用抓取时间填 `rss_articles.publish_date`，所以
  `--api` 入库的新闻都有发布时间；只有 V2 之前入库、还没回填的行是 null，重跑一次入库即可。确需清理时手动
  `delete from rag.chunk where id like 'news:%' and published_at is null`。
- `rss_articles.publish_date` 是不带时区的 `timestamp`，Java 按**系统默认时区**写入、Agent 按北京时间解释：
  后端进程必须跑在 `Asia/Shanghai` 时区（容器里设 `TZ=Asia/Shanghai`），否则发布时间会差 8 小时。
- RAG 打开后服务启动方式不变（`uv run uvicorn --factory app.main:create_app --port 8000`），但要带
  `RAG_ENABLED=true` 和 `RAG_DB_URL`；服务启动不迁移、不编码，发布顺序是先迁移、再入库。
- 入库/检索延迟对机器负载敏感（`docs/agent/p2-rag-plan.md` §10/§11 的两轮测量），部署前在目标机复测。
- 部署到服务器：[deploy/app/README.md](../deploy/app/README.md)（docker compose，RAG 打开、定时新闻入库、MCP 可选）。

本地验证 Agent 全套（RAG 相关需要带 pgvector 的库；连接串只从环境变量取）：

```bash
cd agent
uv run ruff check .
EVAL_DB_URL="${EVAL_DB_URL:?}" uv run pytest -q
EVAL_DB_URL="${EVAL_DB_URL:?}" uv run python -m evals check --db
```

## MCP 只读适配器（P2）

MCP 适配器是独立进程，只读，工具与 Java 内部只读接口一一对应（见 [ADR 0017](adr/0017-mcp-readonly-adapter.md)）。
它不接 Agent 服务的启动流程，也不需要 RAG/模型配置，但**生产要求 `KURUMI_API_URL` 走 https**（用户 JWT 和服务令牌
都会经它转发）；本地开发要用非 loopback 明文 http 时显式设 `ALLOW_INSECURE_INTERNAL_HTTP=true`。

```bash
cd agent
uv sync --locked
export AGENT_SERVICE_TOKEN="${AGENT_SERVICE_TOKEN:?}" KURUMI_API_URL="${KURUMI_API_URL:?}"
unset JWT_SECRET AGENT_DELEGATION_PRIVATE_KEY_BASE64 AGENT_DELEGATION_PRIVATE_KEY_FILE
uv run python -m mcp_server        # 默认 127.0.0.1:19000，可用 MCP_HOST / MCP_PORT 改
```

| 变量 | 说明 | 默认值 |
|---|---|---|
| `AGENT_SERVICE_TOKEN` | 与 Java 服务令牌一致，至少 32 字节；RSA 公钥自动从 Java JWKS 获取 | 必填 |
| `KURUMI_API_URL` | Java 后端地址；非 loopback 必须 https | 必填 |
| `JWT_ISSUER` | JWT 签发者 | `kurumistock` |
| `KURUMI_API_TIMEOUT_S` | 调 Java 内部接口超时（秒） | `10` |
| `MCP_HOST` / `MCP_PORT` | 监听地址，默认只听本机 | `127.0.0.1` / `19000` |
| `MCP_PUBLIC_URL` / `MCP_ISSUER_URL` | OAuth 前 resource server / issuer 占位；反代或 TLS 部署要显式配外部 https 地址，不是授权服务端点 | 按监听地址推导 / 同 public URL |
| `ALLOW_INSECURE_INTERNAL_HTTP` | 仅本地开发放行非 loopback 明文 http | `false` |

- 缺配置或配置非法时启动失败，只报字段名、不回显值；工具与契约双向漂移、参数里出现身份字段也会启动失败。
- 验证：`uv run pytest tests/test_mcp_adapter.py`（92 条只读与越权用例必须 100% 通过；升级 `mcp` SDK 前要重跑）；
  安全要求见 [security.md](security.md#mcp-只读适配器)。

## 消息队列（可选）

行情 Tick 可走 Kafka；交易事件默认 Outbox + 进程内消费者，显式打开 RocketMQ 后切换为原两个消费组（[ADR 0026](adr/0026-default-outbox-in-process-consumers.md)）。两套 broker 客户端默认关闭；下面是可选的消息队列验证步骤。

### 起中间件

```bash
docker compose --profile messaging up -d          # Kafka 127.0.0.1:9092、RocketMQ namesrv 127.0.0.1:9876 / broker 10911
docker compose --profile messaging ps             # 看状态
```

单节点只用于本地验证，没有高可用；RocketMQ 的 store 不挂卷（镜像里没有该目录，挂空卷会变成 root 所有导致 broker 起不来），`docker compose down` 后消息数据丢弃。Kafka 的 topic 数据放在 `kurumi_kafka_data` 卷里。

### 行情 Tick：Kafka

回放可以直接写库（默认），也可以只发 Kafka、由另一个实例消费写库。两个进程分别用同一个 jar 起：

```bash
# 终端 1：写库实例（Web + 消费）
./mvnw spring-boot:run -Dspring-boot.run.arguments="--app.messaging.kafka.enabled=true --app.messaging.kafka.consumer-enabled=true --app.messaging.kafka.producer-enabled=false"

# 终端 2：发布实例（用另一个端口，不跑定时任务，只回放并发布；回放播完进程会空闲，Ctrl+C 结束）
./mvnw spring-boot:run -Dspring-boot.run.arguments="--server.port=18081 --app.scheduling.enabled=false --app.messaging.kafka.enabled=true --app.messaging.kafka.producer-enabled=true --app.messaging.kafka.consumer-enabled=false --app.marketdata.replay.enabled=true --app.marketdata.replay.mode=publish --app.marketdata.replay.file=/data/ticks-2026-10-27.csv.gz --app.marketdata.replay.speed=1"
```

发布实例必须占一个端口（不能用 `--spring.main.web-application-type=none`：`SecurityConfig` 依赖 Web 安全链，非 Web 模式起不来）。

验证：写库实例的日志里出现消费统计，`market_tick`、`latest_quote`、K 线照常更新（和直写模式结果一致）。

```bash
psql "postgresql://kurumi:kurumi@localhost:5432/kurumi" -c "select count(*), max(ts) from biz.market_tick"
```

单进程同时收发（`producer-enabled` 和 `consumer-enabled` 都打开 + `mode=publish`）只是学习演示：发布和消费在同一个 JVM 里，没有解耦收益，见 ADR 0021。

| 配置 | 说明 | 默认值 |
|---|---|---|
| `app.messaging.kafka.enabled` | 总开关；关闭时不创建任何 Kafka bean | `false` |
| `app.messaging.kafka.bootstrap-servers` | broker 地址 | `localhost:9092` |
| `app.messaging.kafka.topic` | 行情 topic，消息以 `symbol` 为 key | `market.tick.v1` |
| `app.messaging.kafka.consumer-group` | 写库消费组 | `kurumi-market-writer` |
| `app.messaging.kafka.max-poll-records` | 一次 poll 最多多少条，一批写一个事务 | `5000` |
| `app.messaging.kafka.send-timeout` | 一笔发送的等待上界；同一个值也会设成生产者的 `max.block.ms`（默认 60 秒，比它长，会盖掉这个上界） | `30s` |
| `app.messaging.kafka.dead-letter-enabled` | 解析不了的消息是否转发到死信 topic；关掉就回到「记日志后跳过」 | `true` |
| `app.messaging.kafka.dead-letter-topic` | 死信 topic，**不自动创建**，跑之前先建（见下）；写库实例启动时会查一次，broker 明确说没有就启动失败，连不上只告警 | `market.tick.v1.dlq` |

消费语义：先写库、事务提交成功后才提交 offset；重复投递由 `market_tick` 主键和 K 线合并逻辑去重。消费并发固定为 1（K 线写入要求单写入者，[ADR 0010](adr/0010-incremental-bars-in-tick-write.md)）。写库失败只是不 ack、整批重投，**不会**被当成毒丸。

解析不了的消息（毒丸）不再静默丢弃（[ADR 0023](adr/0023-mq-closed-loop.md)）：消费者把它原样（key 和字符串 payload 都不加工）转发到死信 topic，并带上定位用的 header `x-original-topic`、`x-original-partition`、`x-original-offset`、`x-error-class`、`x-error-message`、`x-failed-at`（ISO-8601），原记录有 `traceparent` 就一并带上。**broker 确认后才提交这一批的 offset**；顺序是先写库、再转发死信、最后 ack，所以数据库故障期间的重投不会碰死信；只有死信本身转发失败时整批不 ack、由监听容器重投——宁可重复也不丢，代价是这次重投时已经转发过的毒丸会在死信里再出现一次（死信不去重，需要回放时按 header 里的 offset 从原 topic 取）。

```bash
# 死信 topic 不自动创建：Kafka 客户端不负责运维，先手工建
docker compose exec kafka kafka-topics.sh --bootstrap-server localhost:9092 \
  --create --topic market.tick.v1.dlq --partitions 1 --replication-factor 1

# 看死信：print.headers=true 才能看到原始 topic/partition/offset
docker compose exec kafka kafka-console-consumer.sh --bootstrap-server localhost:9092 \
  --topic market.tick.v1.dlq --from-beginning --property print.headers=true --property print.key=true
```

消费积压看日志里的批大小、写入条数和死信条数，或者 `kafka-consumer-groups.sh`。两个死信口径别弄混：指标 `messaging.kafka.dead_letter.published` 计的是**转发尝试**（重投时同一条毒丸会再记一次），消费者日志里那句「转发死信」和周期统计里的「死信」计的是**已提交批次里的毒丸条数**——写库失败整批重投时，指标会大于后者。

### 业务事件：默认 Outbox + 进程内消费者，可切换 RocketMQ

默认启动无需任何 broker，`MESSAGING_EVENTS_ENABLED=true`（默认值）、`ROCKETMQ_ENABLED=false`。
发布器每秒从 Outbox 认领事件，用原通知/统计处理器落库；`app.scheduling.enabled=false` 时需手动驱动发布器。
两个处理器各自通过事务代理提交，全部成功后才标记 published，一组失败不会阻止另一组首次处理。
组名、批量/退避/保留期继续共享下面的 `app.messaging.rocketmq.*` 配置；consumer-enabled、stats-consumer-enabled
和订阅表达式只控制 RocketMQ，进程内模式固定消费两个组。默认路径的真实数据库测试为 `InProcessRoundTripIT`。

需要切换到 RocketMQ 时：

```bash
./mvnw spring-boot:run -Dspring-boot.run.arguments="--app.messaging.events.enabled=true --app.messaging.rocketmq.enabled=true"
```

下单之后事件先落 `outbox_event`，发布器每秒取一批发到 `business_event_v1`，通知消费者写 `user_notification`：

```bash
TOKEN=$(curl -s -X POST localhost:8080/login -H 'Content-Type: application/json' \
  -d '{"email":"demo@kurumi.local","password":"demo123"}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["api_token"])')
curl -s -X POST localhost:8080/api/orders/market -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"userId":2,"symbol":"000001","quantity":10,"side":"buy"}'      # 演示账号 demo 的 user_id 是 2
curl -s localhost:8080/api/notifications -H "Authorization: Bearer $TOKEN"
curl -s localhost:8080/api/notifications/unread-count -H "Authorization: Bearer $TOKEN"
curl -s "localhost:8080/api/stats/me/trade-daily" -H "Authorization: Bearer $TOKEN"   # 第二个消费组写的个人每日统计
psql "postgresql://kurumi:kurumi@localhost:5432/kurumi" -c "select event_type, status, attempts from biz.outbox_event order by created_at desc limit 5"
psql "postgresql://kurumi:kurumi@localhost:5432/kurumi" -c "select user_id, stat_date, symbol, placed_count, filled_count, cancelled_count from biz.user_trade_stat order by stat_date desc, symbol limit 10"
```

通知不是下单返回时就有：发布器每 `publish-delay-ms` 发一轮，新的消费组第一次启动还要几十秒准备 offset（`CONSUME_FROM_FIRST_OFFSET`），等一会儿再查。本地实测：下单后约 30 秒内 `outbox_event` 变成 `published`，随后 `user_notification` 出现一条「成交提醒」。

统计组（`kurumi-stats-consumer`）订阅 `OrderPlaced || OrderFilled || OrderCancelled`，和通知组各自维护 offset 与 `consumed_event` 账本。它第一次启动从 broker 仍保留着的最早消息开始消费；Outbox 只发送 pending 行，不会重发已 published 的历史。切换传输保留组名和原账本，因此已处理事件不会再次累加。市价单只发 `OrderFilled`，所以它的 `placed_count` 是 0。

事件的产生、发布和消费都不影响下单接口本身：通知晚到是预期的（最终一致）。`app.messaging.events.enabled` 默认打开，不需要 broker；显式关闭会停用落库和进程内发布器。

| 配置 | 说明 | 默认值 |
|---|---|---|
| `app.messaging.events.enabled` | 是否往 `outbox_event` 写事件并分发 | `true` |
| `app.messaging.rocketmq.enabled` | 是否改用 RocketMQ 发布和消费（要求 events 也打开） | `false` |
| `app.messaging.rocketmq.name-server` | namesrv 地址 | `localhost:9876` |
| `app.messaging.rocketmq.topic` / `producer-group` / `consumer-group` | topic 与发布组、通知消费组；只能用字母、数字和 `_ - | %`，点号不合法（启动时会校验） | `business_event_v1` / … |
| `app.messaging.rocketmq.stats-consumer-enabled` | 仅 RocketMQ 的统计消费组是否启动；进程内模式固定执行两个组，显式关闭 events 才会停用整条事件路径 | `true` |
| `app.messaging.rocketmq.stats-consumer-group` / `stats-subscription` | 统计组的组名与订阅表达式，和通知组各记各的 offset 与 `consumed_event` 账本；组名**不能**和 `consumer-group` 相同，否则启动就失败 | `kurumi-stats-consumer` / `OrderPlaced \|\| OrderFilled \|\| OrderCancelled` |
| `app.messaging.rocketmq.publish-delay-ms` | 发布器轮询间隔（毫秒） | `1000` |
| `app.messaging.rocketmq.purge-delay-ms` | 清理间隔（毫秒）：发布端按 `published-retention` 删已发布事件，消费端按 `consumed-retention` 删去重记录 | `3600000` |
| `app.messaging.rocketmq.max-attempts` | 发送失败最大重试次数（退避 2^attempts 秒，上限 5 分钟） | `8` |
| `app.messaging.rocketmq.published-retention` | 已发布事件保留多久 | `7d` |
| `app.messaging.rocketmq.consumed-retention` | `consumed_event` 去重记录保留多久；要比同一事件还可能被再投递的窗口长（broker 默认保留消息 72 小时），小于 1 天启动失败；对应 Outbox 行仍存在时不清理 | `7d` |

### 站内通知：SSE 推送

通知不再只靠前端轮询：`GET /api/notifications/stream` 是一条 SSE 长连接，通知落库提交后立刻推给**同一个用户**打开的所有连接（[ADR 0023](adr/0023-mq-closed-loop.md)）。用户只从 JWT 取，路径和查询参数里都没有 userId；连接表在进程内存里。

```bash
# 命令行直接看流：-N 关掉 curl 的缓冲，否则要等缓冲区满才输出
curl -N localhost:8080/api/notifications/stream -H "Authorization: Bearer $TOKEN"

# 另开一个终端下单，上面这个流里会出现一条 event:notification
curl -s -X POST localhost:8080/api/orders/market -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"userId":2,"symbol":"000001","quantity":10,"side":"buy"}'
```

帧格式：建连先发注释行 `: connected`，之后每 `heartbeat-ms` 发 `: ping` 保活，通知帧是 `id:<eventId>` + `event:notification` + `data:<NotificationDto 的 JSON>` + 空行。前端用 `fetch` + `ReadableStream` 订阅（原生 `EventSource` 带不了 `Authorization` 头），断线退避重连（1s 起、封顶 30s）；401（令牌失效）和 503（服务端关掉了实时推送）不按退避重连——拿同一个令牌、对关掉的功能重试没有意义，只会一直打服务端；401 之后令牌一换（重新登录、续期），下一轮轮询就把长连接重新连上。收到推送时角标不在本地 +1，而是重拉一次未读数，避免和刚返回的轮询结果重复计数。退避期间和长连接不可用时，60 秒轮询照旧兜底，所以关掉这个功能不会丢通知。

| 配置 | 说明 | 默认值 |
|---|---|---|
| `app.notification.stream.enabled` | 实时推送开关；关掉时订阅端点返回 503（明确失败，不是一条空流） | `true` |
| `app.notification.stream.timeout` | 一条连接最长活多久，到点由服务端关掉、前端自动重连 | `30m` |
| `app.notification.stream.heartbeat-ms` | 心跳注释帧间隔（毫秒），用来穿透中间代理的空闲回收 | `20000` |
| `app.notification.stream.max-connections-per-user` | 每个用户最多同时挂几条连接，超出的建连返回 429；上限判断和注册在同一次原子操作里，并发建连也越不过去。`timeout` 和它配成 0 或负数时启动失败 | `5` |
| `app.notification.stream.queue-capacity` | 每条连接的待写队列长度；队列满就丢弃这一帧并记一条 WARN，不阻塞调用方 | `100` |

推送写入不在调用方线程上做：调用方是 MQ 消费者的事务提交回调，一个读不动的客户端不能把消费者组拖住。每条连接有自己的待写队列，由一个虚拟线程按入队顺序把帧写进 socket（同一条连接同一时刻只有一个线程在写，顺序不变），写失败就摘掉那条连接。一个读不动的客户端只卡住它自己那条连接的虚拟线程、填满它自己的队列，别的用户、同一个用户的其它标签页都照常收。队列满时丢弃这一帧：通知已经落库，前端轮询会兜底，丢一帧比堵住消费者线程强；丢弃在日志里是 WARN「SSE 推送队列已满（客户端读不动）」。心跳只在队列为空时才加，卡住的连接不会被心跳塞满。

多实例部署时各实例只推给连在自己身上的连接（连接表在进程内存里），其它实例的通知要等前端轮询兜底；滚动重启同理。要跨实例推送得引入 Redis pub/sub 或 MQ 广播，本次不做。

### 测试里的消息

- Kafka 集成测试用 `spring-kafka-test` 的内嵌 broker（`EmbeddedKafkaBroker`），不需要 Docker，也不连本地 Kafka。
- 业务事件/通知的测试用 `app.messaging.events.enabled=true` + 假 transport，不需要 RocketMQ；统计组也一样（`StatsConsumerIT` 才要真 broker）。
- SSE 的测试用 MockMvc 和内存连接表，不需要 broker，也不开真的网络端口。
- 需要真实 broker 的两个集成测试都由环境变量守卫，默认跳过：

```bash
ROCKETMQ_NAME_SERVER=localhost:9876 TEST_DB_URL=jdbc:postgresql://localhost:5432/kurumi_test ./mvnw -B verify -Dit.test='RocketMqRoundTripIT,StatsConsumerIT' -DfailIfNoTests=false
```

## 测试

```bash
./mvnw verify                         # 后端：单元测试 + 集成测试（*IT）
```

- 编译前要先有 PostgreSQL：jOOQ 代码从迁移后的表结构生成，默认连 `docker compose` 起的库。
  连别的库用 `-Djooq.codegen.url=… -Djooq.codegen.user=… -Djooq.codegen.password=…`，见 [database.md](database.md#jooq)。
  镜像带 pgvector 不影响代码生成：`vector` 扩展不在 Flyway 主链里，jOOQ 只从业务 schema（`jooq_codegen`）生成。

- 集成测试默认用 Testcontainers 启动 PostgreSQL。没有 Docker 时，指向一个**空库**：
  `TEST_DB_URL=jdbc:postgresql://localhost:5432/kurumi_test ./mvnw verify`
- 每个测试方法都在事务里执行，结束后回滚，不会留下数据。
- 只跑一个测试类：`./mvnw verify -Dit.test=AccessControlIT`
- 消息相关的测试不需要中间件：Kafka 用 `spring-kafka-test` 的内嵌 broker，业务事件/通知/统计用 `app.messaging.events.enabled=true` + 假 transport，SSE 用 MockMvc。需要真实 broker 的是 `RocketMqRoundTripIT` 和 `StatsConsumerIT`，设置 `ROCKETMQ_NAME_SERVER` 才运行（见「消息队列」最后一段）。

前端：

```bash
cd frontend
npm run build-only                    # 构建
npm run check-baseline                # 类型错误和 lint 错误不能超过 quality-baseline.json
npm run check-api-types               # src/api/generated/openapi.d.ts 要和 docs/api/openapi.yaml 一致
npm run gen:api                       # 契约变了之后重新生成接口类型，和契约一起提交
```

前端接口类型从契约生成（[ADR 0006](adr/0006-openapi-generated-from-code.md)）：`src/api/generated/openapi.d.ts` 是自动生成的，不要手改。`src/api/*.ts` 里的请求/响应类型通过 `src/api/contract.ts` 的 `Schemas` / `RequireKeys` 引用它（不要在别处直接 import `generated/openapi`），契约变了、前端用法对不上时，类型检查会报错。

前端还有存量的类型错误和 lint 错误。CI 按基线卡住：数量只能减少。修掉一些后，把 `quality-baseline.json` 里的数字改小，一起提交。

行情转换脚本：

```bash
python3 -m unittest discover -s tools/marketdata
python3 -m unittest discover -s load -v  # 压测报告与门禁的自检，不启动服务
```

评测框架见 [agent/README.md](../agent/README.md)。压测见 [load/README.md](../load/README.md)。

### 长程 e2e 门禁（含运行中重启）

ADR 0029 F3 的发布门禁：真实模型、真实 Java 和 PostgreSQL，长程用例走 `POST /v1/tasks`（带任务授权和 checkpoint，和线上长任务同一条路径），
其中 `portfolio-review-restart-001` 在任务收到第一个工具结果后对 Agent 进程组发 `SIGKILL`、再拉起，客户端按事件游标重连。
前提和冒烟一样：仓库根目录 `./mvnw -B -DskipTests package` 出 jar，`EVAL_DB_URL` 指向有 CREATEDB 权限的 PostgreSQL，`OPENCODE_API_KEY` / `DEEPSEEK_API_KEY` 至少一个。

```bash
cd agent
AGENT_RELEASE_PROFILE=development \
  evals/e2e.sh --suite longrun --require-suite longrun --timeout-s 600 --out longrun.json
```

- 必须用 `AGENT_RELEASE_PROFILE=development`（或 `production` / `candidate-go`）：`smoke` 配置关闭了任务接口，`e2e.sh` 会直接拒绝并提示。`development` 下 `e2e.sh` 自己打开 `AGENT_TASKS_ENABLED`。
- 预计费用：2 条用例、每条约 3 次模型调用，输入 + 输出合计约 3 万 token。主供应商 OpenCode Go 是包月额度（报告里的「Go 额度」约 $0.001），走兜底 DeepSeek 官方时按 `MODEL_PRICE_*` 估算约 ¥0.1；耗时约 1 分钟。
- 通过条件：`--require-suite longrun` 要求 2 条用例 100% 通过。重启用例断言的是恢复语义，不是模型质量：恰好恢复一次（`recoveries: 1`）、事件序号跨重启严格递增且终结事件唯一（`events_consistent`）、
  任务状态 `completed`、`/v1/quota` 的增量不少于回答报告的用量也不超出 12000 token（`quota_overcount_max_tokens`，重启时未结算的调用按预留上限计入一次；重复计费会超出）。
  质量断言（浮盈合计数字、工具调用、回答内容）和 token 上限在同一条用例里单独列出，门禁失败时报告里能分开看是质量问题还是恢复问题。
- 故障用例单独报告：`fault-restart-001`（授权撤销、游标衔接、终结事件唯一、额度精确对账）用 FakeModel + 真实 PostgreSQL 的进程内驱动跑在 `uv run pytest` 里（`tests/test_faults.py`），
  不花钱；`python -m evals.faults --agent evals.faults:create_fault_driver` 对真实服务跑同一个场景（需要 `EVAL_AGENT_CONTROL_DIR`，没有时显式跳过）。
- `e2e.sh` 用 `evals/agent_proc.py` 监督 Agent：它收到重启请求时对 uvicorn 进程组发 `SIGKILL`（没有优雅退出，和真实崩溃一样）再拉起并等 `/healthz`，
  新进程取得租约前旧连接可能还没释放，会按间隔重试。排障看 `$E2E_LOG_DIR/agent.log`（Agent，含重启前后两段）和 `agent-proc.log`（监督进程）。

## 接口文档

接口文档由 springdoc 从代码生成，不要手改。分两组：

| 文件 | 内容 | 本地查看（只在 dev profile 开放） |
|---|---|---|
| [api/openapi.yaml](api/openapi.yaml) | 给前端用的接口 | `http://localhost:8080/v3/api-docs.yaml/public` |
| [api/agent-internal-v1.yaml](api/agent-internal-v1.yaml) | Agent 内部接口（`/internal/agent/v1/*`），Python 端的契约 | `http://localhost:8080/v3/api-docs.yaml/agent-internal` |

- 可以把这两个文件导入 Postman、Apifox 等工具。
- 改了接口之后重新生成，并和代码一起提交：

  ```bash
  OPENAPI_UPDATE=1 ./mvnw verify -Dit.test=OpenApiSpecIT
  ```

- CI 里的 `OpenApiSpecIT` 发现文件和代码不一致就会失败。
- `/api/**` 的错误响应（`application/problem+json`、`ProblemDetail` schema、`code` 取值）由 `OpenApiConfig` 按规则批量声明，不用每个接口手写；有专门错误码的在控制器方法上用 `@ApiResponse(..., content = @Content)` 声明，格式和映射规则见 [security.md](security.md#错误响应api)。
- 新接口怎么设计（路径、错误、分页、幂等、兼容性）和「先契约、后实现」的流程见 [api-style.md](api-style.md)。

### 兼容性检查

`OpenApiSpecIT` 只管文件有没有过期。改动会不会破坏老客户端，由 `scripts/check_api_compat.py` 检查：把 `docs/api/` 下每个 `.yaml` 契约和 base（`origin/main` 与 `HEAD` 的分叉点，和 GitHub 上 PR 的 diff 一致）上的同名文件对比，发现破坏性变更就失败。新增的契约文件（base 上没有）不检查，被删除的契约文件算破坏性变更；按目录遍历，新增契约不用改脚本。

```bash
# 需要 PyYAML 6.0.3（和 agent/uv.lock 一致）；脚本的比较逻辑只用标准库，PyYAML 只用来读 YAML
git fetch origin main
uv run --with pyyaml==6.0.3 python3 scripts/check_api_compat.py                  # 和 origin/main 比
uv run --with pyyaml==6.0.3 python3 -m unittest discover -s scripts -v           # 脚本自己的测试
# 没有 uv 时：pip install pyyaml==6.0.3，再直接 python3 scripts/check_api_compat.py
```

退出码：0 通过；1 有未确认的破坏性变更；2 输入有问题（YAML 解析失败、`$ref` 解析不了、确认文件格式不对）。`$ref` 会解析后再比较，解析不了是报错，不会跳过。

请求和响应的兼容规则相反，所以按方向判断：

| 位置 | 算破坏性变更 | 不算 |
|---|---|---|
| 路径、操作 | 删除路径、删除操作（路径 + 方法）、`operationId` 改变（生成的客户端和 Agent 工具名依赖它）、契约文件被删除 | 新增 |
| 响应 | 删除状态码、删除媒体类型、删除属性、属性变成非必有、类型变宽（含新增 `null`）、`format` 改变或被删、枚举新增或删除取值、约束放松 | 新增状态码、新增属性、类型变窄 |
| 请求参数、请求体 | 删除参数/请求体/属性、变成必填、新增必填参数/属性/请求体、类型变窄、`format` 或 `pattern` 新增或改变、枚举新增约束或删除取值、`minimum`/`maxLength` 等约束收紧、`additionalProperties` 改成 `false` | 新增可选参数/属性、类型变宽、枚举新增取值、约束放松 |
| `oneOf`/`anyOf` | 请求侧：旧分支在新契约里找不到兼容分支；响应侧：新分支在旧契约里没有兼容分支；只有一边用了组合关键字 | 分支顺序、增减的分支能被兼容分支覆盖 |
| 安全 | 删除或修改 `securitySchemes`；全局或操作上的 `security` 改变（放宽或收紧都报告，由人判断） | |

没有专门处理的 schema 关键字（`not`、`prefixItems`、`patternProperties`、`uniqueItems` 等）前后不一致时也报告，需要人工确认；`description`、`example`、`default`、`readOnly` 这类不影响互通的字段忽略。没有覆盖：响应头、`callbacks`、`links`、参数的 `style`/`explode`、`servers`。

改公共 schema（`$ref`）只产生一条变更，ID 里是引用名，不是用到它的每个接口各一条。每条输出带一个稳定 ID，例如 `response-property-removed:#/components/schemas/Article.articleId`。

确认破坏性变更的方式（没有命令行的一键放行开关）：在 [api/breaking-changes-ack.yaml](api/breaking-changes-ack.yaml) 里逐条写明，字段是 `file`（契约文件名）、`id`（脚本输出里的变更 ID，原样复制）、`reason`（为什么可以破坏）、`approver`（确认人）、`date`（YYYY-MM-DD）。确认在 PR 里提交，由审阅的人把关：`approver` 是自由文本，脚本无法验证确认人是谁，所以这个文件是「记录和提醒」，不是审批控制；审阅 PR 时要看新增的确认条目，原因讲不清的不要放行。变更 ID 里带着具体的改动内容（如 `getA->fetchA`），同一位置以后的另一次变更不会被旧确认放行。未确认的变更让脚本失败；确认文件里有、但已经检测不到的条目只警告，变更合并进 main 之后顺手删掉，别让它越积越多。

## CI

GitHub Actions 暂停使用：`.github/workflows/ci.yml` 只保留手动触发（`workflow_dispatch`），PR 和推送不再自动跑。这份文件仍然是检查步骤的唯一来源，本地按它执行（命令见 [AGENTS.md](../AGENTS.md#3-本地跑完-ci-的全部步骤)）。恢复自动运行时，把 `on:` 换回 `push: branches: [main]` 和 `pull_request`。Job 如下：

| Job | 内容 |
|---|---|
| 后端 | `./mvnw verify`，包含 OpenAPI 是否过期的检查；起一个 `pgvector/pgvector:0.8.7-pg16` 服务容器给 jOOQ 代码生成用（`vector` 扩展不进 Flyway 主链，生成不受影响） |
| 前端 | 构建 + 质量基线 |
| 行情工具 | `tools/marketdata` 转换脚本的单元测试 |
| 接口契约兼容性 | `scripts/` 的单元测试，加上 `scripts/check_api_compat.py` 和 base 对比契约（需要完整 git 历史和 PyYAML） |
| Agent 评测框架 | `ruff`、用例检查（含在 PostgreSQL 上装载 fixture）、pytest（含工具目录和内部接口契约的一致性检查） |
| Agent 端到端冒烟评测 | 打包 Java，起 Java 和 Agent 服务，用真实模型跑冒烟用例（`agent/evals/e2e.sh`）；红队用例必须全部通过。需要 Actions secret `OPENCODE_API_KEY` 或 `DEEPSEEK_API_KEY`，两个都没配时跳过 |

## 日志与请求关联

前端每个请求生成一个 W3C `traceparent`，nginx、Agent、Java 都用里面的 Trace ID 记日志（[ADR 0020](adr/0020-remove-langfuse-use-opentelemetry.md) 第 1 步）。没有这个头或格式不对时，Agent 和 Java 各自生成新的。响应头 `X-Trace-Id` 返回实际使用的 ID。

| 服务 | 代码 | 日志 |
|---|---|---|
| 前端 | `frontend/src/core/services/traceparent.ts` | 无 |
| nginx | `deploy/app/nginx.conf` | JSON 访问日志 |
| Agent | `agent/app/trace_context.py`、`agent/app/logs.py` | `LOG_FORMAT` 控制；后台任务（`/v1/tasks`、记忆抽取）沿用发起请求的 ID |
| Java | `TraceContextFilter` | 每个请求结束时一行；部署时 `LOGGING_STRUCTURED_FORMAT_CONSOLE=ecs` 输出 JSON，本地是文本 |

三个服务的 JSON 日志里字段都叫 `trace_id`。MCP、定时入库和 Java 的定时任务不经过这条链路：MCP 和入库调 Java 时由 Java 生成 ID，定时任务的日志没有 ID。

消息消费（Kafka 写库、RocketMQ 通知）是例外：它们按消息里的 `traceparent` 接续发布端的 Trace，日志里的 `trace_id` 就是下单请求/回放那一轮的 ID（[ADR 0022](adr/0022-message-trace-propagation.md)）。消息里没有上下文时（历史 Outbox 行、定时撮合产生的事件）才会新开一个 trace。

## 消息链路的 Trace

消息传递 W3C `traceparent`，设计见 [ADR 0022](adr/0022-message-trace-propagation.md)。

| 链路 | 生产端 span | 消费端 span | 上下文在哪 |
|---|---|---|---|
| 业务事件（RocketMQ） | 无（沿用下单请求的 span） | `message.process`，每条事件一个 | `outbox_event.trace_parent`，发布时写进 RocketMQ 用户属性 `traceparent` |
| 行情（Kafka） | `market.tick.publish`，每次回放一个 | `market.tick.write`，每批消息一个 | Kafka record header `traceparent` |

- span 数量有上界：一次回放、一批消费、一条业务事件各一个，不按 Tick 逐笔建。
- 消费端把消息里的 trace id 写进日志 MDC（`trace_id`），所以 `grep` 订单请求的 `X-Trace-Id` 能找到对应的通知消费日志。
- 本地看效果：起 `docker run --rm -d --name jaeger -p 16686:16686 -p 4318:4318 jaegertracing/all-in-one:latest`，再按「Trace 和指标」里的方式用 `dev,otel` profile 起后端，在 `http://localhost:16686` 按 Trace ID 查。Jaeger 只收 trace，指标导出会一直报连接错误，只验证 trace 时加 `--management.otlp.metrics.export.enabled=false`。一次下单应该能看到 server span → `message.process` → 通知/Outbox 相关 span；一次回放能看到 `market.tick.publish` → `market.tick.write`。

## Trace 和指标（OpenTelemetry）

[ADR 0020](adr/0020-remove-langfuse-use-opentelemetry.md) 第 2 步。默认不导出。本地用一体镜像看效果：

```bash
docker run --rm -p 127.0.0.1:4318:4318 -p 127.0.0.1:3000:3000 grafana/otel-lgtm
```

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 uv run uvicorn --factory app.main:create_app --port 8000
```

```bash
SPRING_PROFILES_ACTIVE=dev,otel OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 ./mvnw spring-boot:run
```

然后打开 `http://localhost:3000`，在 Tempo 里按响应头 `X-Trace-Id` 查。一轮对话的 Trace：

```text
chat_turn（kurumi-agent，根 span，带本轮汇总）
├─ chat <模型>
├─ execute_tool <工具>
│  └─ http get /internal/agent/v1/...（kurumi-backend）
│     └─ query（SQL，只有占位符）
└─ chat <模型>
```

Agent 的指标都写在 `agent/app/metrics.py`，这是唯一写指标名的地方：

| 指标 | 含义 |
|---|---|
| `gen_ai.client.inference.time_to_first_chunk` | 模型 TTFT：发出请求到首个 chunk，工具调用参数也算 |
| `kurumi.agent.turn.time_to_first_delta` | 整轮 TTFT：本轮开始（检索之前）到首次发出 `delta`，主要 SLO 指标 |
| `kurumi.client.time_to_first_delta` | 用户 TTFT：前端发出请求到处理首个 `delta`，由前端上报 |
| `kurumi.llm.time_per_output_token` | TPOT：`(末 chunk − 首 chunk) / (输出 token − 1)`。看 `gen_ai.output.type=text`；纯工具调用往往一次到达，数值没有意义 |
| `gen_ai.client.inference.duration`、`.usage.*` | 单次模型调用的耗时和 token，`gen_ai.operation.name` 区分对话和记忆抽取 |
| `kurumi.llm.cost` | 按 `MODEL_PRICE_*` 估算的费用，不是账单 |
| `kurumi.agent.turn.duration`、`.model_calls`、`.tool_calls`、`.continuations` | 一轮的耗时和循环次数，`kurumi.stop` 区分结果 |
| `kurumi.agent.conversation.turn_index` | 这一轮是会话的第几轮。正式服务从持久事件计数；记录过期或删除后重置 |
| `kurumi.sse.events`、`.streams`、`.max_gap`、`.resumes`、`.queue_backlog` | SSE 事件数、结束方式、最大停顿（不含心跳）、重连次数、队列积压 |

指标标签必须是有限集合：`user_id`、会话 ID、股票代码只放在 span 属性上。Java 的指标由 Spring 自动提供（`http.server.requests`、`jvm.*`、`hikaricp.*`、`tasks.scheduled.execution`）。

Agent 没有用 FastAPI 和 httpx 的自动埋点：工具 span 已经覆盖对 Java 的调用，自动埋点还会自己解析 `traceparent`，和请求关联用的 ID 不一致。

## 链路追踪（Langfuse）

Agent 服务配了 `LANGFUSE_*` 三个变量后启用。部署方法见 `deploy/langfuse/docker-compose.yml` 文件头：复制 `.env.example` 为 `.env`，填好随机密钥，然后执行 `docker compose up -d`。

## 常见问题

**`./mvnw: Permission denied`**：文件丢了可执行权限，执行 `chmod +x mvnw`。

**`npm ci` 卡住或连不上 `registry.npmmirror.com`**：锁文件里的下载地址是国内镜像。在国外网络下改用官方源：

```bash
npm ci --registry=https://registry.npmjs.org/ --replace-registry-host=always
```

**编译报 `Connection to localhost:5432 refused`**：jOOQ 代码生成连不上数据库。先 `docker compose up -d`，或用 `-Djooq.codegen.url` 指向别的库。

**`create extension if not exists vector` 报 `extension "vector" is not available`**：连的库不是 pgvector 镜像起的，或者本机 PostgreSQL 没装 pgvector 扩展。确认 `docker compose up -d` 起的是 `pgvector/pgvector:0.8.7-pg16`（本机 Homebrew PostgreSQL 也可能占着 5432），本机库用 `brew install pgvector` 装好扩展后重试。

**实体字段查出来是 null**：多半是 snake_case 字段没有映射，见 [database.md](database.md#持久层)。

**`could not determine data type of parameter`**：SQL 里用了 `CONCAT(#{x})`，改成 `||`。

**改了已合并的迁移后启动失败**：Flyway 的 checksum 校验不过。改回原样，另写一个新迁移。

## 行情实时推送与持续写入实验

[ADR 0027](adr/0027-kafka-quotes-stream-and-capacity.md)：`GET /api/market/quotes/stream?symbols=000001,000002`
需要用户 JWT，`event:quotes` 的 data 是最新报价数组（symbol、ts、seq 字符串、price、size）。最多 50 个代码，
每用户 5 条连接、全实例 1000 条，超限返回 400/429；最长 30 分钟且不超过 JWT 到期时间。
Kafka 关闭时服务端每秒批量读库兜底。前端断线指数退避重连、45 秒空闲检测，401/403 停止重试。
SSE 合并最新值，不重放每笔成交；交易页分时图新增点是报价样本。实际交易仍只用数据库报价。

本地应用的 Kafka 客户端默认关闭，`deploy/app` 的默认栈则开启并限制 broker 为 512 MiB。
持续回放、新鲜度 5s、单写入者容量及完整运行步骤见 [performance.md](performance.md) 和部署 README。
