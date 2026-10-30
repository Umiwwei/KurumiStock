# 数据库

PostgreSQL 16，业务表都在 `biz` schema，表结构只由 Flyway 迁移管理。选型理由见 [ADR 0001](adr/0001-postgresql.md)。

## 目录

| 路径 | 内容 | 哪些环境加载 |
|---|---|---|
| `src/main/resources/db/migration/V{n}__说明.sql` | 表结构迁移 | 所有环境 |
| `src/main/resources/db/demo/afterMigrate.sql` | 演示账号和行情假数据，由 `db/gen_demo_data.py` 生成 | 只有 dev |
| `agent/evals/fixtures/` | 评测用例的初始数据 | 只有评测 |

## 连接

```
DB_URL=jdbc:postgresql://localhost:5432/kurumi?currentSchema=biz&stringtype=unspecified
DB_USERNAME=kurumi
DB_PASSWORD=kurumi
```

`stringtype=unspecified` 让 JDBC 把字符串参数交给 PostgreSQL 推断类型。旧代码有不少用字符串传时间、数字的地方，去掉这个参数会报类型错误。

## 写迁移

- 新建文件 `V{下一个编号}__简短说明.sql`，例如 `V2__agent_audit.sql`。**已经合并到 main 的迁移不能再改**：Flyway 会校验 checksum，改了的话已部署的库会启动失败。要修正就再写一个新迁移。
- 新表的时间列用 `TIMESTAMPTZ`。旧表沿用 `TIMESTAMP`（不带时区），与实体里的 `LocalDateTime` 保持一致。
- 新表、新列一律用 snake_case。旧表里有未加引号的驼峰列名（如 `userId`），PostgreSQL 会把它们折叠成小写，查询时照常写就行，不要加引号。
- 有更新时间的表，用 `set_update_time()` 触发器维护 `update_time`（`V1__baseline.sql` 里有例子）。
- 迁移写完后跑一遍 `./mvnw verify`：集成测试会在空库上执行全部迁移。

## 演示数据

- dev profile 每次启动执行 `afterMigrate.sql`，所以里面的语句必须幂等（`ON CONFLICT DO NOTHING` 等）。
- 不要手改 `afterMigrate.sql`：改 `db/gen_demo_data.py`，然后运行 `python3 db/gen_demo_data.py` 重新生成（需要 `pip install bcrypt`）。
- 演示账号：`admin@kurumi.local / admin123`（管理员），`demo@kurumi.local / demo123`。
- 行情是随机生成的假数据，只有 000001、600519、000858、601318、300750、600036、002594、688018 有行情。

## 持久层

现有代码用 MyBatis-Plus 加注解 SQL。新代码用 jOOQ，旧代码逐步迁移（[ADR 0004](adr/0004-jooq-for-new-code.md)）。
同一个模块里不混用两种写法：Agent 内部接口（`agent` 包）只用 jOOQ。

### jOOQ

代码在构建时生成，不提交进仓库（[ADR 0007](adr/0007-jooq-codegen-from-flyway-schema.md)）：

1. `generate-sources` 阶段，`flyway-maven-plugin` 把 `db/migration` 跑进专用 schema `jooq_codegen`（每次先 clean，只动这个 schema）。
2. `jooq-codegen-maven` 从这个 schema 生成 `com.xinwei.kurumistock.jooq` 包，在 `target/generated-sources/jooq`。
3. 生成的代码不带 schema 名，运行时按连接串的 `currentSchema=biz` 查 `biz` 里的表。

所以**编译需要一个能连上的 PostgreSQL**，默认是 `docker compose up -d` 起的库（`localhost:5432/kurumi`，kurumi/kurumi）。连别的库：

```bash
./mvnw verify -Djooq.codegen.url=jdbc:postgresql://host:5432/db -Djooq.codegen.user=u -Djooq.codegen.password=p
```

改了迁移之后重新编译一次，生成代码就跟着更新；IDE 里找不到 `com.xinwei.kurumistock.jooq` 时先跑 `./mvnw generate-sources`。

写 jOOQ 时注意：

- 模糊查询用 `contains` / `containsIgnoreCase` / `startsWith`，jOOQ 会转义 `%` 和 `_`；不要自己拼 `like("%" + q + "%")`。
- 旧表的时间列是 `TIMESTAMP`，生成的类型是 `LocalDateTime`。

写 MyBatis SQL 时注意：

- `map-underscore-to-camel-case` 已打开，`user_id` 会自动映射到 `userId`。但旧实体里有一些 snake_case 字段（如 `WxUser.user_id`、`ProjectTodo.parent_Id`），这些**不会**自动映射，要写 `@Results` 显式声明，否则字段静默为 null。
- 拼接模糊查询用 `'%' || #{x} || '%'`，不要用 `CONCAT(...)`：PostgreSQL 推断不出参数类型。
- 更新、删除用户数据的 SQL 一律带 `AND user_id = #{userId}`，见 [security.md](security.md)。
- 每个 Mapper 至少要有一条集成测试（`src/test/java/.../mapper/*IT.java`），跑在真实 PostgreSQL 上。

## 规划中的表（P1 起）

Agent 的待确认操作、审计日志、用量统计也放在 `biz` schema，因为真正执行写操作的是 Java。表结构见 [agent/design.md](agent/design.md)。
