# 数据库

PostgreSQL 16，业务表都在 `biz` schema，表结构只由 Flyway 迁移管理。选型理由见 [ADR 0001](adr/0001-postgresql.md)。

## 目录

| 路径 | 内容 | 哪些环境加载 |
|---|---|---|
| `src/main/resources/db/migration/V{n}__说明.sql` | 表结构迁移 | 所有环境 |
| `src/main/resources/db/demo/afterMigrate.sql` | 演示账号和行情假数据，由 `db/gen_demo_data.py` 生成 | 只有 dev |
| `src/main/resources/db/demo/afterMigrate__stock_search_terms.sql` | 股票搜索词（别名、拼音），由 `db/gen_stock_search_terms.py` 生成 | 只有 dev |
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
- 行情是随机生成的假数据，直接写进 `market_bar_1d`（最近 180 天）、`market_bar_1m`（最近两个工作日的 A 股交易时段，每分钟一根）和 `latest_quote`，不经过 `market_tick`，只有工作日。只有 000001、600519、000858、601318、300750、600036、002594、688018 有行情；分时是一天多以前生成的，下次启动时重新生成。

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

## 行情（tick）

逐笔行情写入 `market_tick`，每只股票的最新成交写入 `latest_quote`，1 分钟线和日线写入 `market_bar_1m`、`market_bar_1d`，设计见 [ADR 0008](adr/0008-market-data-replay-and-tick-store.md)。行情页的旧接口和 Agent 内部接口都读这些表（`MarketDataReader`，ADR 0011）；旧表 `stock_data_realtime`、`stock_data_history` 已经没有读写方，等删表的迁移。

市价单和挂单撮合的价格只读 `latest_quote`（`QuoteService`，[ADR 0009](adr/0009-server-side-pricing-from-latest-quote.md)），dev 和生产一样。

读接口对外的时间按 `app.marketdata.zone`（默认 `Asia/Shanghai`）换算成不带时区的本地时间；表里存的都是 UTC。

| 表 | 内容 | 注意 |
|---|---|---|
| `market_tick` | 逐笔成交，主键 `(symbol, ts, seq)` | 按 `ts` 每天（UTC）一个分区，分区名 `market_tick_pYYYYMMDD`。查询要带 `ts` 范围，才能只扫相关的分区 |
| `latest_quote` | 每只股票一行最新成交 | 和 `market_tick` 在同一事务里更新，只会往前走 |
| `market_bar_1m` | 1 分钟线，主键 `(symbol, bucket)`，`bucket` 是这一分钟的开始（UTC） | 和 `market_tick` 在同一事务里增量更新，见 [ADR 0010](adr/0010-incremental-bars-in-tick-write.md) |
| `market_bar_1d` | 日线，主键 `(symbol, trade_date)`，按 UTC 日期 | 同上；逐笔过了保留期被删掉后，K 线照样保留 |

- 分区由 `market_tick_ensure_partition(date)` 创建，写入时缺哪天建哪天；`market_tick_drop_partitions_before(date)` 删除旧分区。不要手工 `CREATE TABLE … PARTITION OF`。
- 实测 200 万笔约占 300 MB（含主键索引），约 150 字节/笔。按 A 股全市场每天 2400 万笔算，大约每天 3.6 GB，默认保留 7 天。
- 写这些表的只有两处：回放直写模式下的 `MarketDataReplayRunner`，和打开 Kafka 后**消费并写库**的 `KafkaTickConsumer`（两者都只调用同一个 `TickWriter`，[ADR 0021](adr/0021-kafka-and-rocketmq.md)）。没有对外的写接口。逐笔先用 JDBC `COPY` 写进临时表（ADR 0008），再用一条带 CTE 的 SQL 写入 `market_tick` 并合并进两张 K 线表（ADR 0010）。
- K 线只累加真正新写入的成交，去重靠 `market_tick` 的主键，所以**在逐笔保留期内**重放、重试不会重复计数。分区过期被删掉以后，再用 `speed=0` 导入同一批原始时间的数据，这些成交会被当成新的再累加一次；导入历史数据要像 ADR 0008 说的那样把保留天数设成 0。`speed>0` 的回放每次都把时间平移到「现在」，不受影响。开盘、收盘按 `(ts, seq)` 取最早、最晚的那笔，乱序到达也一样。`volume`、`turnover` 是不限精度的 `NUMERIC`，VWAP = `turnover / volume`。
- 不要手工往 `market_tick` 插数据或删数据：K 线不会跟着变。

回放文件的格式（规范化之后的格式，与厂商无关；各家数据先用 `tools/marketdata/convert.py` 转换成这个格式，见 [development.md](development.md#准备回放数据)）：

```
ts,symbol,seq,price,size,side
2026-10-27T13:30:00.000123Z,AAPL,1,227.5,100,B
2026-10-27T13:30:00.000456Z,MSFT,2,415.12,0.5,
```

| 列 | 要求 |
|---|---|
| `ts` | ISO-8601 UTC 时间，最多到纳秒；整个文件按 `ts` 非递减排列 |
| `symbol` | 1～32 位，只能是字母、数字和 `._:/-` |
| `seq` | 整数，数据源里的成交序号；同一 `symbol` 同一 `ts` 下不能重复 |
| `price`、`size` | 大于 0，最多 8 位小数 |
| `side` | 主动方：`B` 买、`S` 卖，未知时留空 |

第一行必须是表头；文件名以 `.gz` 结尾时按 gzip 读取。格式错误时回放会停止，日志里带文件名和行号。

## 资金：冻结与流水

设计见 [ADR 0025](adr/0025-funds-freeze-ledger-quote-freshness.md)，追问和证据见 [cases/funds-integrity.md](cases/funds-integrity.md)。

| 表 / 列 | 内容 | 注意 |
|---|---|---|
| `user_assets.account_balance` | 可用余额：现在能花的钱 | 含义没变。只能通过 `FundsService` 修改 |
| `user_assets.frozen_balance` | 限价买单冻结的钱 | `CHECK (frozen_balance >= 0)`。总资产 = 可用 + 冻结 + 持仓市值 |
| `pending_orders.frozen_amount` | 这张挂单冻结了多少（限价 × 数量） | 卖单为 `NULL`；V14 之前下的买单也为 `NULL`，按原来的方式在成交时扣可用余额 |
| `account_ledger` | 只追加的资金流水，一行是一次余额变动 | 和余额的 UPDATE 在同一个事务里写；`balance_after` / `frozen_after` 是这一行写完之后的余额 |

- **不变量**：对任何账户，`sum(amount) = account_balance`，`sum(frozen_delta) = frozen_balance`。账户被删除时会补一行把合计冲到 0。
- **对账**：`FundsService.reconcile()` 一条 SQL 找出对不上的账户；`FundsReconciler` 每 5 分钟跑一次，结果在指标 `kurumi.funds.reconcile.mismatches` 和 ERROR 日志里。只报告，不修复。
- **不要绕过 `FundsService` 改余额**，包括手工 UPDATE：改了余额没有流水，对账会报。测试和种子数据直接 INSERT 账户时，要同时插一行 `opening` 流水（见 `TestData.asset`、`db/demo/afterMigrate.sql`）。
- 流水和成交记录之间没有外键：`buy` / `sell` 行带 `symbol`，挂单成交的还带 `pending_order_id`，市价单的两个 ID 都没有。按用户汇总能和 `trade_records` 对上（`FundsIntegrityIT.everyBalanceChangeHasALedgerEntry`），逐笔对应要靠时间和金额。
- 流水不清理，也没有分区；一笔限价买单从下单到成交是 3 行。

## 业务事件与站内通知（消息）

交易完成后的业务事件走 PostgreSQL Outbox + RocketMQ，设计见 [ADR 0021](adr/0021-kafka-and-rocketmq.md)。三张表都在 `biz` schema。

| 表 | 内容 | 注意 |
|---|---|---|
| `outbox_event` | 待发布/已发布的业务事件，主键 `event_id` | 和下单、成交、撤单在**同一个事务**里写入；`event_id` 确定性生成（`order:{orderId}:placed|filled|cancelled`），重复写被主键挡住。`payload` 是 JSONB，存供两种传输分发的完整事件体；`trace_parent`（可空）存记录事件时的 W3C 上下文，发布器写进 RocketMQ 用户属性，消费端据此接续 trace（[ADR 0022](adr/0022-message-trace-propagation.md)） |
| `consumed_event` | 每个消费组已处理过的事件，主键 `(consumer_group, event_id)` | 消费者在自己的事务里先 `INSERT … ON CONFLICT DO NOTHING`，插不进去就是重复投递，直接返回消费成功 |
| `user_notification` | 站内通知，`(user_id, event_id)` 唯一 | 只由通知消费者写，读接口是 `/api/notifications` |
| `user_trade_stat` | 个人每日交易统计，主键 `(user_id, stat_date, symbol)` | 只由统计消费者（第二个消费组）写，读接口是 `/api/stats/me/trade-daily`；只增不减的计数器，`OrderPlaced` → `placed_count`、`OrderFilled` → `filled_count` / `filled_quantity` / `filled_amount`、`OrderCancelled` → `cancelled_count`（[ADR 0023](adr/0023-mq-closed-loop.md)） |

- 发布器每轮先在短事务里取 `status = 'pending'` 且 `next_attempt_at <= now()` 的行（`ORDER BY created_at, event_id`，`FOR UPDATE SKIP LOCKED`），把 `next_attempt_at` 推到租约到期作为「已认领」，提交后**在事务外**逐条发送，避免把 broker 的远程调用放进数据库事务；进程内两个处理器都成功或 broker 确认后写 `published` 和 `published_at`；失败写 `attempts + 1` 和 `last_error`，第 n 次失败后等 `2^n` 秒再试（上限 5 分钟）。
- 发送成功但标记之前进程崩溃，下次会重发同一个 `event_id`：消费端的 `consumed_event` 和 `user_notification` 的唯一键保证只生效一次。
- 默认不用 broker：`MESSAGING_EVENTS_ENABLED=true`，发布器驱动进程内的同一套通知/统计处理器；启用 RocketMQ 时退出进程内路径（[ADR 0026](adr/0026-default-outbox-in-process-consumers.md)）。
- `business_event_v1` 上现在有两个消费组（[ADR 0023](adr/0023-mq-closed-loop.md)）：通知组 `kurumi-notification-consumer`（只订阅 `OrderFilled` / `OrderCancelled`）和统计组 `kurumi-stats-consumer`（订阅 `OrderPlaced` / `OrderFilled` / `OrderCancelled`）。`consumed_event` 的主键以消费组打头，所以两个组各记各的账本、各自去重互不影响；同一个事件被两个组各处理一次是设计如此，处理器必须声明自己属于哪个组。
- 统计组第一次启动按 `CONSUME_FROM_FIRST_OFFSET` 从 broker 上**还保留着的**最早消息开始消费（RocketMQ 默认保留 72 小时），更早的事件不会进统计；这张表**不做历史回填**，累积值由消费进度决定。
- `user_trade_stat` 是消息驱动的派生数据，**不是对账口径**：Outbox 重试次数用完、不再自动发送的事件（`countExhausted` 那部分）永远不会计入；消费积压时数字滞后。查询现存成交明细使用 `trade_records`，但它可编辑/删除，不是不可变历史。不提供完整重建入口：`trade_orders` / `pending_orders` 没有撤单时间且可删除，资金流水不覆盖卖单下单/撤单，Outbox 已发布事件 7 天后清理，消费账本也不保存载荷。来源逐项核实见 [ADR 0026](adr/0026-default-outbox-in-process-consumers.md)。恢复应使用包含统计、Outbox、消费账本的同一数据库快照，不可只清空统计重放剩余事件。
- `consumed_event` 按 `app.messaging.rocketmq.consumed-retention`（默认 7 天，下限 1 天）由消费端定期删掉：去重只需要覆盖同一事件还可能被再投递的窗口，broker 默认只保留 72 小时的消息。超过保留期且对应 Outbox 行已不存在时才删：pending 可能停留很久，不能先删已处理但未标记事件的去重凭据。按 `consumed_at` 删、这一列没有索引——表的大小被保留期限住，每小时扫一遍的代价很小，不值得为它改表结构。
- 已发布的行按 `app.messaging.rocketmq.published-retention`（默认 7 天）由发布器顺手删掉；`pending` 行不会被清理，积压要靠指标和日志看。
- 事件体是跨进程契约：字段只增不改，`schemaVersion` 随事件发出去。不要往 `outbox_event` 手工插业务事件来「补数据」——事件应该由业务事务产生。

## 股票搜索词（V16）

`search_stocks` 按代码、名称、别名、拼音搜索股票，决策和排序规则见 [ADR 0030](adr/0030-stock-search-terms-and-pg-trgm.md)。

- `stock_search_term(stock_number, kind, term)`：`kind` 是 `alias`（俗称、简称）、`pinyin`（名称全拼）、`initials`（拼音首字母）。`term` 入库前要归一化：NFKC、小写、去空白，和 `StockSearchQuery` 对查询词做的处理一致，否则匹配不上。
- 删除 `stock_info` 里的股票时，它的搜索词跟着删除（外键 `ON DELETE CASCADE`）。
- 没有搜索词的股票仍然能按代码和名称查到。
- **数据怎么来**：拼音全拼和首字母由 `db/gen_stock_search_terms.py` 从股票名称生成（去掉 `*ST`、`-U`、末尾的 `A`/`B` 等标记后再转）；俗称手工维护在 `db/stock_aliases.csv`。
  - dev：脚本读 `afterMigrate.sql` 里的股票列表，生成 `afterMigrate__stock_search_terms.sql`，启动时在 `afterMigrate.sql` 之后执行。改了别名或股票列表后重新生成并提交：

    ```bash
    uv run --with pypinyin==0.55.0 python3 db/gen_stock_search_terms.py
    ```

  - 其他环境：加 `--db-url … --output …` 从现成的库读 `stock_info`，生成的 SQL 自己执行（用法见脚本开头）。连接串里不要写密码，用 `~/.pgpass` 或 `PGPASSWORD`。
  - 生成的 SQL 可以重复执行，要在 `stock_info` 写入之后执行。新增股票、股票改名后重新生成并执行：旧名称的拼音会被删掉。别名只增不删，从文件里去掉的别名要自己到库里删。
  - 多音字读错时不要改生成结果，在 `db/stock_aliases.csv` 里给这只股票补一行正确的拼音，`kind` 写 `pinyin` 或 `initials`（例：重药控股 `chongyaokonggu`）。它们和生成的拼音同等对待；只有 `kind` 留空的别名才要求不指向别的股票。
  - 脚本的单测：`uv run --with pypinyin==0.55.0 python3 -m unittest discover -s db -v`。
- **pg_trgm 扩展**装在 `public`。SQL 里要写全名：`public.gin_trgm_ops`、`public.similarity(...)`、`OPERATOR(public.%)`，因为运行时的 `search_path` 只有 `biz`。库的所有者可以直接安装（trusted 扩展），不需要超级用户。
- 库里**已经装过 pg_trgm 但不在 `public`** 时，V16 会在建索引那一步失败（找不到 `public.gin_trgm_ops`）。迁移不会替你移动扩展，先确认没有别的对象依赖它所在的 schema，再手动执行 `ALTER EXTENSION pg_trgm SET SCHEMA public`，然后重跑迁移。
- **数据库的 `lc_ctype` 不能是 `C` / `POSIX`**：那样中文字符不产生三元组，中文错别字的模糊匹配会失效。用 `SELECT datctype FROM pg_database WHERE datname = current_database()` 查看。

## Agent 任务授权（V15）

`agent_task_grant`（`biz` schema，Java 拥有）记录「某个 Agent 任务被授权读某个用户的数据到什么时候」（[ADR 0029](adr/0029-agent-single-instance-recovery.md)）：`grant_id`、`user_id`、`task_id`、`delegation_jti`（唯一约束，同时是委托换取的防重放记录）、`scopes`（只会是 `agent:read`、`agent:memory` 的子集）、`not_after`（签发委托时登录 JWT 的到期时间）、`revoked_at`、`created_at`。表里没有任何令牌。到期的行每分钟由 `AgentTaskGrantService` 清理。

Agent 侧只有引用：`agent_runtime.task_projection.grant_id`、`grant_not_after`（V2，`python -m app.journal_migrate`），撤销成功后 `grant_id` 置空。

## Agent 的 checkpoint 与恢复状态（`agent_runtime`，V3）

仍由 `python -m app.journal_migrate` 迁移，不进 Java 的 Flyway / jOOQ（[ADR 0029](adr/0029-agent-single-instance-recovery.md)）。

- **`task_projection` 新增列**：`epoch`（取得租约时 +1，所有写入带 `WHERE epoch = :mine`）、`recover_count`（已自动恢复次数，上限 2）、`cancel_requested`（取消标志，停机期间的取消靠它）、`deadline_at`（任务墙钟截止）、`fingerprint`（模型与提示词版本指纹，不一致不恢复）、`username`、`is_admin`（恢复时重建身份，令牌从 grant 续签，库里没有）。
- **`turn_event` 新增事件种类**：`checkpoint_committed`（引用一个 checkpoint，恢复只信任被引用的）、`attempt_open` / `attempt_close`（每次模型、工具、检索调用，close 带用量）、`task_recovered`、`final`（终结消息，`(task_id)` 上有唯一部分索引 `runtime_one_final`，保证只有一条）、`tool_write_requested` / `tool_write_result`（写工具恢复时不重放的依据，P4 才会真正出现）。`turn.completed` 也有唯一部分索引：恢复后重新生成会覆盖，不会在会话历史里留两份。
- **LangGraph saver 的表**（`checkpoints`、`checkpoint_blobs`、`checkpoint_writes`、`checkpoint_migrations`）：DDL 含 `CREATE INDEX CONCURRENTLY`，只能由 `journal_migrate` 调 saver 自己的 `setup()` 在自动提交连接上创建，**不是 Flyway 或事务脚本**。运行账号只授 DML（见 `deploy/app/seed/runtime_grants.sql`），启动时校验 `checkpoint_migrations` 的版本与锁定的 `langgraph-checkpoint-postgres` 一致，不一致拒绝启动、不自动升级。审计账号不授权：checkpoint 里有业务数据快照。
- **保留与清理**：thread_id 就是 task_id。任务进入终态的同一事务里删除其 thread；未终态任务的 thread 与 1 天业务快照保留期对齐，到期由每分钟的清理任务删除；任务行已不存在的孤儿 thread 一并删；删除会话时在同一事务里级联删除其下所有任务的 thread。

## Agent 的用户日额度（`agent_runtime.usage_daily`，V4）

仍由 `python -m app.journal_migrate` 迁移（[ADR 0029](adr/0029-agent-single-instance-recovery.md) F3）。主键 `(user_id, day)`：

| 列 | 含义 |
|---|---|
| `day` | 北京时间（Asia/Shanghai，固定 +08:00）的自然日，由 Agent 算好传入，不用数据库时区 |
| `tokens` | 已结算的 token（输入 + 输出） |
| `reserved_tokens` | 模型调用前预留、还没结算的单次响应上限 |

- **预留与结算**：每次模型调用前，一条条件 `UPDATE`（行锁）判断 `tokens + reserved_tokens < 额度` 并加上预留，没有余量就不发请求；调用后同一条 `UPDATE` 扣掉预留、加上实际用量。并发的调用在行锁上逐个判断，不会一起越过上限；只差一点的最后一笔最多越过额度一个预留量（输入 token 调用前未知）。准入读 `tokens + reserved_tokens`。
- **未结算的预留**：进程在调用中间死掉，预留会留在库里。新实例取得租约后（此刻不会有别的实例）统一把 `reserved_tokens` 按上限转成 `tokens`，宁可多记；所以重启后不清零，也不会重复计。
- **保留与清理**：只存用户日额度，任务用量在任务快照和 `attempt_close` 事件里。超过 7 天的行由每分钟的清理任务删除；行不属于任何会话，删除会话不会清零额度。运行账号授 DML，审计账号不授权。
- 只在 Agent 配了 `AGENT_DB_URL` 时用这张表；没有持久库的测试应用用进程内计数。频率限制（10 次/分钟）和熔断仍在进程内存里，重启归零。

## 规划中的表（P1 起）

Agent 的待确认操作、审计日志也放在 `biz` schema，因为真正执行写操作的是 Java。表结构见 [agent/design.md](agent/design.md)。用户日 token 额度不在此列，它属于 `agent_runtime`（见上）。
