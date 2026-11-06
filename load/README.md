# 压测

用 [k6](https://k6.io/) 压 Java 后端和 Agent。`run.sh` 起一套独立环境，跑完核对账目并全部清理，不碰开发库，也不调用真实模型。

## 跑法

```bash
brew install k6
```

```bash
load/run.sh                                 # Java + Agent 基线，各 5 分钟
```

```bash
RATE=100 DURATION=10m load/run.sh backend   # 只压 Java，每秒 100 个请求
```

```bash
AGENT_RATE=10 load/run.sh agent             # 只压 Agent，每秒 10 轮对话
```

| 变量 | 说明 | 默认值 |
|---|---|---|
| `RATE` | Java 每秒请求数 | `20` |
| `WORKLOAD` | `mixed` 为原混合负载，`assets` 只读取资产并核对固定估值，不产生交易 | `mixed` |
| `AGENT_RATE` | Agent 每秒对话轮数 | `2` |
| `DURATION` | 每个场景的时长 | `5m` |
| `USERS` | 压测账号数 | `100` |
| `HOLDINGS` | 每个账号初始持仓种类数，每种 10 股；不能超过演示行情的股票数（目前 8 种） | `8` |
| `WARMUP_REQUESTS` | assets 场景在 setup 额外执行的预热请求数，不计入接口延迟和业务请求数；SQL 统计包含预热 | `0` |
| `LOAD_JAR` / `APP_REVISION` | 显式运行另一个构建产物时，同时注明其来源提交；清单记录实际 jar 哈希和 `runtime_commit` | 不设 |
| `JVM_HEAP` | Java 堆大小 | `1g` |
| `SKIP_BUILD` | 设成 `1` 时不重新打包，用现成的 jar | 不设 |

需要 k6、Docker、uv、JDK 21、Python 3.10+。任一阈值不达标、业务检查失败、报告缺失或账目不一致时退出码非 0，结果仍然保留。
假模型耗时变量未设置或为空时用默认值；等待时间必须非负、文本 chunk 数必须大于 0。
存在多个可执行 jar 时会拒绝启动，请先 `./mvnw clean package -DskipTests` 清理旧产物。

每次使用独立的 Compose project，并在启动前检查端口；不会清理其他运行的环境。
并行运行时需分别设置 `LOAD_DB_PORT`、`JAVA_PORT`、`JAVA_MGMT_PORT`、`AGENT_PORT`、`MOCK_PORT`。
短测可以用 `DURATION=20s load/run.sh`；后端至少要跑满 100 次迭代，才能覆盖全部接口和交易。

## 文件

| 文件 | 内容 |
|---|---|
| `run.sh` | 起环境、跑 k6、核对账目、清理 |
| `backend.js` | Java 混合负载：行情 70%、资产和持仓 20%、新闻 5%、市价单 5% |
| `agent.js` | 对话负载：一半纯文本，一半先调一次 `get_account` |
| `sse.mjs`、`test_sse.mjs` | 工具结果断言使用的 SSE 解析与 Node 标准库测试 |
| `mock_llm.py` | 假模型，耗时用 `MOCK_FIRST_CHUNK_MS`、`MOCK_CHUNK_MS`、`MOCK_CHUNKS` 调 |
| `seed.sql` | 压测账号 `load_0001` 起，每人 100 万初始现金及指定种类的持仓；固定最新价，保存起始账目快照 |
| `check_ledger.sql` | 用起始快照 + 成交记录核对余额和持仓，检查账户缺失与负数 |
| `report.py`、`test_report.py` | 汇总与门禁；缺失数据、重复对账字段、失败检查不得报告通过 |
| `docker-compose.yml` | 独立的 PostgreSQL，端口 `15440`，开了 `pg_stat_statements` |

结果在 `load/results/<时间>-<PID>/`（不提交）：

| 文件 | 内容 |
|---|---|
| `backend.txt`、`agent.txt`、`*-summary.json` | k6 结果 |
| `ledger.tsv` | 六项完整账目核对，后端模式必须实际产生成交 |
| `report.md`、`report.json` | 自动汇总的可读报告与机器可读结果 |
| `manifest.json`、`dataset.tsv` | 提交、脚本指纹、jar 指纹、工具版本、运行参数、模型耗时与数据行数 |
| `backend.exit`、`agent.exit` | k6 退出码，进程失败不能靠部分结果通过门禁 |
| `backend-sql.txt`、`agent-sql.txt` | 各场景总耗时最高的 15 条 SQL；场景前重置统计，仍含各自登录准备 |
| `resources.csv` | 每约 5 秒的 CPU 和内存；`ps %cpu` 是启动以来的平均值，Docker CPU 为采样值 |
| `java.log`、`agent.log`、`meta.txt` | 服务日志、运行参数、错误条数 |

重新汇总已有运行：`python3 load/report.py load/results/<运行目录>`。
工具自检：`python3 -m unittest discover -s load -v`、`node --test load/test_sse.mjs`，也纳入 CI。

## 比较口径

- 后端每 100 次迭代固定 50/20/10/10/5/5 的路由比例；Agent 按迭代序号交替纯文本与工具调用。
  账户与路由分开选取，避免账户和某一种业务绑定。买卖选择仍受 VU 调度与成功买入记录影响，报告不承诺完全相同的交易轨迹。
- 登录在 setup 执行，`phase=setup` 与业务 `phase=load` 分开；自动报告的请求数和错误率排除登录。
  k6 原始输出的全局 HTTP 数字仍包含登录，不能直接当业务吞吐。
- 初始现金、持仓数量、最新价格可复现；分时线的数值与日期仍来自 dev 演示数据，数据形状由 `dataset.tsv` 记录。
- 每次从空的独立库开始。用相同的账号数、持仓数、负载、时长、机器、版本和假模型耗时对比；预热与冷启动应单独标记。
- 每个场景至少重复三轮后再认定改进，保存全部结果并报告波动。当前阈值只是起步门禁，尚未确认成服务 SLO。
- `manifest.json` 记录是否复用了 jar；性能比较应优先重新构建，并核对 jar 指纹和源码版本。
- 原始输出可能包含业务日志，保持在忽略目录；只提交不含凭据和用户数据的整理后报告。

下一阶段的实验问题与验收标准见 [性能与可靠性推进计划](../docs/performance.md)。
新版工具的首轮测量见 [2026-11-06 参考基线](../docs/performance-baseline-2026-11-06.md)。
资产批量取价的初筛与预热配对结果见 [2026-11-07 实验报告](../docs/asset-valuation-experiment-2026-11-07.md)。

资产查询对照实验：`WORKLOAD=assets HOLDINGS=8 RATE=100 DURATION=30s load/run.sh backend`。
分别取 0、4、8 种持仓，各重复三轮；整个测量窗口不交易，持仓种类数保持不变。
每个响应都核对现金、市值和总资产，最后仍执行完整账目核对。此只读场景允许成交数为零。
该场景必须零成交；不允许与仅 Agent 的模式组合。期望值来自实际起始快照，并记录在 manifest。
比较稳定运行时，可加 `WARMUP_REQUESTS=15000`，让 JVM 与查询先预热；前后版本应交替运行并各重复三轮。
使用 `LOAD_JAR=/绝对路径/app.jar APP_REVISION=<来源提交>` 可在同一套压测脚本下轮换两个版本；
来源提交是调用方声明，复核时同时检查构建来源与 `jar_sha256`，不能只信标签。

## 初始探测（旧脚本）

2026-11-06，提交 `5ea0da6`，一台 8 核 Mac（Docker 分到 4 核、约 5.8 GB），k6 和被测服务在同一台机器上。

| 场景 | 负载 | 接口 | 平均 | p95 | p99 | 失败 |
|---|---|---|---|---|---|---|
| Java | 20 请求/秒，5 分钟，共 6001 次 | 行情 | 11.1 ms | 19.0 ms | 68.2 ms | 0 |
| | | 最近行情 | 12.8 ms | 24.3 ms | 62.2 ms | 0 |
| | | 资产 | 16.9 ms | 35.2 ms | 80.0 ms | 0 |
| | | 持仓 | 7.6 ms | 12.7 ms | 36.0 ms | 0 |
| | | 新闻分页 | 13.6 ms | 30.1 ms | 87.3 ms | 0 |
| | | 市价单（312 笔） | 23.5 ms | 40.9 ms | 74.0 ms | 0 |
| Agent | 2 轮/秒，5 分钟，共 601 轮 | 纯文本 | 950 ms | 962 ms | 1.01 s | 0 |
| | | 带工具调用 | 1.27 s | 1.30 s | 1.34 s | 0 |

- 假模型固定耗时：首个 chunk 前 300 ms，文本 30 个 chunk、间隔 20 ms。纯文本一轮的理论下限约 900 ms，带工具的再加 300 ms。
- 账目：312 笔成交，余额不一致、持仓不一致、负余额、负持仓都是 0。
- 资源：Java 堆固定 1 GB，RSS 约 1 GB；Agent RSS 约 124 MB。
- 日志：Java 和 Agent 都没有 ERROR。
- 数据库：总耗时最高的是分时 K 线查询（`market_bar_1m`），4229 次，平均 1 ms，最慢 58 ms。

这组数字用于确认基本链路可运行，不代表系统容量。该轮使用旧脚本、没有初始持仓、随机业务比例，
没有新版本的 manifest 与完整门禁；不能直接与新版基线计算优化百分比。

## 没有覆盖的部分

- **容量上限：** 基线是低负载，要找拐点得逐步调高 `RATE` 和 `AGENT_RATE`。
- **部署形态：** 请求直连 Java 和 Agent，不经过 nginx，用的是 dev profile，Java 和 Agent 也没有放进容器。
- **Agent 功能：** RAG 和长期记忆都关着，而部署时默认打开，向量编码和记忆抽取的开销没有算进去。
- **首字延迟：** k6 读完整个响应才返回，量的是整轮耗时。首字延迟要看 `kurumi.agent.turn.time_to_first_delta`，见 [development.md](../docs/development.md#trace-和指标opentelemetry)。
- **数据规模：** 只有演示数据，也没有同时回放行情，慢查询和读写竞争不容易暴露。
- **其他接口：** 限价单和撮合、登录、论坛（包括无分页的 `/posts/all`）都没压。
- **连接池：** `resources.csv` 不含 Hikari 指标，要看连接池得打开 OTel 导出。
