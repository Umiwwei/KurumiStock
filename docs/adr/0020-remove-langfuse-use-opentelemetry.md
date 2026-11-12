# 0020. 去掉 Langfuse，追踪、指标和日志统一走 OpenTelemetry

- 状态：已接受；本轮变更见 [ADR 0024](0024-agent-runtime-event-log-and-delegation.md)（提议中）
- 日期：2026-11-04

## 背景

现在一次对话的日志和追踪串不起来：服务之间不传 `traceparent` 或请求 ID，Java 没有指标和追踪，Agent 没有日志配置。要补全链路采集，先要决定 Langfuse 还留不留。

本项目 2026-11-04 核对时，Langfuse 的实际使用情况是：

- 只用了追踪。SDK 调用都在 `agent/app/tracing.py`，并且在 `Tracer` / `Span` 接口后面。
- 提示词在仓库的注册表里，评分和校准用 `agent/evals/` 自己的框架，都不依赖 Langfuse 的提示词管理、打分和数据集。
- `deploy/app` 没有 `LANGFUSE_*` 变量，按这份 compose 部署时 Agent 走 `NoopTracer`。所以「每周和 Langfuse 成本报表核对」在这份部署配置下做不了。
- 它自带 ClickHouse、MinIO、Redis、PostgreSQL，4 核 8 GB 的应用服务器放不下（两份向量模型已占约 5 GB），要单独放一台机器或用云服务。

[ADR 0002](0002-python-agent-service.md) 提到 Langfuse，只是把它作为选 Python 生态的背景之一。这个决策不受影响，所以 0002 不算被取代。

约束：

- 全链路本来就需要 OTel，Langfuse 看不到浏览器、nginx、Java、SQL 和 SSE 投递。两套并存时要多维护 Trace ID 打通、防重复和边界划分。
- 会话只存在进程内存里，重启就丢。Langfuse 是目前唯一能回放线上模型输入输出的地方，去掉后要有替代。
- 现有规则不能放松：JWT 和服务令牌不外发，工具结果不进追踪，记忆原文不进日志和追踪（[security.md](../security.md)、[ADR 0014](0014-long-horizon-d1-d3-confirmed.md)）。

## 决策

1. **去掉 Langfuse**：删除 SDK 依赖、Langfuse 的 `Tracer` 实现、`LANGFUSE_*` 配置和 `deploy/langfuse/`。

2. **OTel 单栈，应用只对接 Collector**：
   - Java 用 `spring-boot-starter-opentelemetry`，Agent 用 OTel SDK。Trace 和指标通过 OTLP 推送给 Collector。
   - 日志输出到 stdout，格式是带 `trace_id` 的 JSON，再由 Collector 的 filelog receiver 读取 Docker 容器日志（挂载 `/var/lib/docker/containers`）。compose 要配日志轮转，receiver 要能跟随轮转后的文件。
   - 脱敏分两层：应用在发出前就剔除不能外发的内容（第 5 条），这是主防线；Collector 只做兜底删除（`authorization`、`token`、`password`、URL 查询参数等），不能替代应用侧的剔除。
   - 导出只放在 Collector，换后端不用改应用。
   - 不对外开放 `/metrics` 和 Actuator。`nginx.conf` 会把 `/backend/` 和 `/agent/` 下的路径基本都转发出去，确实需要时必须用内网独立端口。

3. **基础设施自动埋点，Agent 语义手动埋点**：
   - HTTP、JDBC、httpx 用自动埋点。
   - 模型调用、LangGraph 流程和业务语义（停止原因、续写、预算、兜底、RAG、记忆）手动埋。自动埋点既不知道这些语义，也不能保证测到我们要的 TTFT。
   - 手动埋点集中在 `model.py`、`graph/turn.py`、`runner.py`、`tracing.py`，业务代码不散落埋点。
   - 保留 `Tracer` / `Span` 接口。没配置时不采集，追踪出错不影响对话。
   - GenAI 语义约定还是 Development 状态，指标和属性名集中放在一个模块。

4. **指标口径**：

   | 指标 | 口径 |
   |---|---|
   | 模型 TTFT | 发出模型请求到首个 chunk（`gen_ai.client.inference.time_to_first_chunk`，工具调用参数也算 chunk） |
   | 整轮 TTFT | 本轮开始（检索之前）到首次发出 `delta`，这是 Agent 的主要 SLO 指标 |
   | 用户 TTFT | 前端发出请求到处理首个 `delta`，由前端上报。上报走已有服务的同源鉴权接口，只收白名单字段并限流，不把 Collector 暴露到公网 |
   | TPOT | 单次模型调用：`(末 chunk − 首 chunk) / (输出 token − 1)`。标准里只有服务端 TPOT，这是自定义指标；纯工具调用要打标；拿不到 `usage` 或输出 token 不超过 1 时不记录 |
   | 用量和费用 | 输入、输出、缓存命中 token，按供应商分开；Go 订阅记额度消耗，按量付费的供应商记费用 |
   | 对话轮次 | 每轮的 span 带 `conversation.id` 和 `turn_index`，单独计数，不从 10 轮的记忆窗口推算；指标只记 `turn_index` 的分布，不带会话标签 |
   | Agent 循环 | 每轮的模型调用数、工具调用数、续写次数 |
   | SSE | 事件数、最大停顿、断开和重连次数、队列积压、终态分布 |

   - `user_id`、`conversation.id`、股票代码不做指标标签，只放在 Trace 属性里。
   - SSE 路由不计入 HTTP 耗时直方图。
   - 这些指标由 SDK 直接上报，不从 span 推导，以免受采样影响。

5. **线上回放放进 Trace**：
   - 模型输入输出和工具参数写进 span，范围和现在发给 Langfuse 的一致：工具结果用 `redact_tool_results` 去掉，记忆换成占位符。
   - 这些内容不写进日志；JWT 和服务令牌不进任何通道。
   - 带内容的 Trace 最多保留 14 天；超长内容截断并打标。
   - 后端的硬性要求：传输必须加密，外部后端的静态存储也必须加密；只有维护者能查询内容；14 天过期要实际验证，不能只看配置。
   - 用户要求删除内容或注销账号时 Trace 怎么处理（按 `user_id` 删除，或接受最长 14 天自然过期），选定后端时一并决定。

6. **成本核对改为对供应商账单**：不再依赖 Langfuse 报表，账单才是实际花费。

7. **暂不做**（需要时另行决定）：
   - **尾采样**：按计划里的粗算，Go 额度上限约每月 4.7 万轮；如果线上只走 DeepSeek 官方，¥100 的月度预算只够约 0.7–1.4 万轮，所以 4.7 万轮按上限看。假设每轮 30 KB，Agent 这部分每月最多 1–2 GB，全量保留更简单。真要开时，`decision_wait` 要覆盖长任务。第 4 条的指标由 SDK 上报，不受采样影响；如果另外从 span 推导指标（`spanmetrics`、`servicegraph`），必须放在采样之前。
   - **实时拓扑和资产清单**：现在只有几个固定容器和一条主链路。
   - **模型 SDK 自动埋点**：见第 3 条。

8. **后端另行决定**：自建 Tempo、Prometheus、Loki、Grafana，或者用阿里云 SLS，在实施第 3 步之前定。考虑因素是服务器在哪家云、运维成本，对话内容能否出到第三方，以及能否满足第 5 条的硬性要求。不管选哪个，**正式上线前**都必须明确对话内容存在哪里。

9. **实施顺序，最后才删 Langfuse**：
   1. 打通关联：传 `traceparent`，日志转 JSON，配 compose 日志轮转和 Agent 日志配置。
   2. 在 `Tracer` 接口后面换成 OTel，补齐第 4 条的指标。
   3. 定后端并接入，确认回放和面板可用。
   4. 删除 Langfuse，同步更新文档。

## 考虑过的其他方案

- **保留 Langfuse 负责 LLM 层，OTel 负责其余部分**：职责清楚，回放界面也现成。但项目只用到它的追踪和成本报表，为此要多维护一套有状态的服务，还要打通两套系统。
- **所有 Trace 都放进 Langfuse**：SDK 可以放开 span 过滤，技术上可行。但指标和日志仍然没有着落，LLM 视图也会被基础设施 span 弄乱。
- **各框架全部无侵入**：做不到。OpenAI 自动埋点的 `openai-v2` 包已弃用，没确认它能输出 TTFT；LangGraph 没找到确认的官方埋点；业务语义框架也不可能知道。
- **先删 Langfuse 再补 OTel**：生产配置本来就没用它，影响不大，但本地排障会有一段时间没有追踪可看，所以放到最后。

## 后果

好处：

- 只有一套采集链路和一个 Trace ID，从浏览器到 SQL 用同一种方式查询。
- 少维护一套有状态的服务（ClickHouse、MinIO、Redis、PostgreSQL）。
- 换后端不用改应用。

代价：

- 失去现成的 LLM 界面，回放和按模型、提示词版本拆分的面板要在 Trace 后端上做，体验可能不如 Langfuse。这是这个决策最大的损失。
- 以后如果要线上评分、人工标注或提示词 A/B 对比，这些能力都没有现成的。
- 对话内容从 Langfuse 转到 Trace 后端，后端要满足第 5 条的保留时间和权限要求。

需要验证：

- Spring Boot starter 对 JDBC 的自动埋点是否满足需要，目前依据只是一篇博客。不够就换 OTel Java Agent，并验证和 Boot 4 的兼容性。
- FastAPI 自动埋点在流式响应下是否会给每次发送都建 span，如果会就要关掉。
- `/v1/tasks` 的后台 worker 和断线重连要确认上下文能传下去，工具调用要带上 `traceparent`。
- 这些都还没有实测。

什么时候重新评估 Langfuse：

- 非工程人员要标注线上回答；
- 要做线上评分或提示词 A/B 对比；
- Trace 后端的回放确实不够用。

如果 span 遵循 `gen_ai.*` 约定，可以由 Collector 转发到 Langfuse 的 OTLP 接口，应用基本不用改。这条路径也没有实测，字段映射可能要调整。

后续跟进（第 4 步）：

- 代码：`agent/app/tracing.py`、`main.py`、`config.py`、`graph/turn.py`、`budget.py` 的注释、`agent/pyproject.toml`、`agent/tests/test_app_tracing.py`。
- 部署：`deploy/langfuse/`。删目录不会动本地的 Docker 数据卷，历史数据是否要保留、卷是否清理由维护者决定。
- 文档：`README.md`、`agent/README.md`、`docs/architecture.md`、`docs/development.md`、`docs/security.md`、`docs/agent/design.md`、`docs/agent/p4-write-plan.md`。其中 P4 计划写明下单参数会进 Langfuse，要改成进 Trace。
- 已完成或历史性的计划（`p3-memory-plan.md`、`long-horizon-plan.md` 等）和已接受的 ADR 不改，它们记录的是当时的情况。
