# 0017. MCP 只读适配器：独立进程、工具一一对应内部只读接口、鉴权沿用 JWT，OAuth 后置

- 状态：已接受；本轮变更见 [ADR 0024](0024-agent-runtime-event-log-and-delegation.md)（提议中）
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
   - 一致性是**双向**的：每个只读工具必须在契约生成物 `agent/app/contract/generated.py` 的 `OPERATIONS` 里有同名
     `Operation`，反过来契约里的接口也必须都有对应的只读工具；任一边多出来都启动失败。契约当前只有只读接口
     （`tests/test_contract.py` 保证）；将来契约出现写接口时需要显式维护只读清单再比较，不能按名字猜。
   - 参数 JSON Schema 由该接口的参数 pydantic 模型导出，描述用 tools.yaml 的 `description`。
   - `tools/call` 的参数模型在 MCP 层**显式钉 `extra="forbid"`**（不依赖各契约模型自己的配置），多传/伪造字段
     （例如 `userId`）一律参数校验失败；启动时还会检查所有只读工具的参数 Schema，发现 `userId`/`user_id`/`uid`/
     `username`/`token` 等身份或凭据字段直接失败——身份只来自 JWT，参数里不允许有身份入口。
   - 校验失败转 MCP `isError`；执行时用 `KurumiClient` 转发，带调用方原始 JWT（`Authorization: Bearer <JWT>`）和
     `X-Service-Token`，成功时把 Java 返回的原始 JSON 文本作为 text content 交给模型。Java 的 4xx/5xx/网络错误
     都转成 `isError=true` 的文本结果（只含错误码和 HTTP 状态）；其它兜底异常（`httpx.HTTPError` 记
     `backend_error`、其余 `Exception` 记 `internal_error`）只写异常类型，不把异常文本、连接串、参数或 token
     交给模型或日志；`asyncio.CancelledError` 是 `BaseException`，不会被吞，取消继续向上传播。

3. **鉴权沿用 HS256 JWT + 服务令牌，OAuth 与 scope 后置**：
   - 用官方 SDK 的 `token_verifier` + `AuthSettings` 接到 Streamable HTTP app 上。校验口径与 Java/Agent 一致：
     同一个 `JWT_SECRET`、`issuer=kurumistock`、必须带 `sub/exp/iss`，HS256；无 token、错签名、错 issuer、过期一律 401。
   - 用户身份只来自当前请求的 JWT：MCP 层先校验 Bearer token，工具执行时把同一请求的原始 JWT 转发给 Java，
     Java 再校验一次并只从 `sub` 取 userId；跨用户的 session 复用会被 SDK 按「session 创建者」拒绝（404）。
   - 没有 OAuth 授权服务器、没有 scope/RBAC：MCP 客户端拿的是用户自己的登录 JWT，权限继续由 Java 按 JWT 里的 roles
     和归属判断。OAuth 与 scope 细化另开 ADR 后置；在那之前不靠 MCP 层做权限分级。
   - `AuthSettings` 需要的公开地址显式可配：`MCP_PUBLIC_URL`（resource server URL，默认按
     `http://<MCP_HOST>:<MCP_PORT>` 推导）和 `MCP_ISSUER_URL`（issuer 占位，默认同 `MCP_PUBLIC_URL`）。OAuth 还没落地，
     这两个值目前只出现在受保护资源元数据/WWW-Authenticate 里，**不是授权服务端点**；部署在反向代理/TLS 后面时必须
     显式配置成外部可访问的 https 地址。URL 先 `urlparse` 校验 scheme+host 再去掉结尾斜杠。

4. **传输安全：内部接口地址生产必须 TLS**：`KURUMI_API_URL` 指向非 loopback 地址（127.0.0.0/8、`::1`、`localhost`
   之外）时必须是 `https`，否则启动失败；本地开发确需明文 http 时显式设置 `ALLOW_INSECURE_INTERNAL_HTTP=true`
   （默认 false）。原因：用户 JWT 和服务令牌都经这个地址转发，明文传输等于把凭据暴露给链路中间人。

5. **用官方 `mcp` SDK 2.x，不自己实现协议**：新增依赖 `mcp>=2.3,<2.4`。选它的原因：Streamable HTTP 的会话、
   鉴权中间件、JSON-RPC/SSE 编解码都是 SDK 的事，适配器只写工具映射；协议还在演进，跟官方实现比自研稳定，
   也容易跟上协议版本。版本收窄到 2.3.x 是因为适配器用到 SDK 的内部模块（`mcp.server.mcpserver.tools`、
   `mcp.server.mcpserver.utilities.func_metadata`），小版本也可能改行为：升级前必须重跑
   `agent/tests/test_mcp_adapter.py`，并确认 3.0 的不兼容变更。

6. **越权用例先行、进本地门禁**：`agent/tests/test_mcp_adapter.py`，要求 100% 通过（P2 退出条件）。用例清单见下。

## 考虑过的其他方案

- **让 Java 直接暴露 MCP 服务器**：内部服务间缺少版本管理、契约检查和细粒度鉴权（ADR 0003 已否）；而且 MCP 的协议演进
  会绑进 Java 的发布节奏。
- **自己实现 MCP 协议/Streamable HTTP**：会话、SSE、鉴权中间件都是安全敏感面，自研成本和踩坑概率高于收益。
- **把 MCP 挂在 Agent 服务进程里**（FastAPI 子路由）：会失去「MCP 可独立下线」的性质，也让 MCP 的外部协议版本与
  Agent 的部署绑在一起；且 MCP 进程没必要加载模型/RAG 依赖。
- **stdio 传输**：MCP 客户端部署在用户机器上时 stdio 更简单，但本项目要的是服务端只读适配层（HTTP、可复用的鉴权），
  所以选 Streamable HTTP；以后真要支持 stdio 也只是换一个 transport，工具层不用动。
- **MCP 层自己做 RBAC/scope**：P2 没有授权设计，先把身份校验做严、权限留在 Java；scope 细化与 OAuth 一起做。
- **公开地址写死成监听地址**：反向代理/TLS 部署时对外地址和监听地址不同，写死会让 resource 元数据不可用；
  所以加了 `MCP_PUBLIC_URL` / `MCP_ISSUER_URL`，OAuth 落地后再把它们换成真实授权服务器配置。

## 后果

- 好处：MCP 适配器是薄层，工具随契约自动生成，新增只读接口时同步 tools.yaml 即可出现在 `tools/list` 里；
  停掉它不影响自家 Agent；只读、无写工具，越权面可控。
- 进程边界：MCP 与 Agent 是两个进程、各自配置，共用 `JWT_SECRET` / `AGENT_SERVICE_TOKEN` / `KURUMI_API_URL`；
  下线方式就是停进程，数据库不依赖它。
- 依赖：`agent/uv.lock` 增加 `mcp`、`mcp-types` 及其传递依赖（uvicorn/starlette 等已是既有依赖的版本范围内），
  版本收窄 `mcp>=2.3,<2.4`（锁文件解析为 2.3.0）；`uv sync --locked` 可复现。
- 风险与跟进：
  - token 只用于转发，不落日志、不进模型上下文、不出现在错误文本里；异常兜底只记类型；新增日志语句要遵守这一点。
  - MCP 层不含业务逻辑，Java 的契约是唯一事实来源；契约与 tools.yaml 双向漂移、参数里出现身份字段都会让适配器
    启动失败（刻意如此，避免对外暴露调不通或可越权的工具）。
  - 还没有 OAuth/scope、没有按工具的权限细分；`MCP_PUBLIC_URL`/`MCP_ISSUER_URL` 是占位语义。绑定默认只听
    `127.0.0.1`，对外暴露要靠反向代理或内网控制，并配置外部 https 地址（OAuth 之后另开 ADR）。
  - 依赖 SDK 内部模块，升级 2.3.x 小版本前要重跑 MCP 用例；3.0 升级需单独评估。
- 越权用例清单（`agent/tests/test_mcp_adapter.py`，100% 通过）：
  1. 无 token / 非 JWT / 错签名 / 错 issuer / 过期 token → 401；`tools/list`、`tools/call` 同样要求 token。
  2. 合法 JWT → initialize 与 `tools/list` 正常。
  3. `tools/call` 的鉴权（初始化之后）：先合法 initialize 建 session，再用无 token / 过期 / 错 issuer / 错签名 /
     非 Bearer scheme 调 `tools/call` → 401 且 Java 请求数为 0；同一 session 的 token 真过期后同样 401。
  4. `tools/list` 无写工具（`place_order`、`add_to_watchlist`、`remove_from_watchlist` 不出现），
     name 集合 == tools.yaml 只读工具 == 契约内部只读接口，参数 Schema 与契约参数模型一致。
  5. 参数里伪造身份：遍历**所有**只读工具，带 `userId`/`user_id`/`uid`/多余字段 → `isError` 且不发 Java 请求；
     参数模型统一 `extra="forbid"`；契约参数里出现身份字段时适配器启动失败。
  6. 跨用户：A 的 session 用 B 的 JWT 调 `tools/call` → 404；两个用户各自的 `tools/call` 只拿到自己的数据，
     发给 Java 的 `Authorization` 就是调用方自己的 JWT。
  7. Java 4xx（Problem Details）/5xx（重试一次后）/连接失败 → `isError=true` 的文本结果，不抛未处理异常，
     不回显 token、服务令牌或连接串；其它兜底异常返回固定错误码（`backend_error`/`internal_error`）。
  8. 日志不含 JWT/服务令牌/主机名/异常文本（含出错与兜底路径）。
  9. 配置：缺必填项、URL 非法、非 loopback 明文 http（未开开关）都启动失败，错误信息不回显密钥。
