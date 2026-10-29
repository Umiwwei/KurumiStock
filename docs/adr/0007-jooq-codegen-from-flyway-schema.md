# 0007. jOOQ 代码在构建时从一个专用 schema 生成，不用 Testcontainers 插件

- 状态：已接受
- 日期：2026-10-29

## 背景

ADR 0004 定了新代码用 jOOQ，代码从 Flyway 迁移后的表结构生成、不提交进仓库。设计方案里写的做法是「构建时用 Testcontainers 启动 PostgreSQL，跑完 Flyway 后生成」，对应的现成插件是 `testcontainers-jooq-codegen-maven-plugin`。P1 接入时发现：

- 这个插件最新版是 0.0.4，长期没有更新，依赖的是 Testcontainers 1.x 和旧版 Flyway；我们用的是 Testcontainers 2.0、Flyway 12、jOOQ 3.21，版本对不上，覆盖依赖版本也不保证能用。
- 插件只能用 Docker 起库。没有 Docker 的环境（部分开发机、云端开发容器）完全没法编译，而集成测试至少还能用 `TEST_DB_URL` 指向一个现成的库。
- jOOQ 自带的 `DDLDatabase`（不连数据库，直接解析 SQL 文件）解析不了 PL/pgSQL 函数和触发器，以后用到 pgvector、JSONB 运算符也会出问题。

## 决策

- 构建的 `generate-sources` 阶段用官方插件分两步：`flyway-maven-plugin` 先 `clean` 再 `migrate`，把 `src/main/resources/db/migration` 跑进一个专用 schema（默认 `jooq_codegen`）；`jooq-codegen-maven` 再从这个 schema 生成代码到 `target/generated-sources/jooq`。
- 生成的代码不带 schema 名（`outputSchemaToDefault`），运行时由连接串里的 `currentSchema=biz` 决定，所以代码生成用哪个 schema 不影响运行。
- 连接默认是本地 `docker compose` 起的库（`localhost:5432/kurumi`，kurumi/kurumi），可以用 `-Djooq.codegen.url=… -Djooq.codegen.user=… -Djooq.codegen.password=…` 覆盖。CI 的后端 Job 起一个同样配置的 PostgreSQL 服务容器。
- `clean` 只作用于这个专用 schema，不会碰 `biz`。

## 考虑过的其他方案

- `testcontainers-jooq-codegen-maven-plugin`：见背景，版本过旧且离不开 Docker。
- 自己写一个小程序（启动 Testcontainers、跑 Flyway、调用 jOOQ 的 `GenerationTool`）在构建时执行：能做到，但要在 `generate-sources` 之前编译这段程序，构建配置会复杂很多。
- 把生成的代码提交进仓库：不需要数据库就能编译，但每次改迁移都要记得重新生成，评审时还会混进大量生成代码。
- `DDLDatabase`：见背景。

## 后果

- 编译需要一个能连上的 PostgreSQL。本地开发本来就要先 `docker compose up -d`；没有 Docker 时用本机 PostgreSQL，或用 `-Djooq.codegen.url` 指向任意一个可以建 schema 的库。
- 每次构建都会重建 `jooq_codegen` schema，几秒钟；迁移文件改了、或者有人本地改过未合并的迁移，都不会因为 checksum 不一致而失败。
- 集成测试照旧用 Testcontainers（或 `TEST_DB_URL`），和代码生成用的库互不影响。
