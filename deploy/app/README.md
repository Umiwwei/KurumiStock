# 单机部署（docker compose）

把 KurumiStock 跑在一台云服务器上，默认使用 `AGENT_RELEASE_PROFILE=production`。首次部署和已有卷升级先按[运行指南](../../docs/agent/runtime-operations.md)配置独立状态库账号、检索凭据和仅供 Java 的 RSA 委托私钥：

- PostgreSQL（带 pgvector）
- Java 后端（`prod` 配置）
- Agent API（持久日志，RAG 和记忆开启）
- 独立检索服务（向量模型只在这里加载）
- 前端 nginx（同源反代 `/backend/`、`/agent/`）
- 定时新闻入库
- 可选的 MCP 只读适配器

对外只开 nginx 一个端口。默认只绑 `127.0.0.1:8088`，TLS 交给宿主机上的反代或云负载均衡。

## 服务器要求

- 4 核 / 8 GB 内存起步。检索服务和定时入库各自加载一份 Qwen3-Embedding-0.6B（float32，CPU），每份约 2.5 GB 内存。
- 磁盘：镜像约 4 GB（`TORCH_VARIANT=cpu`），模型缓存 1.2 GB，再加数据库。
- Docker 24+，带 `docker compose` v2。
- 出网要能访问：
  - 构建时：Docker Hub、PyPI、registry.npmjs.org；`TORCH_VARIANT=cpu` 时还要 `download.pytorch.org`。
  - 运行时：huggingface.co（首次下载模型）、RSS 源（feeds.bbci.co.uk、hnrss.org）、DeepSeek API。

## 首次部署

```bash
git clone https://github.com/Umiwwei/KurumiStock.git
```

```bash
cd KurumiStock
```

1. **构建后端 jar**。jOOQ 代码生成要连一个跑过 Flyway 的 PostgreSQL，所以 jar 在宿主机上构建，不在镜像里构建。需要 JDK 21。也可以在开发机上构建好，再把 `target/Kurumistock-0.0.1-SNAPSHOT.jar` 拷到服务器的同一路径。

   ```bash
   docker compose up -d --wait
   ```

   ```bash
   ./mvnw -B -DskipTests package
   ```

   ```bash
   docker compose down
   ```

   这里用的是仓库根目录的开发库（compose project `kurumistock`，只绑 127.0.0.1:5432），`--wait` 会等它健康后再返回。构建完就可以停掉。部署栈是另一个 project（`kurumistock-app`），有自己的数据库卷，两边互不影响。

2. **填配置**。`.env` 不提交，权限设成只有自己可读。

   ```bash
   cd deploy/app
   ```

   ```bash
   cp .env.example .env && chmod 600 .env
   ```

   - `POSTGRES_PASSWORD`、`APP_DB_PASSWORD`、`RAG_DB_PASSWORD`：三个数据库账号的密码（见下面「数据库账号」），各用 `openssl rand -hex 32` 生成。它们会拼进连接串，base64 里的 `/`、`+` 会破坏 URL，所以只用十六进制。
   - `JWT_SECRET`（只给 Java）、`AGENT_SERVICE_TOKEN`、`RETRIEVAL_SERVICE_TOKEN`：用 `openssl rand -base64 48` 生成，至少 32 字节。
   - `OPENCODE_API_KEY`、`DEEPSEEK_API_KEY`：模型 Key，至少配一个，都没配时 Agent 启动失败。`production` 只走 DeepSeek，即使配置了 Go Key 也不使用；`candidate-go` 只用于候选验收，要求两个 Key 都有。
   - `KURUMI_INGEST_EMAIL` / `KURUMI_INGEST_PASSWORD`：定时新闻入库用的专用普通账号，第 4 步注册。密码至少 8 位。
   - `PUBLIC_ORIGIN`：浏览器访问的地址。前面有 TLS 时写 `https://你的域名`。

3. **启动**：

   ```bash
   docker compose up -d --build
   ```

   启动顺序：

   - `postgres` 启动；
   - `backend` 跑 Flyway 建表；
   - `rss-seed` 写入两个 RSS 源（幂等）；
   - `rag-init` 跑 rag 迁移，再把 78 块帮助文档入库（第一次运行会下载模型到 `models` 卷）；
   - `rag-grants` 给 rag 运行账号授权；
   - `agent`、`news-ingest`、`web` 启动。

   ```bash
   docker compose logs -f rag-init
   ```

   看到「写入：新增 75 行」就说明帮助文档已入库。

4. **注册入库账号**。用 `.env` 里同一组邮箱和密码，不用管理员权限：

   ```bash
   curl -sS -X POST http://127.0.0.1:8088/backend/register -H 'Content-Type: application/json' \
     -d '{"username":"news-ingest","email":"<KURUMI_INGEST_EMAIL>","password":"<KURUMI_INGEST_PASSWORD>"}'
   ```

   `news-ingest` 每 10 分钟跑一轮，注册之前那几轮会报登录失败，下一轮自动重试。后端第一次抓 RSS 大约在启动 1 分钟后，之后每 10 分钟一次。

   ```bash
   docker compose logs -f news-ingest
   ```

5. **设管理员（可选）**。`prod` 配置不写演示账号。先在前端注册一个账号，再把它升成管理员：

   ```bash
   docker compose exec postgres psql -U postgres -d kurumi \
     -c "update biz.user_role_mapping set role_id = 1 where user_id = (select user_id from biz.users where email = '<邮箱>')"
   ```

   然后让这个账号重新登录，管理员标记在 JWT 里。

6. **TLS**。在宿主机上用 Caddy 或 nginx 把 443 转发到 `127.0.0.1:8088`。Caddy 示例：

   ```bash
   caddy reverse-proxy --from 你的域名 --to 127.0.0.1:8088
   ```

   不加 TLS 直接对外时，把 `.env` 里的 `HTTP_BIND` 改成 `0.0.0.0`。这样登录密码和 JWT 都是明文传输，只建议在内网演示时这么做。

   外层反代还要能透传 SSE：站内通知的实时推送（`/api/notifications/stream`，[ADR 0023](../../docs/adr/0023-mq-closed-loop.md)）和 Agent 的流式回答一样是长连接。Caddy 默认就会立刻 flush，不用配置；外层用 nginx 时要跟 `deploy/app/nginx.conf` 一样，给这条路径关掉 `proxy_buffering`（并放宽 `proxy_read_timeout`），否则推送会被攒在缓冲里，看着像“偶尔才刷新一次”。内层 nginx 已经按路径单独配好了。

## 验证

```bash
docker compose ps
```

后端的健康检查访问容器内 `127.0.0.1:8081/actuator/health/readiness`。应用完成启动且数据库
可连接时返回 200，数据库连接失败时返回 503；查询超过 2 秒时探针也判为失败。存活检查
`/actuator/health/liveness` 只反映应用存活状态。两者都只返回 `status` 字段。
管理端口只绑定容器回环地址，可在容器内部查看。

```bash
docker compose exec backend curl --fail --silent --show-error --max-time 2 http://127.0.0.1:8081/actuator/health/readiness
```

Compose 用就绪状态控制依赖服务的启动顺序，运行期间标记 unhealthy 后仍需运维处理。
数据库恢复后，下一次成功的探针会恢复 healthy。现有配置每 5 秒检查一次，连续失败 60 次
才标记 unhealthy。2 秒超时限制 curl 的等待时间；curl 退出后，服务端的数据库检查会继续执行，
获取连接按 HikariCP 的 `connectionTimeout` 结束，默认最长等待 30 秒。数据库故障期间可能
同时存在多个等待连接的探测请求。`restart: unless-stopped` 在进程退出时起作用，
健康检查失败本身不会触发容器重启或让 nginx 停止转发请求。

```bash
curl -sS http://127.0.0.1:8088/agent/healthz
```

```bash
docker compose exec postgres psql -U postgres -d kurumi -c "select count(*) filter (where id like 'news:%') as news, count(*) as total, max(published_at) from rag.chunk"
```

然后浏览器打开 `PUBLIC_ORIGIN`，登录后在「小祥」里问一个平台使用问题，例如「市价单怎么成交」。回答下方会出现「参考来源」卡片。

## 业务事件（默认启用，无 broker）

后端明确设置 `MESSAGING_EVENTS_ENABLED=true`，保留默认 `ROCKETMQ_ENABLED=false`。
下单/成交/撤单和 Outbox 同事务落库，发布器每秒驱动原通知和统计处理器，各用 `consumed_event` 去重。
不增加常驻容器；定时任务 `SCHEDULING_ENABLED=true` 必须保留。设计与限制见
[ADR 0026](../../docs/adr/0026-default-outbox-in-process-consumers.md)、[案例](../../docs/cases/business-events.md)。

部署后在有报价和资金的账户下一张市价单，再查询 `/api/notifications`、`/api/stats/me/trade-daily`。
也可在库内检查最近事件、积压、失败原因：

```bash
docker compose exec postgres psql -U postgres -d kurumi -c "select event_id,status,attempts,last_error from biz.outbox_event order by created_at desc limit 20"
```

默认失败 8 次后不再自动发送。先根据 `last_error` 修复原因，再针对原事件重试，**不要删除消费账本或新造 eventId**：

```sql
UPDATE biz.outbox_event SET attempts = 0, next_attempt_at = clock_timestamp(), last_error = NULL
WHERE event_id = '<排障确认后的原 eventId>' AND status = 'pending';
```

统计是派生数据，不能从现有业务表完整重建：撤单时间没有保存，业务记录可改删，已发布 Outbox 7 天后清理。
不要清空统计后回放剩余 Outbox；恢复必须使用包含统计、Outbox 和消费账本的同一份数据库快照。

## 行情 Kafka（默认启用，限额单节点）

默认栈新增 Kafka 4.2.2：堆 128–256 MiB，容器 **512 MiB** 硬上限（含 JVM 原生内存和页缓存）。
一次性 `kafka-init` 另限 256 MiB，创建 `market.tick.v1`（3 分区）及 DLQ（1 分区）后退出；
常驻新增上限 512 MiB，初始化期间最多新增 768 MiB。broker 无宿主机端口，
只接入 backend / kafka-init 的专用 `market` 内部网络；nginx、Agent 不接入，controller 仅绑定容器回环。
数据监听器仍为 PLAINTEXT，无 SASL/ACL，仅适用于这套单机受信网络；若要接外部生产者或跨主机，先配置认证和主题权限。
隔离不防被攻陷的 backend 伪造行情，也不防具有 Docker 管理权限的进程接入网络。
目标仍为 4 核 / 8 GB；已有两份向量模型约 5 GB，新增额度需从剩余预算留出。
这不是整栈各服务内存总量的保证，完整模型栈的 8 GB 联合压力验收尚未做。
真实 Kafka 限额实验及当前峰值见 [performance.md](../../docs/performance.md)。

`kafka_data` 持久卷保存日志、位点和元数据，日志目录显式指向挂载路径；重建容器保留卷，不要执行 `down -v`。
单节点只有一份副本，磁盘损坏不能靠这个卷设计恢复。保留时间为 24 小时，另受每分区 1 GiB 大小限制，先到者生效；
主 topic 3 分区约 3 GiB 加活动段，实际可回放多久取决于输入速率，不能只看“24小时”。

后端现在有独立写库组和报价组，前端通过 `GET /api/market/quotes/stream` 接收报价。
nginx 已为这条路径关闭缓冲、设置一小时读超时；SSE 每 20 秒心跳，30 分钟或 JWT 到期关闭，浏览器重连取当前快照。
每条最多 50 个代码、每用户 5 条连接；更大的自选列表明确提示手动刷新。
报价组可能领先写库，实际成交价仍只从已落库报价取得；SSE 不补齐断线逐笔。

没有任何默认实时行情供应商，启动 Kafka 不会自动生成数据。需要可复现的持续行情时：

```bash
# 先用 tools/marketdata/convert.py 转成规范逐笔文件，路径填写到 .env 的 MARKETDATA_REPLAY_FILE
# 该文件循环回放、时间平移到现在；只运行一台写库后端，不同时启动 write 模式的第二个写入者。
docker compose -f docker-compose.yml -f compose.market-replay.yml up -d --build
```

该配置明确启用 `TRADING_QUOTE_MAX_AGE=5s`：推荐负载入库延迟与源更新周期依据见性能实验。
无持续源的普通配置维持 `0s`，旧价仍可成交。稀疏股票若 5 秒没成交会被视为不新鲜，需要按实际源的更新约定调整。
更换文件不会在同一容器中热加载，修改后重建 backend。

Kafka 故障时使用显式退路配置（Compose >= 2.24.4）：

```bash
docker compose -f docker-compose.yml -f compose.no-kafka.yml up -d --build backend
```

它禁用 Kafka 客户端及文件回放，并移除 backend 对 kafka-init 的依赖，只等待 PostgreSQL；
Kafka/初始化任务移入可选 profile，不会挡住本次启动。恢复时去掉该文件重建 backend。
后端改为每秒合并订阅代码读库再经 SSE 推送；浏览器不恢复定时行情请求。
仅在 `.env` 设 `KAFKA_ENABLED=false` 不能解除默认 compose 的初始化依赖，故障时不要只改这个变量。
已经运行的 broker 不会被此命令删除；维护时可在后端切换完成后单独停止 broker。
独立进程内业务事件路径不受影响，RocketMQ 仍不属于默认部署。

设计、各组的真实用途和多实例边界见 [ADR 0027](../../docs/adr/0027-kafka-quotes-stream-and-capacity.md)。

## MCP 只读适配器（可选）

```bash
docker compose --profile mcp up -d mcp
```

适配器只映射到宿主机的 `127.0.0.1:19000`。它没有 OAuth 和 scope（见 [ADR 0017](../../docs/adr/0017-mcp-readonly-adapter.md)），对外暴露前必须加 TLS 反代和访问控制，并把 `MCP_PUBLIC_URL` 设成外部的 https 地址。

## 升级

```bash
git pull
```

构建 jar 要先起开发库，和首次部署一样：

```bash
(cd ../.. && docker compose up -d --wait && ./mvnw -B -DskipTests package && docker compose down)
```

```bash
docker compose up -d --build
```

`rag-init` 每次启动都会重跑 rag 迁移和帮助文档入库，两步都是幂等的，新加的迁移（例如 V2 `published_at`）会自动应用。

换了 `RAG_EMBEDDING_MODEL` 之后，要做一次不带 `--only-changed` 的新闻全量入库，再重建帮助文档：

```bash
docker compose run --rm news-ingest python -m app.rag.news_ingest --api --limit 100
```

```bash
docker compose run --rm rag-init python -m app.rag.ingest --rebuild
```

## 备份

```bash
docker compose exec -T postgres pg_dump -U postgres -d kurumi -Fc > kurumi-$(date +%F).dump
```

业务数据在 `biz` schema，向量在 `rag` schema，同一个库。向量可以从帮助文档和 `rss_articles` 重新入库，最要紧的是 `biz`。

## 日志

nginx、Java、Agent 输出 JSON 日志，字段 `trace_id` 相同。浏览器开发者工具里响应头 `X-Trace-Id` 就是这个 ID，用它查一次请求经过的所有服务：

```bash
docker compose logs --no-log-prefix web backend agent | grep <trace_id>
```

每个容器的日志最多保留 50 MB（`max-size` 10 MB × `max-file` 5），更早的会被轮转删除。修改 `logging` 配置后要重建容器才生效。

## 可观测

默认不导出 Trace 和指标。观测后端还没定（[ADR 0020](../../docs/adr/0020-remove-langfuse-use-opentelemetry.md) 第 8 条）。有了 Collector 之后，在 `.env` 里设置：

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://collector:4318
SPRING_PROFILES_ACTIVE=prod,otel
```

Trace 里有模型输入输出和工具参数（已脱敏）。后端在第三方、还没决定内容能否出去时，设置 `AGENT_TRACE_CONTENT=false`。

## 说明与限制

- **长期记忆默认打开**：用户确认过「AI 助手」页面的记忆说明后，每轮回答结束时多调一次模型抽取，费用计入 `AGENT_MONTHLY_BUDGET_CNY`。从旧版本升级时，`.env` 里没有这一项也会打开；想保持关闭要显式写 `MEMORY_ENABLED=false`。要关掉，在 `.env` 里写 `MEMORY_ENABLED=false` 再重建 `agent` 容器：不再抽取和注入，已有记忆保留。这时页面上的记忆说明和开关还在，但都不起作用，属于预期：前端不知道部署侧的开关。重新打开后，按用户各自确认和设置的状态继续。
- **内网明文 http**：Agent、MCP、入库任务调后端走 compose 私有网络里的 `http://backend:8080`，所以显式设了 `ALLOW_INSECURE_INTERNAL_HTTP=true`。这条流量不出这个网络。nginx 也挡掉了 `/backend/internal/`，Agent 内部接口不会经公网入口暴露。
- **时区**：后端容器固定 `TZ=Asia/Shanghai`。`rss_articles.publish_date` 不带时区，Java 按系统时区写，Agent 按北京时间读，两边必须一致。
- **`prod` 配置不带演示行情**：股票行情要按 [development.md 的「行情回放」](../../docs/development.md#行情回放) 另外导入。`SPRING_PROFILES_ACTIVE=dev` 会写入演示账号和演示数据，还会打开 OpenAPI，只用于内网演示，不要直接对公网。
- **`TORCH_VARIANT`**：
  - `cpu`（默认）：torch 从 PyTorch 官方 CPU 源装，其余依赖按 `uv.lock` 精确版本装。
  - `locked`：完全按 `uv.lock` 装。Linux 版 torch 会带上 CUDA 依赖，镜像大几个 GB，但只需要 PyPI。
- **数据库账号**（按 [ADR 0016](../../docs/adr/0016-rag-schema-and-agent-access.md) 区分迁移账号和运行账号，由 `initdb/10-roles.sh` 在第一次初始化数据卷时创建）：
  - `postgres`：超级用户，只给初始化、`rag-init`（建 vector 扩展、rag 迁移、帮助文档入库）和 `rag-grants` 用；
  - `kurumi`：业务库属主，不是超级用户，后端运行和 Flyway 迁移 `biz` 用它；
  - `kurumi_rag`：只有 `rag` schema 的 `USAGE` 和 `rag.chunk` 的增删改查，Agent 与定时新闻入库用它，碰不到业务表。

  `initdb` 只在数据卷为空时执行。已经用旧版本（单一 `kurumi` 超级用户）初始化过的卷，要先手动建这两个账号、把库的属主改成 `kurumi`，或者备份后重建卷。
