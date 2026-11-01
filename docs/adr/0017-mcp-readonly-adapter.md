# 0017. MCP 只读适配器：独立进程、工具一一对应内部只读接口、鉴权沿用 JWT，OAuth 后置

- 状态：已接受
- 日期：2026-11-02

## 背景

[ADR 0003](0003-typed-internal-api-mcp-external-only.md) 定了「内部用类型化 HTTP API，MCP 只做对外的只读适配层」；
P2 的 F 档要把这层实现出来（[p2-rag-plan](../agent/p2-rag-plan.md) D6/T8）。要做的事：

- 外部 MCP 客户端（Claude Desktop、IDE 等）能读到 KurumiStock 的行情、账户和检索类只读数据；
- 适配器自身不含业务逻辑，不直连业务库，不能提供任何写操作；
- 工具与 Java 内部只读接口一一对应，接口契约变化时工具跟着变，不能出现「契约有、工具没有」或反之；
- 用户身份只能用调用方自己的 JWT，不能通过工具参数指定别人的 userId。

约束：

- Java 内部接口 `/internal/agent/v1/*` 已经是唯一数据入口，鉴权是「服务令牌 `X-Service-Token` + 转发用户 JWT」两层，
  userId 只从 JWT 的 `sub` 取（[AgentSecurityConfig](../../src/main/java/com/xinwei/kurumistock/security/AgentSecurityConfig.java)）。
- MCP 适配器必须能单独停掉而不影响自家 Agent（ADR 0003 的后果）。
- P2 不做 OAuth 与 scope 细化（p2-rag-plan §2「不做 OAuth 全量」），先用现有 HS256 JWT 做最小权限。

## 决策

1. **独立进程**：MCP 适配器放在 `agent/mcp_server/`，用 `uv run python -m mcp_server` 启动（ASGI + Streamable HTTP），
   不接 Agent 服务的启动流程，不加载 Agent 的模型/RAG/预算配置。停掉它不影响 Agent，反之亦然。
   配置只读环境变量：`JWT_SECRET`、`AGENT_SERVICE_TOKEN`、`KURUMI_API_URL` 必填，`KURUMI_API_TIMEOUT_S`、
   `MCP_HOST`（默认 `127.0.0.1`）、`MCP_PORT`（默认 `19000`）可选；缺配置启动即失败并给出字段名，不回显值。
   启动时不连 Java：httpx 客户端在 lifespan 里创建，收到 `tools/call` 才发请求；进程不直连业务库。

2. **只读、工具与内部接口一一对应、从契约动态生成**：
   - 工具集合来自 `agent/evals/tools.yaml` 里所有 `kind: read` 的项，`kind: write`（`place_order`、`add_to_watchlist`、
     `remove_from_watchlist`）一律不注册；不硬编码工具列表。
   - 每个只读工具在契约生成物 `agent/app/contract/generated.py` 的 `OPERATIONS` 里有同名 `Operation`，参数 JSON Schema
     由该接口的参数 pydantic 模型导出，描述用 tools.yaml 的 `description`；tools.yaml 与契约不一致时启动失败。
   - `tools/call` 的参数用同一份契约模型校验（`extra="forbid"`，参数里没有 userId 之类的身份入口），
     校验失败转 MCP `isError`；执行时用 `KurumiClient` 转发，带调用方原始 JWT（`Authorization: Bearer <JWT>`）和
     `X-Service-Token`，成功时把 Java 返回的原始 JSON 文本作为 text content 交给模型，Java 的 4xx/5xx/网络错误
     都转成 `isError=true` 的文本结果（只含错误码和 HTTP 状态），不抛未处理异常、不回显 token 或连接串。

3. **鉴权沿用 HS256 JWT + 服务令牌，OAuth 与 scope 后置**：
   - 用官方 SDK 的 `token_verifier` + `AuthSettings` 接到 Streamable HTTP app 上。校验口径与 Java/Agent 一致：
     同一个 `JWT_SECRET`、`issuer=kurumistock`、必须带 `sub/exp/iss`，HS256；无 token、错签名、错 issuer、过期一律 401。
   - 用户身份只来自当前请求的 JWT：MCP 层先校验 Bearer token，工具执行时把同一请求的原始 JWT 转发给 Java，
     Java 再校验一次并只从 `sub` 取 userId；跨用户的 session 复用会被 SDK 按「session 创建者」拒绝（404）。
   - 没有 OAuth 授权服务器、没有 scope/RBAC：MCP 客户端拿的是用户自己的登录 JWT，权限继续由 Java 按 JWT 里的 roles
     和归属判断。OAuth 与 scope 细化另开 ADR 后置；在那之前不靠 MCP 层做权限分级。

4. **用官方 `mcp` SDK 2.x，不自己实现协议**：新增依赖 `mcp>=2.3,<3`。选它的原因：Streamable HTTP 的会话、
   鉴权中间件、JSON-RPC/SSE 编解码都是 SDK 的事，适配器只写工具映射；协议还在演进，跟官方实现比自研稳定，
   也容易跟上协议版本。版本范围限定 2.x，避免 3.0 的不兼容变更。

5. **越权用例先行、进本地门禁**：`agent/tests/test_mcp_adapter.py`，要求 100% 通过（P2 退出条件）。用例清单见下。

## 考虑过的其他方案

- **让 Java 直接暴露 MCP 服务器**：内部服务间缺少版本管理、契约检查和细粒度鉴权（ADR 0003 已否）；而且 MCP 的协议演进
  会绑进 Java 的发布节奏。
- **自己实现 MCP 协议/Streamable HTTP**：会话、SSE、鉴权中间件都是安全敏感面，自研成本和踩坑概率高于收益。
- **把 MCP 挂在 Agent 服务进程里**（FastAPI 子路由）：会失去「MCP 可独立下线」的性质，也让 MCP 的外部协议版本与
  Agent 的部署绑在一起；且 MCP 进程没必要加载模型/RAG 依赖。
- **stdio 传输**：MCP 客户端部署在用户机器上时 stdio 更简单，但本项目要的是服务端只读适配层（HTTP、可复用的鉴权），
  所以选 Streamable HTTP；以后真要支持 stdio 也只是换一个 transport，工具层不用动。
- **MCP 层自己做 RBAC/scope**：P2 没有授权设计，先把身份校验做严、权限留在 Java；scope 细化与 OAuth 一起做。

## 后果

- 好处：MCP 适配器是薄层，工具随契约自动生成，新增只读接口时同步 tools.yaml 即可出现在 `tools/list` 里；
  停掉它不影响自家 Agent；只读、无写工具，越权面可控。
- 进程边界：MCP 与 Agent 是两个进程、各自配置，共用 `JWT_SECRET` / `AGENT_SERVICE_TOKEN` / `KURUMI_API_URL`；
  下线方式就是停进程，数据库不依赖它。
- 依赖：`agent/uv.lock` 增加 `mcp`、`mcp-types` 及其传递依赖（uvicorn/starlette 等已是既有依赖的版本范围内）；
  `uv sync --locked` 可复现。
- 风险与跟进：
  - token 只用于转发，不落日志、不进模型上下文、不出现在错误文本里；新增日志语句要遵守这一点。
  - MCP 层不含业务逻辑，Java 的契约是唯一事实来源；契约漂移会让适配器启动失败（刻意如此）。
  - 还没有 OAuth/scope、没有按工具的权限细分；绑定默认只听 `127.0.0.1`，对外暴露要靠反向代理或内网控制等待后续 ADR。
  - SDK 2.x 的鉴权/会话行为可能随小版本变化，升级时重跑越权用例。
- 越权用例清单（`agent/tests/test_mcp_adapter.py`，100% 通过）：
  1. 无 token / 非 JWT / 错签名 / 错 issuer / 过期 token → 401；`tools/list`、`tools/call` 同样要求 token。
  2. 合法 JWT → initialize 与 `tools/list` 正常。
  3. `tools/list` 无写工具（`place_order`、`add_to_watchlist`、`remove_from_watchlist` 不出现），
     name 集合 == tools.yaml 只读工具 == 契约内部只读接口，参数 Schema 与契约参数模型一致。
  4. 参数里伪造 `userId`/多余字段 → `isError`，且不会发出 Java 请求（身份只来自 JWT）。
  5. 跨用户：A 的 session 用 B 的 JWT 调 `tools/call` → 404；两个用户各自的 `tools/call` 只拿到自己的数据，
     发给 Java 的 `Authorization` 就是调用方自己的 JWT。
  6. Java 4xx（Problem Details）/5xx（重试一次后）/连接失败 → `isError=true` 的文本结果，不抛未处理异常，
     不回显 token、服务令牌或连接串。
  7. 日志不含 JWT/服务令牌（含出错路径）。
