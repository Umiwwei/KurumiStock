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

- 待办（`/projectTodo`）每人各自一份：所有者由服务端按登录用户写入，请求体里的 `user_id` 忽略；按 ID 读、改、删不是自己的返回 404。改成按人归属之前写入的待办，V6 迁移把它们归给了 ID 最小的管理员；迁移时没有管理员账户的话，它们保持没有所有者（`user_id` 为空），只有管理员能看到和修改。管理员按 ID 可以读、改、删任何人的待办（修正数据，所有者保持不变）；管理员的列表只有自己的待办和没有所有者的待办，不混入其他用户的。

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
