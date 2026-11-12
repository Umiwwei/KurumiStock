# 接口设计规范

写新接口、或者迁移旧接口之前读这一页。决策和理由在 [ADR 0028](adr/0028-api-first-conventions.md)（提议中，维护者确认前以「待确认」标注的几条为准，见文末）；这里只放可以直接查的规则、正反例和检查清单。

- **安全**（登录、归属校验、管理员、MCP、推送）不在这里重复，看 [security.md](security.md) 和它末尾的[新增接口检查清单](security.md#新增接口检查清单)。本页的清单只管接口**长什么样**，两份都要过。
- **适用范围**：新增的接口一律遵守。已有的接口不要求改，迁移时才改（见「旧接口」）。
- **「待确认」**：标了「待确认」的条目是 ADR 0028 里待维护者决定的事项（汇总见文末），确认之前按这里的写法做，但维护者可能调整，评审时不把它们当作阻塞项。
- **契约怎么生成**：契约由代码生成（[ADR 0006](adr/0006-openapi-generated-from-code.md)），重新生成的命令见 [development.md](development.md#接口文档)。

## 先写契约，再写实现

一个新接口的 PR 分两个提交：

1. **契约提交**：控制器接口签名 + 请求/响应 DTO + `@Operation`/`@Schema` 注解（summary、错误码、幂等要求、分页上限都写上），方法体不做业务；重新生成 `docs/api/openapi.yaml`。PR 描述里贴上面的清单。**评审看 YAML 的 diff**。
2. **实现提交**：契约评审通过后再写业务逻辑和测试（含 `AccessControlIT`）。实现中要改契约，回到第 1 步。

契约提交是用来评审的，不要求它单独通过完整的 `./mvnw verify`，只要求生成的契约和代码一致；完整验证在合并前的最终提交上跑一次。

## 速查表

| 项目 | 规则 |
|---|---|
| 路径前缀 | `/api/v1/`；破坏性变更才新开 `/api/v2/` |
| 资源名 | kebab-case、复数名词：`/api/v1/pending-actions`；嵌套最多两层 |
| JSON 字段 | camelCase |
| 动作 | 用 HTTP 方法：`POST` 新建、`PUT`/`PATCH` 修改、`DELETE` 删除；路径里不写动词 |
| 非 CRUD 的状态迁移 | 资源下的子动作，`POST /xxx/{id}/confirm`，动词只出现在最后一段 |
| 读 | 只用 `GET`；过滤放查询参数；不用 `POST` 做读；不用不限方法的 `@RequestMapping` |
| 身份 | 只来自 JWT；路径、查询参数、请求体里没有代表操作者的 `userId` |
| 管理员接口 | 放在 `/api/v1/admin/` 下（待确认）；被管理的用户 ID 叫 `{targetUserId}` |
| 错误 | `application/problem+json`，必带稳定的 `code`（snake_case）；契约里声明 |
| 写接口 | 声明 `Idempotency-Key`：必填 / 可选 / 不适用（写原因）；交易类必填（交易接口补幂等键是行为变更，待确认） |
| 列表 | 必须分页，`size`/`limit` 最大 100，默认 20（偏移和游标两种形态并存，待确认） |
| 时间 | `2026-11-13T09:30:00+08:00`（RFC 3339，带偏移）；日期 `2026-11-13` |
| 金额、价格、数量 | JSON number（待确认），服务端用 `BigDecimal`；金额 2 位、价格 3 位、数量 2 位小数 |
| 成功状态码 | 200 查询/修改；201 新建（带 `Location`）；202 已受理的异步任务；204 删除成功且无响应体 |

## 逐条说明和例子

下面的反例都是 `docs/api/openapi.yaml`（2026-11-13）里真实存在的接口。

### 版本和资源名

| 现状（反例） | 问题 | 新接口的写法 |
|---|---|---|
| `/api/user_positions`、`/api/user_pick_stock` | snake_case；同在 `/api/` 下还有 kebab-case 的 `/api/trade-records` | `/api/v1/positions`、`/api/v1/watchlist-items` |
| `/projectTodo/create` | camelCase，且动词在路径里 | `POST /api/v1/todos` |
| `/rss/source` 和 `/rss/sources` | 单复数都有 | 只用复数：`/api/v1/rss-sources` |
| `/stock_data/{stock_number}` | 没有版本、snake_case、资源名是实现细节 | 行情接口按 `/api/v1/market/...` 另起契约评审（待确认） |

### 动作用方法表达，不在路径里写动词

```text
❌  POST /api/v1/user-role/add?userId=7&roleId=1
✅  PUT  /api/v1/admin/users/{targetUserId}/role        请求体 {"roleId": 1}
```

`/api/v1/user-role/add` 是管理员接口，三处问题：动词在路径里；`userId` 放在查询参数里；错误时返回裸字符串（`badRequest().body(e.getMessage())`）。新写法里被管理的用户是路径里的资源，用 `PUT` 表达「设为这个角色」（本来就幂等，幂等声明写「不适用：PUT 本身幂等」）；方法上 `@PreAuthorize("hasRole('ADMIN')")`，`/api/v1/admin/**` 要同步加进 `SecurityConfig.ADMIN_PATHS`；`AccessControlIT` 补「普通用户 403、数据没变」。

```text
❌  GET  /users/query?username=a&page=1&size=10
✅  GET  /api/v1/admin/users?username=a&page=1&size=20
```

`query` 是动词，而且集合本身就是 `GET /users`。过滤放查询参数，响应用统一的分页结构。

确实不是 CRUD 的动作，用子动作，先例是已经在用的：

```text
✅  POST /api/v1/pending-actions/{id}/confirm
✅  POST /api/v1/pending-actions/{id}/reject
```

### 读操作只用 GET

```text
❌  POST /stock_data/{stock_number}        请求体 {...查询条件}
❌  /chat/get_unchecked                    @RequestMapping，GET/POST/DELETE 都能调通
❌  POST /verify_token
✅  GET  /api/v1/market/bars?symbol=600519&from=2026-11-01&to=2026-11-13
```

不限方法的 `@RequestMapping` 会让 springdoc 把一个路径展开成 7 个方法，也意味着写接口可以被 GET 触发、读接口可以被 DELETE 调用。一律写具体的 `@GetMapping`、`@PostMapping`（`security.md` 也要求这样）。查询条件放不进查询串的极端情况，先和维护者商量，不要默认用 POST。

### 身份只来自 JWT

```text
❌  GET  /api/user_positions/user/{userId}
❌  GET  /assets/{userId}
❌  POST /api/orders/market      请求体 {"userId": 7, "symbol": "...", ...}
✅  GET  /api/v1/positions                     JWT 里的用户就是范围
✅  GET  /api/v1/account
✅  POST /api/v1/orders                        请求体里没有 userId
```

旧接口靠 `OwnershipInterceptor` 和 `@UserOwned` 兜底，是「接受 userId、再校验它等于本人」；新接口根本不接受它，也就没有「忘了校验」这种错误。管理员看别人的数据放 `/api/v1/admin/` 下，用 `{targetUserId}`，不叫 `userId`。

### 错误

```text
HTTP/1.1 409 Conflict
Content-Type: application/problem+json

{
  "type": "about:blank",
  "title": "Conflict",
  "status": 409,
  "code": "idempotency_key_reused",
  "detail": "这个 Idempotency-Key 已经用于另一个请求体"
}
```

- `code` 是契约的一部分：稳定、snake_case、客户端据此判断。`detail` 是给人看的，不要拿它做判断，也不要回显用户输入或令牌。
- 契约里**声明**每个会返回的错误响应（状态码 + `application/problem+json` + 可能的 `code`），不要只写在 `description` 里。反例：`confirmPendingAction` 的说明里写了 409 的四种 `code`，但响应里只声明了 200。
- 通用的 401、500 放到 `components/responses` 复用。
- 按记录 ID 访问别人的记录，仍然返回 404（[ADR 0005](adr/0005-stateless-jwt-and-record-ownership.md)）。
- 不要返回裸字符串：`POST /api/orders/market` 返回 `"ok"`，调用方拿不到订单 ID。

### 写接口声明幂等

每个 `POST`/`PUT`/`PATCH`/`DELETE` 在契约里要有三种声明之一：

| 声明 | 什么时候用 |
|---|---|
| `Idempotency-Key` 必填 | 交易类：下单、撤单、确认待确认操作，以及任何改动资金或持仓的接口 |
| `Idempotency-Key` 可选 | 重试有副作用、但没有资金影响的新建类接口 |
| 不适用，写明原因 | 本身幂等，如 `PUT` 设置角色、`DELETE` 已经不存在的东西返回 204 |

格式和语义沿用内部接口：1–64 位字母、数字、`-`、`_`；同键同体重放返回第一次的结果；同键异体返回 409 `idempotency_key_reused`；记录保留 24 小时；缺键（必填时）返回 400 `invalid_argument`（内部接口现在的行为）。键按用户隔离；交易类的幂等记录要和交易数据在同一个数据库事务里写入，不能放进程内存。`MemoryService.write` 只是格式和冲突语义的参照，存储方式要为交易重新设计。

```text
❌  POST /api/orders/market          无幂等键，网络超时重试可能下两次单
✅  POST /api/v1/orders              Idempotency-Key 必填，201 + Location，响应体是订单
```

### 列表必须分页

默认形态（偏移分页）：

```text
GET /api/v1/admin/users?page=1&size=20

200 OK
{ "items": [ ... ], "page": 1, "size": 20, "total": 135 }
```

追加型列表（通知、成交流水，总数没有意义或很贵）用游标：

```text
GET /api/v1/notifications?limit=20&cursor=<opaque>

200 OK
{ "items": [ ... ], "nextCursor": "<opaque>" }     // 没有下一页时是 null
```

- 只有这两种，同一类资源不混用；不要再造 `pageNum/pageSize`。
- 游标是不透明值，客户端不得解析、拼接或修改；服务端不要把可直接改写的内容（明文 id、`base64` 的 JSON）当游标，需要时带签名。游标只表示位置，查询范围每次都按 JWT 里的用户重新限定，不能由游标决定。
- `size`/`limit` 默认 20、最大 100；契约里写 `maximum`；超过上限返回 400 `invalid_argument`，不要悄悄截断。
- 没有分页的反例：`GET /news/all`、`GET /posts/all`、`GET /api/pending-orders` 直接返回整个数组。
- 导出（`/export`）是例外场景：单独评审，要有行数上限。

### 时间

- 时刻：`2026-11-13T09:30:00+08:00`，契约里 `type: string, format: date-time`；服务端 `OffsetDateTime`，库里 `timestamptz`。
- 日期：`2026-11-13`，`format: date`；交易日按 `Asia/Shanghai`。
- 不要新增不带偏移的 `LocalDateTime` 字段，不要用 epoch 毫秒。

### 金额、价格、数量

调查结果（2026-11-13）：服务端用 `BigDecimal`（`UserAsset`、`TradeRecord`、`PendingOrder`），公开契约和 Agent 内部契约里都是 `type: number`，Agent 端生成 `Decimal`，前端按 number 处理；行情字段是 `number/double`。新接口保持一致：

- JSON number，不用字符串（待维护者确认；v2 再评估）。
- 服务端计算一律 `BigDecimal`，不要把金额类字段声明成 `double`。
- 精度写进契约说明：金额 2 位、价格 3 位、数量 2 位小数；校验放在服务端，超出精度返回 400 `invalid_argument`。
- 响应里不出现科学计数法（`1E+2`）。这一点要在实现阶段用测试验证 Jackson 的序列化。
- 客户端做金额加减乘除用十进制库，只展示时才可以直接用 number。

### 说明文字

每个 operation 要有 `operationId`（camelCase 动宾，如 `confirmPendingAction`）、`summary`，权限要求写在说明里（谁能调、不是本人返回什么）。现状只有 262 条 operation 里的 14 条有 `summary`。

### SSE 接口

响应类型 `text/event-stream`，用扩展字段 `x-sse-events` 列出事件：名字、`data` 的 schema（`$ref` 到 `components/schemas`）、是否终态、`id` 的含义、是否支持 `Last-Event-ID`、心跳形式、连接寿命上限。事件 schema 单独定义，不要只写在说明文字里。`Last-Event-ID` / `after` 只是位置，服务端必须按连接建立时 JWT 里的用户过滤，带着别人的事件 ID 也只能读到自己的事件。现有的 `GET /api/notifications/stream` 还没有这些。

Agent 对外接口（`/v1/chat`、`/v1/tasks*`）目前没有契约，有一个并行任务正在补；具体写法以它合并后的结果为准，这一段到时候会按它修订。

## 契约变更：哪些算破坏性

破坏性（要走新版本路径，或在确认文件里登记后由维护者批准）：

- 删除或重命名路径、方法、参数、字段、枚举值；
- 可选变必填，或新增必填的参数、字段、请求头；
- 收紧请求约束（更小的 `maximum`、新的 `pattern`、请求枚举去掉取值）；
- 改类型、`format`、单位、精度、时区；响应字段从必有改成可空；
- 改成功状态码；改分页默认值、上限或默认排序；
- 改变或删除已发布的错误 `code`，或改变它出现的条件；
- 授权变严；幂等可选改必填。

非破坏性：新增路径；新增可选参数或字段；响应新增字段；放宽请求约束；新增错误 `code`；标 `deprecated`；只改文字。客户端要**忽略不认识的响应字段**，对不认识的错误 `code` 按状态码兜底。响应枚举新增取值默认算破坏性，除非契约在该字段上写明「客户端必须容忍未知取值」。

登记破坏性变更的确认文件和自动比较新旧契约的检查脚本，有一个并行任务正在做，**还没有合并**；在那之前，破坏性变更在 PR 描述里单独列出，等维护者确认。

## 旧接口

- 已有的接口不用一次性改。动某一组旧接口时才迁：在 `/api/v1` 下按本页提供新路径，旧路径在契约里标 `deprecated: true`，前端切过去；新旧路径共用同一个 service。
- 旧路径保留到仓库内的前端和 Agent 都不再调用、并且访问日志里连续 14 天没有调用，才删除。
- 迁移顺序按风险：带 `{userId}` 的写接口，交易接口，用 POST/不限方法做读的接口，其余。
- 小程序 `Wx*` 接口（`/wx/*`、`/wxstock/*`、`/wxnews/*`）和 `/stock_data/*`：去留待维护者决定，在此之前不要在它们上面新增功能。

## 新增接口检查清单

安全部分看 [security.md 的清单](security.md#新增接口检查清单)，不在这里重复。

契约先行：

- [ ] 先提交契约（签名、DTO、注解、重新生成的 `openapi.yaml`），评审通过后再写实现。

路径和方法：

- [ ] 路径在 `/api/v1/` 下，资源名是 kebab-case 复数名词，路径里没有动词。
- [ ] 读用 `GET`，没有用 `POST` 做读；用的是具体的 `@GetMapping` 等，没有不限方法的 `@RequestMapping`。
- [ ] 路径、查询参数、请求体里没有 `userId`；管理员接口在 `/api/v1/admin/` 下（前缀待确认），被管理对象叫 `{targetUserId}`。

请求和响应：

- [ ] 响应是 JSON 对象，不是裸字符串；新建返回 201 和 `Location`。
- [ ] 错误是 Problem Details，带稳定的 `code`，每个会返回的错误都在契约里声明。
- [ ] 写接口声明了 `Idempotency-Key`（必填 / 可选 / 不适用并写原因）；交易类必填（待确认）。
- [ ] 列表有分页（`page/size` 或 `limit/cursor`，两种形态待确认）、默认 20、最大 100，契约里有 `maximum`。
- [ ] 时间带偏移，日期是 `YYYY-MM-DD`；金额、价格、数量是 number（待确认）、服务端用 `BigDecimal`，精度写在说明里。
- [ ] 有 `operationId`、`summary` 和权限说明。
- [ ] SSE 接口用 `x-sse-events` 描述了事件。

兼容性：

- [ ] 对照上面的「破坏性」清单：改动算不算破坏性？算的话在 PR 描述里单独列出，等维护者确认。
- [ ] 迁移旧接口：旧路径标了 `deprecated`，新旧路径各有 `AccessControlIT` 用例，前端已切换。

收尾：

- [ ] 重新生成了 `docs/api/` 下的契约（见 [development.md](development.md#接口文档)）。
- [ ] 过了 [security.md 的新增接口检查清单](security.md#新增接口检查清单)。

## 还没定的几条

这几条在 ADR 0028 里标了「待维护者决定」，确认之前按本页的写法做，但可能调整：

- 金额、价格、数量用 number 还是字符串；
- 偏移分页和游标分页并存；
- `/api/v1/admin/` 前缀；
- 交易接口补 `Idempotency-Key`（行为变更，要前端同步改）；
- 旧路径删除前的观察期（暂定 14 天）；
- 小程序 `Wx*` 接口和 `/stock_data/*` 的去留。
