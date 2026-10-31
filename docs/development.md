# 开发指南

## 环境

| 工具 | 版本 | 用途 |
|---|---|---|
| JDK | 21 | 后端 |
| Docker | 任意较新版本 | 本地 PostgreSQL、集成测试（Testcontainers）、Langfuse |
| Node.js | 22 | 前端 |
| Python + [uv](https://docs.astral.sh/uv/) | 3.12+ | Agent 服务和评测框架 |

不想装 Docker 的话，也可以用本机 PostgreSQL 16，建库 `kurumi`、账号 `kurumi/kurumi`。

## 启动

```bash
docker compose up -d                  # PostgreSQL
./mvnw spring-boot:run                # 后端 http://localhost:8080，dev profile 自动建表并装入演示数据
cd frontend && npm ci && npm run dev  # 前端 http://localhost:5173
```

演示账号：`demo@kurumi.local / demo123`（普通用户），`admin@kurumi.local / admin123`（管理员）。

## 环境变量

| 变量 | 说明 | 默认值 |
|---|---|---|
| `DB_URL` / `DB_USERNAME` / `DB_PASSWORD` | 数据库连接 | `localhost:5432/kurumi`，kurumi / kurumi |
| `JWT_SECRET` | 令牌签名密钥，至少 32 字节；非 dev 环境必填 | dev 下有一个不安全的固定值 |
| `CORS_ALLOWED_ORIGINS` | 允许跨域的前端地址，逗号分隔 | `http://localhost:5173` |
| `AGENT_SERVICE_TOKEN` | Agent 内部接口的服务令牌，至少 32 字节；Agent 服务配同一个值。不配时内部接口拒绝所有请求 | dev 下有一个不安全的固定值 |
| `SPRING_PROFILES_ACTIVE` | 设成 dev 以外的值时，不装演示数据、不开放 OpenAPI | `dev` |

### Agent 服务

`agent/` 下的 Python 服务读这些变量，启动方法见 [agent/README.md](../agent/README.md#agent-服务)。

| 变量 | 说明 | 默认值 |
|---|---|---|
| `KURUMI_API_URL` | Java 后端地址，Agent 调它的 `/internal/agent/v1/*` | `http://localhost:8080` |
| `AGENT_SERVICE_TOKEN` | 和后端配同一个值，至少 32 字节 | 必填 |
| `JWT_SECRET` | 和后端配同一个值，用来校验用户的 JWT | 必填 |
| `MODEL_BASE_URL` / `MODEL_NAME` | 模型接口地址和模型 ID | `https://api.deepseek.com` / `deepseek-flash` |
| `DEEPSEEK_API_KEY` | 模型的 Key，只放在 Agent 服务的环境变量里 | 必填 |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` / `LANGFUSE_HOST` | 链路追踪，三项都配了才启用 | 不启用 |
| `AGENT_DAILY_TOKENS_USER` / `AGENT_DAILY_TOKENS_ADMIN` | 每用户每日 token 额度 | `200000` / `1000000` |
| `AGENT_REQUESTS_PER_MINUTE` | 每用户每分钟请求数 | `10` |
| `PROMPT_OVERRIDE_<名称>` | 紧急回滚提示词版本，例如 `PROMPT_OVERRIDE_SYSTEM=1` | 用 `registry.yaml` 的版本 |

## 测试

```bash
./mvnw verify                         # 后端：单元测试 + 集成测试（*IT）
```

- 编译前要先有 PostgreSQL：jOOQ 代码从迁移后的表结构生成，默认连 `docker compose` 起的库。
  连别的库用 `-Djooq.codegen.url=… -Djooq.codegen.user=… -Djooq.codegen.password=…`，见 [database.md](database.md#jooq)。

- 集成测试默认用 Testcontainers 启动 PostgreSQL。没有 Docker 时，指向一个**空库**：
  `TEST_DB_URL=jdbc:postgresql://localhost:5432/kurumi_test ./mvnw verify`
- 每个测试方法都在事务里执行，结束后回滚，不会留下数据。
- 只跑一个测试类：`./mvnw verify -Dit.test=AccessControlIT`

前端：

```bash
cd frontend
npm run build-only                    # 构建
npm run check-baseline                # 类型错误和 lint 错误不能超过 quality-baseline.json
```

前端还有存量的类型错误和 lint 错误。CI 按基线卡住：数量只能减少。修掉一些后，把 `quality-baseline.json` 里的数字改小，一起提交。

评测框架见 [agent/README.md](../agent/README.md)。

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

## CI

`.github/workflows/ci.yml`，每个 PR 都跑：

| Job | 内容 |
|---|---|
| 后端 | `./mvnw verify`，包含 OpenAPI 是否过期的检查；起一个 PostgreSQL 服务容器给 jOOQ 代码生成用 |
| 前端 | 构建 + 质量基线 |
| Agent 评测框架 | `ruff`、用例检查（含在 PostgreSQL 上装载 fixture）、pytest（含工具目录和内部接口契约的一致性检查） |
| Agent 端到端冒烟评测 | 打包 Java，起 Java 和 Agent 服务，用真实模型跑冒烟用例（`agent/evals/e2e.sh`）；红队用例必须全部通过。需要 Actions secret `DEEPSEEK_API_KEY`，没配时跳过 |

## 链路追踪（Langfuse）

Agent 服务配了 `LANGFUSE_*` 三个变量后启用。部署方法见 `deploy/langfuse/docker-compose.yml` 文件头：复制 `.env.example` 为 `.env`，填好随机密钥，然后执行 `docker compose up -d`。

## 常见问题

**`./mvnw: Permission denied`**：文件丢了可执行权限，执行 `chmod +x mvnw`。

**`npm ci` 卡住或连不上 `registry.npmmirror.com`**：锁文件里的下载地址是国内镜像。在国外网络下改用官方源：

```bash
npm ci --registry=https://registry.npmjs.org/ --replace-registry-host=always
```

**编译报 `Connection to localhost:5432 refused`**：jOOQ 代码生成连不上数据库。先 `docker compose up -d`，或用 `-Djooq.codegen.url` 指向别的库。

**实体字段查出来是 null**：多半是 snake_case 字段没有映射，见 [database.md](database.md#持久层)。

**`could not determine data type of parameter`**：SQL 里用了 `CONCAT(#{x})`，改成 `||`。

**改了已合并的迁移后启动失败**：Flyway 的 checksum 校验不过。改回原样，另写一个新迁移。
