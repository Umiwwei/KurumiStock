# 安全约定

新增或修改接口前先读这一页。所有规则都有测试守着：`SecurityIT`、`AccessControlIT`（`src/test/java/.../security/`）。

## 认证

- 登录（`POST /login`，小程序 `POST /wx/users/login`）校验 bcrypt 密码，签发 HS256 JWT，有效期 12 小时（`app.jwt.ttl`）。
- 令牌里 `sub` 是 userId，`roles` 是 `USER` 或 `USER, ADMIN`；角色来自 `user_role_mapping.role_id`（0 = 普通用户，其他 = 管理员）。
- 除 `/login`、`/register`、小程序登录注册、`/error` 外，所有接口都要带 `Authorization: Bearer <token>`，否则 401。
- 服务无状态，不用 Session，不需要 CSRF 令牌。
- 密钥：`JWT_SECRET` 环境变量，至少 32 字节；非 dev 环境没配置会拒绝启动。

## 访问控制：三条规则

### 1. 别人的数据，看不到也改不了

| 场景 | 怎么做 | 违反时 |
|---|---|---|
| 路径 / 查询参数 / `token` 头里带 `userId` | `OwnershipInterceptor` 自动校验，不用写代码 | 403 |
| 请求体带 `userId` | 请求体类型加 `@UserOwned`；为空自动填成本人 | 403 |
| **按记录 ID 读写**（`/{positionId}`、`/{tradeId}` 等） | 控制器里先 `CurrentUser.requireOwned(service.getXxx(id), Xxx::getUserId)`，再把返回记录的 `userId` 传给 SQL | 404 |
| SQL | 更新、删除一律带 `AND user_id = #{userId}` | 影响 0 行 |

按记录 ID 访问时，「不存在」和「不是你的」都返回 404，不区分两者，免得被用来探测别人的记录。

更新时不信任请求体里的 `userId`：用查出来的记录的所有者覆盖它，防止把记录转给别人。

```java
@PutMapping("/{positionId}")
public int updatePosition(@PathVariable int positionId, @RequestBody UserPosition body) {
    UserPosition existing = CurrentUser.requireOwned(service.getPositionById(positionId), UserPosition::getUserId);
    body.setPositionId(positionId);
    body.setUserId(existing.getUserId());
    return service.updatePosition(body);   // SQL: WHERE position_id = ? AND user_id = ?
}
```

### 2. 管理员接口标在方法上

- 在处理方法上加 `@PreAuthorize("hasRole('ADMIN')")`。不要只靠 `SecurityConfig` 里的路径规则：路径规则容易漏掉某个 HTTP 方法或路径写法（这个项目就出过 `/users/query` 改用 POST 绕过的问题）。
- 路径规则只作第二道防线，并且不区分 HTTP 方法。落在管理员路径规则下的处理方法（用户管理、角色管理、`/users` 列表和查询）也都要标 `@PreAuthorize`，`AccessControlIT.handlersBehindAdminPathRulesAreAnnotated` 会扫描所有处理方法检查这一点；规则列表就是 `SecurityConfig.ADMIN_PATHS`，新增管理员路径规则时加在这里，用例会自动覆盖。
- 列表接口返回全体用户的数据（全量挂单、全量反馈、用户列表），一律只给管理员。
- 余额和持仓只由交易结算修改。直接改余额（`/assets`）或增删改持仓（`/api/user_positions`、`/wxstock/user_positions` 的 POST / PUT / DELETE）的接口只给管理员修正数据，否则用户可以凭空造出持仓再卖出换钱。前端「卖出全部」走市价卖单。
- 交易记录同理，只由交易流程（`TradeOrderService` 下市价单、限价单时）写入。`/api/trade-records` 的 POST / PUT / DELETE 只给管理员修正数据；本人只能查看、导出、打印自己的记录。
- 共享内容（新闻、RSS 源和文章、小程序新闻和股票、天气缓存）的写接口只给管理员，普通用户只能读。RSS 手动抓取（`POST /rss/fetch`）和天气刷新（`POST /weather/update`）会去请求外部服务，也只给管理员；`GET /weather/query` 内部顺带刷新天气缓存不受影响。
- 处理方法用具体的 `@GetMapping` / `@PostMapping`，不要用不限方法的 `@RequestMapping`。

- 待办（`/projectTodo`）每人各自一份：所有者由服务端按登录用户写入，请求体里的 `user_id` 忽略；按 ID 读、改、删不是自己的返回 404。改成按人归属之前写入的待办没有所有者（`user_id` 为空），只有管理员能看到和修改，管理员的列表里会带上它们。

### 3. 展示别人用公开资料

论坛作者、好友、好友申请人等场景用 `/profiles`，只返回 `userId`、`username`、`nickname`、`avatarUrl`：

- `GET /profiles/{id}`
- `GET /profiles?ids=1,2,3`（一次最多 200 个；前端用 `ProfileService.fetchProfiles`）
- `GET /profiles/search?username=&page=&size=`

`/users/{userId}` 返回完整资料（邮箱、登录时间等），只有本人和管理员能看。仪表盘就用它取本人资料，只有管理员才请求全部用户列表（`/api/v1/user-management`）。`User.password` 是只写字段，不会出现在任何响应里。

## Agent 内部接口

`/internal/agent/v1/*` 只给 Python Agent 服务调用（[ADR 0003](adr/0003-typed-internal-api-mcp-external-only.md)），走单独的安全链 `AgentSecurityConfig`，排在普通接口前面：

1. **服务令牌**：请求头 `X-Service-Token` 必须等于 `AGENT_SERVICE_TOKEN`（常量时间比较）。没配置时整组接口拒绝所有请求。前端只有用户 JWT，进不来。
2. **用户 JWT**：Agent 转发用户登录拿到的令牌，userId 只从 `sub` 取。接口没有 userId 参数，管理员也只能看到自己的数据。
3. 错误一律是 Problem Details（`application/problem+json`），`code` 是机器可读的错误码，见 `AgentError`。

在 Agent 内部接口里新增接口时，不需要 `@UserOwned` 和 `requireOwned`（没有按记录 ID 的访问），但每个查询都必须按 `CurrentUser.id()` 过滤，并在 `AgentApiSecurityIT` 里补一条「看不到别人的数据」的用例。

## Agent 任务接口（M2）

`/v1/tasks*` 是 Agent 服务自己的长任务接口（不是 Java 内部接口），靠 Java 签发的用户 JWT 鉴权；实现见
`agent/app/task_api.py`、`agent/app/tasks.py`，契约见 [agent/README.md](../agent/README.md#任务接口m2)。

- **JWT 只在内存**：任务运行期间注册表在内存里持有本次请求的 `CurrentUser`（含 JWT），不落盘、不写日志、
  不进异常信息、不进快照/summary/SSE 事件、不进 Langfuse trace 的任何字段（JWT/token 不会出现在任务 trace 里）；
  任务进入终态或取消后立即丢弃该引用。MVP 不跨重启恢复，所以不存在把 JWT 写进存储的路径。
- **任务 trace 的数据范围**（与现有 `chat_turn` trace 一致）：Langfuse 的 `agent_task` 会记录 `input` = 用户消息、
  `output` = 最多 2000 字的最终/部分回答、Langfuse 原生 `user_id`/`session_id`（session = `conversationId`）、
  `taskId` 与状态/指标。这些是业务问答内容（可能包含持仓、盈亏等），**不是** JWT；工具结果（持仓/行情原始数据）
  不写进 trace。Langfuse 的访问控制和保留期按部署配置，运维需按此限制访问（见「链路追踪」与部署说明）。
- **JWT 过期**：任务 deadline 不超过 JWT 剩余有效期；过期后不再发起新的模型/工具调用，任务以 `failed` +
  `errorCode = auth_expired` 结束，不重试、不熔断（不是模型故障）。
- **跨用户一律 404**：任务查询、事件流、取消、列表都按 JWT 的 userId 过滤；别人的 taskId 返回 404
  `task_not_found`，不区分「不存在」和「不是你的」。重连回放（`Last-Event-ID`/`after`）只回放本人任务的
  已存事件，回放接口同样先做所有权校验。
- **GET SSE 必须带 `Authorization` 头**：任务事件流用带鉴权头的 fetch/httpx 读取，不能换成不带请求头的
  原生 `EventSource`（否则拿不到鉴权）；CORS 只放行 `Authorization`/`Content-Type`，不用 Cookie。
- **灰度开关**：`AGENT_TASKS_ENABLED` 默认 `false`，关闭时所有 `/v1/tasks*` 返回 404 `tasks_disabled`；
  前端已接入任务模式（M2-C / #47）并在 404 `tasks_disabled` 时自动回退 `/v1/chat`；线上是否打开由部署按灰度决定。
- **准入与配额**：`POST /v1/tasks` 与 `/v1/chat` 走同一套准入（熔断、全站月预算、频率、用户日额度），
  拒绝时同样带 `Retry-After`；同会话单活动任务、每用户活动任务上限、每用户事件流连接上限见
  `agent/app/config.py` 的 `AGENT_TASK_*`。
- **不改 Java 接口与契约**：任务接口不新增 Java 内部接口，也不改 `docs/api/` 下的契约文件；任务里调用的
  仍是现有 9 个只读工具，工具调用照常转发用户 JWT。

## 新增接口检查清单

- [ ] 需要登录吗？默认需要；匿名接口要在 `SecurityConfig` 里明确放行。
- [ ] 只给管理员？加 `@PreAuthorize("hasRole('ADMIN')")`。
- [ ] 按记录 ID 访问？用 `CurrentUser.requireOwned`，SQL 带 `user_id`。
- [ ] 请求体带 `userId`？类型加 `@UserOwned`。
- [ ] 会返回别人的数据？只返回公开字段，或者限制为管理员。
- [ ] 在 `AccessControlIT` 里加一条用例：别人访问被拒绝，并且数据没变。
- [ ] 重新生成 `docs/api/` 下的契约（见 [development.md](development.md#接口文档)）。

## 密钥

- 密钥只放在后端的环境变量里：`JWT_SECRET`、`AGENT_SERVICE_TOKEN`（Java 和 Agent 两边配同一个值），以及 Agent 服务用的 `DEEPSEEK_API_KEY`。
- 永远不要放进 `frontend/.env` 的 `VITE_` 变量：它们会被打包进浏览器代码。
- 本地 `.env` 文件已在 `.gitignore` 里；不要把密钥贴到 issue、PR 或聊天里。
- 曾经泄露过的 Key（早期前端代码里的 OpenAI Key，仍在 git 历史中）必须在服务商处作废，删代码不等于失效。

## 已知缺口

| 问题 | 影响 | 计划 |
|---|---|---|
| 前端交易记录页对普通用户仍显示「删除」按钮（`TradeRecordManagementWidget.vue`） | 点击后报 403，记录不受影响 | 前端重写时去掉这个按钮或只对管理员显示 |
| 前端对普通用户仍显示共享内容的管理操作：RSS 源新增 / 编辑 / 停用、手动抓取、天气删除 | 点击后报 403，数据不受影响 | 前端重写时按角色隐藏这些入口 |
