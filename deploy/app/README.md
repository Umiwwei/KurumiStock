# 单机部署（docker compose）

把 KurumiStock 跑在一台云服务器上，并打开 P2 的 RAG：

- PostgreSQL（带 pgvector）
- Java 后端（`prod` 配置）
- Agent 服务（`RAG_ENABLED=true`）
- 前端 nginx（同源反代 `/backend/`、`/agent/`）
- 定时新闻入库
- 可选的 MCP 只读适配器

对外只开 nginx 一个端口。默认只绑 `127.0.0.1:8088`，TLS 交给宿主机上的反代或云负载均衡。

## 服务器要求

- 4 核 / 8 GB 内存起步。Agent 和定时入库各自加载一份 Qwen3-Embedding-0.6B（float32，CPU），每份约 2.5 GB 内存。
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

   - `POSTGRES_PASSWORD`：用 `openssl rand -hex 32` 生成。它会拼进 `RAG_DB_URL` 连接串，base64 里的 `/`、`+` 会破坏 URL，所以只用十六进制。
   - `JWT_SECRET`、`AGENT_SERVICE_TOKEN`：用 `openssl rand -base64 48` 生成，至少 32 字节。
   - `DEEPSEEK_API_KEY`：模型 Key。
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
   - `rag-init` 跑 rag 迁移，再把 75 块帮助文档入库（第一次运行会下载模型到 `models` 卷）；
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
   docker compose exec postgres psql -U kurumi -d kurumi \
     -c "update biz.user_role_mapping set role_id = 1 where user_id = (select user_id from biz.users where email = '<邮箱>')"
   ```

   然后让这个账号重新登录，管理员标记在 JWT 里。

6. **TLS**。在宿主机上用 Caddy 或 nginx 把 443 转发到 `127.0.0.1:8088`。Caddy 示例：

   ```bash
   caddy reverse-proxy --from 你的域名 --to 127.0.0.1:8088
   ```

   不加 TLS 直接对外时，把 `.env` 里的 `HTTP_BIND` 改成 `0.0.0.0`。这样登录密码和 JWT 都是明文传输，只建议在内网演示时这么做。

## 验证

```bash
docker compose ps
```

```bash
curl -sS http://127.0.0.1:8088/agent/healthz
```

```bash
docker compose exec postgres psql -U kurumi -d kurumi -c "select count(*) filter (where id like 'news:%') as news, count(*) as total, max(published_at) from rag.chunk"
```

然后浏览器打开 `PUBLIC_ORIGIN`，登录后在「小祥」里问一个平台使用问题，例如「市价单怎么成交」。回答下方会出现「参考来源」卡片。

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
docker compose exec -T postgres pg_dump -U kurumi -d kurumi -Fc > kurumi-$(date +%F).dump
```

业务数据在 `biz` schema，向量在 `rag` schema，同一个库。向量可以从帮助文档和 `rss_articles` 重新入库，最要紧的是 `biz`。

## 说明与限制

- **内网明文 http**：Agent、MCP、入库任务调后端走 compose 私有网络里的 `http://backend:8080`，所以显式设了 `ALLOW_INSECURE_INTERNAL_HTTP=true`。这条流量不出这个网络。nginx 也挡掉了 `/backend/internal/`，Agent 内部接口不会经公网入口暴露。
- **时区**：后端容器固定 `TZ=Asia/Shanghai`。`rss_articles.publish_date` 不带时区，Java 按系统时区写，Agent 按北京时间读，两边必须一致。
- **`prod` 配置不带演示行情**：股票行情要按 [development.md 的「行情回放」](../../docs/development.md#行情回放) 另外导入。`SPRING_PROFILES_ACTIVE=dev` 会写入演示账号和演示数据，还会打开 OpenAPI，只用于内网演示，不要直接对公网。
- **`TORCH_VARIANT`**：
  - `cpu`（默认）：torch 从 PyTorch 官方 CPU 源装，其余依赖按 `uv.lock` 精确版本装。
  - `locked`：完全按 `uv.lock` 装。Linux 版 torch 会带上 CUDA 依赖，镜像大几个 GB，但只需要 PyPI。
- **数据库账号**：迁移和运行都用 `kurumi` 一个账号（它也是数据库超级用户，用来建 vector 扩展）。要按 [ADR 0016](../../docs/adr/0016-rag-schema-and-agent-access.md) 把迁移账号和运行账号分开，就另建只读加读写 `rag` 的运行账号，再把 `agent` 的 `RAG_DB_URL` 指过去。
