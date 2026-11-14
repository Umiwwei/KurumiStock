# 0028. 接口契约先行：新接口的设计约定、兼容性规则和存量迁移路线

- 状态：提议中（需要维护者确认；除「待维护者决定」表里的事项和正文里标了「待确认」的条目外，其余可以先执行）
- 日期：2026-11-13

> 编号说明：任务最初按 0024 起草，但 0024–0026 已在 main 上，0027 被 `feature/market-stream` 分支（PR #109）占用，所以这篇用 0028。合并前仍按 main 复核编号。

## 背景

[ADR 0006](0006-openapi-generated-from-code.md) 让契约从代码生成，解决了「文档过期」，但没有规定接口**应该长什么样**，也没有「先评审契约、再写实现」这一步。结果是接口风格取决于写它的那一天。

### 现状统计

数据来自 `docs/api/openapi.yaml`（origin/main `20c6b0d6`，2026-11-13）。统计用一段一次性的 Python（`yaml.safe_load` 后遍历 `paths`），**脚本没有入库**；口径如下，需要复核时按口径重算：

- springdoc 会把不限 HTTP 方法的 `@RequestMapping` 展开成 7 个方法（GET/POST/PUT/DELETE/PATCH/HEAD/OPTIONS）。文件里有 16 个这样的路径，展开后占 112 条 operation。下面凡是按「声明」统计的，都把这 16 个路径各算 1 条：262 条 operation 折合 **166 条声明**。
- 「分页」「错误体」这类只看 GET/POST 等具体声明。

| 项目 | 数字 | 说明 |
|---|---|---|
| 路径总数 | **147** | operation 262 条（含展开），声明 166 条 |
| 有版本号的路径 | **20（13.6%）** | 全部在 `/api/v1/` 下；其余 127 个路径没有版本号。Agent 内部接口 `/internal/agent/v1/*` 在另一个文件里，不计入 |
| 命名风格 | snake_case 37、kebab-case 32、camelCase 7、只有单个单词 72 | 前三类按路径里**有没有**这种写法的段统计，「只有单个单词」是不含这三种写法的路径，与前三类互斥。四项加起来 148，比路径数多 1，是因为 `/chat/modify_nickName` 同时属于 snake_case 和 camelCase，被计了两次。同在 `/api/` 下就有 `/api/trade-records`（kebab）和 `/api/user_positions`（snake）；还有 `/projectTodo/*`（camel）、`/stock_data/*`（snake） |
| 单复数不统一 | `user/users`、`order/orders`、`post/posts`、`source/sources`、`article/articles` 都出现 | 例如 `/rss/source`（写）和 `/rss/sources`（读） |
| 路径里写动词 | **41** 个路径含动词段 | 其中 13 个是 login、register、search、read、execute、fetch 这类动作端点；其余 28 个是 CRUD 动词，如 `/api/v1/user-role/add`、`/users/query`、`/weather/delete/{id}`、`/chat/add_friend`、`/projectTodo/create` |
| 带 `{userId}` 的路径 | **21** | 其中 4 个在 `/wxstock/` 下，4 个在 `/api/v1/` 下（`articles/user/{userId}`、`articles/export/{userId}`、`user-role/user/{userId}`、管理员的 `user-management/{userId}`）。另有 3 个路径用查询参数传 `userId`（`/chat/get_unchecked`、`/users/get_predict`、`/api/v1/user-role/add`）。33 个路径的请求体 schema 里有 `userId` 字段（其中一部分是整个 `User` 实体）。路径、查询参数、请求体合计 **56** 个路径出现 `userId` |
| 用 POST 做读 | 显式 `@PostMapping` 做读的 **2** 个：`POST /stock_data/{stock_number}`（查历史行情）、`POST /verify_token` | 另有 **9** 个读接口用不限方法的 `@RequestMapping`（`/chat/get_friend_list/{userId}`、`/chat/get_window_message/{windowId}`、`/chat/get_unchecked`、`/stock_data/info/{n}`、`/stock_data/real/{n}`、`/stock_data/real/recent/{n}`、`/stock_data/history/detail_query`、`/users/get_predict`、`/wxstock/info/{name}`），POST、DELETE 也能调通。反过来，7 个写接口（`/chat` 下 6 个、`/users/set_predict`）用 GET 也能触发 |
| 响应码只有 200 | **161 / 166（97.0%）** | 按展开后的 operation 算是 257 / 262（98.1%）。声明了 200 以外的只有 5 条：通知流（401/429/503）、通知已读（404）、`/api/stats/me/trade-daily`（401）、记忆删除两条（204） |
| 契约里的错误体 | **0** 处 `application/problem+json` | 代码里唯一的错误处理 `@RestControllerAdvice` 是 `AgentProblemHandler`，只作用于 `agent` 包。现有的 409 之类的错误码只写在 `description` 文字里（例如 `confirmPendingAction`），没有声明成响应 |
| 返回裸字符串 | **42** 条声明（25.3%） | 2xx 响应的 schema 是 `type: string`，包括 `"ok"` 这类、导出文本，以及 `/api/orders/market`、`/api/orders/limit` 这样的交易接口；另有 17 条声明没有 2xx 响应体 |
| `Idempotency-Key` | 公开契约里 **0** 处 | 只有 Agent 内部契约的写接口要求它（记忆写入、待确认操作创建） |
| 分页 | 带分页参数的路径 11 个，参数名三套：`page/size`（6）、`pageNum/pageSize`（2）、`limit`（3） | 36 个 GET 直接返回数组；其中只有 `/api/notifications`、`/news/top-read` 有 `limit`，其余 34 个没有任何分页参数。整个文件里带 `maximum` 的参数只有 1 个（`/api/v1/pending-actions` 的 `limit`，≤ 50） |
| 说明文字 | 262 条 operation 里只有 14 条有 `summary`、5 条有 `description` | 小程序 `Wx*` 的 18 个路径、仓库里的前端没有任何地方调用（grep `/wx`、`/wxstock`、`/wxnews`），调用方在仓库之外 |
| 金额和数量 | 服务端用 `BigDecimal`，契约里是 `type: number`（无 `format`）；行情类字段是 `number/double` | Agent 内部契约同样是 `number`，生成 Python 模型时映射成 `Decimal`（`agent/app/contract/gen.py`）。前端按 JS number 处理 |
| 时间 | `format: date-time` 的字段 43 个；实体里大量是不带偏移的 `LocalDateTime` | 迁移里 `timestamptz` 24 处、`timestamp` 38 处，两种并存 |
| 兼容性检查 | 没有 | ADR 0003、0006 都写了「CI 比较新旧契约」，但 `.github/`、`scripts/`、`src/test` 里找不到任何实现（grep `oasdiff`、`breaking` 无结果） |
| Agent 对外接口 | 没有契约 | Agent 服务的 10 个 `/v1/*` 接口（`/v1/chat`、`/v1/tasks*` 等）和 SSE 事件没有提交的契约文件，FastAPI 的 `openapi_url` 被关掉了（`agent/app/main.py`）；它们的错误体是 `{"code": ...}`，和 Java 侧的 Problem Details 也不一样 |

这些问题的代价已经出现过：安全上，[ADR 0005](0005-stateless-jwt-and-record-ownership.md) 提到的「GET 被限制、换 POST 绕过」「路径里的 userId 靠拦截器兜底」都和接口形态有关；工程上，同一个概念（分页、错误码、金额）在每个控制器里各写各的，前端和 Agent 要分别适配。

## 决策

### 1. 流程：新接口一律契约先行

「先写契约、再写实现」，契约评审在代码评审之前。因为 ADR 0006 规定契约由代码生成，这条**不推翻 0006**，而是把它拆成两个提交：

1. **契约提交**：只含控制器接口的签名、请求/响应 DTO、`@Operation`/`@Schema` 注解（写清 summary、错误码、幂等要求、分页上限），方法体不做业务；重新生成的 `docs/api/openapi.yaml`；在 PR 描述里勾选 [api-style.md](../api-style.md) 的检查清单。契约评审看的是 YAML 的 diff，不是 Java。
2. **实现提交**：契约评审通过后才写业务逻辑、`AccessControlIT` 用例和其他测试。契约提交是用来评审的，不要求它单独通过完整的 `./mvnw verify`（空实现可能让集成测试失败），只要求生成的契约和代码一致；完整的本地验证在合并前的最终提交上跑一次（见 AGENTS.md 第 3 步）。实现过程中要改契约，回到第 1 步重新评审，不在实现提交里悄悄改。

对 AI 代理：[AGENTS.md](../../AGENTS.md) 规定改接口契约（`docs/api/` 下的文件）超出 PR 范围时要停下来问维护者，契约先行把「问」落实成一个固定的评审点。是否把它写进 AGENTS.md，由维护者确认后另行修改，这次不改。

### 2. 新接口的约定

细则、正反例和检查清单见 [api-style.md](../api-style.md)，这里只记决定本身。

1. **版本**：新接口放在 `/api/v1/` 下。破坏性变更不改旧路径，只新开 `/api/v2/`（与 ADR 0003 一致），两个版本并存到旧版没有调用方。
2. **资源名**：kebab-case、复数名词（`/api/v1/pending-actions`）。嵌套最多两层。JSON 字段保持 camelCase（与现有一致）。
3. **用 HTTP 方法表达动作，路径里不写动词**：`POST /pending-actions`、`PUT /pending-actions/{id}`、`DELETE /pending-actions/{id}`。确实不是 CRUD 的状态迁移，写成资源下的子动作（先例：`POST /api/v1/pending-actions/{id}/confirm`），动词放在路径最后一段，一律 `POST`。
4. **读操作只用 GET**（可以加 `HEAD`）。过滤条件放查询参数。不使用 POST 做读，也不使用不限方法的 `@RequestMapping`（`security.md` 已有这一条，这里补上契约侧的要求）。
5. **身份只来自 JWT**：路径、查询参数、请求体里一律没有代表「操作者」的 `userId`。「当前用户的资源」就是集合路径本身（`GET /api/v1/orders` 返回当前用户的订单）。管理员读写其他用户的数据放在 `/api/v1/admin/` 下，被管理对象的 ID 在路径里叫 `{targetUserId}`（不叫 `userId`，避免和 `OwnershipInterceptor` 的「本人」校验混淆，也方便 grep），方法上必须有 `@PreAuthorize("hasRole('ADMIN')")`，新增 `/api/v1/admin/**` 时同步加进 `SecurityConfig.ADMIN_PATHS`。
6. **错误**：一律 RFC 9457 Problem Details（`application/problem+json`），必带稳定的 `code`（snake_case，如 `order_not_found`、`idempotency_key_reused`），`detail` 是给人看的、客户端不能靠它做判断。每个接口**在契约里声明**它会返回的错误响应，不能只写在说明文字里。按记录 ID 访问别人的记录仍然是 404（ADR 0005）。
7. **幂等**：每个写接口（POST/PUT/PATCH/DELETE）必须在契约里声明三种之一：`Idempotency-Key` 必填、可选、不适用（并写原因，例如 PUT 本身幂等）。**交易类（下单、撤单、确认待确认操作，以及任何改动资金或持仓的接口）必须必填**。键的格式、24 小时保留、同键异体返回 409 `idempotency_key_reused`，沿用内部接口的约定（`MemoryService`）。键**按用户隔离**（不同用户用同一个键互不影响，也不会借 409 探测别人用过什么键）；交易类的幂等记录必须和交易数据在**同一个数据库事务**里写入，不能放进程内存，否则重启后重试会下两次单。`MemoryService` 只提供格式和冲突语义的参照，存储方式要为交易重新设计。
8. **列表必须分页，并有上限**。默认形态：`page`（从 1 开始）、`size`（默认 20、最大 100），响应 `{ "items": [...], "page": 1, "size": 20, "total": 135 }`。时间序列或会不断追加的列表（通知、成交流水）用游标形态：`limit`（默认 20、最大 100）、`cursor`（不透明字符串），响应 `{ "items": [...], "nextCursor": "..." | null }`。只有这两种；同一类资源不混用。超过上限返回 400 `invalid_argument`，不悄悄截断。上限写进契约的 `maximum`。
9. **时间**：时刻用 RFC 3339、带偏移的字符串（`2026-11-13T09:30:00+08:00`），服务端用 `OffsetDateTime` / `timestamptz`；日期用 `YYYY-MM-DD`，交易日按 `Asia/Shanghai`。新契约里不出现不带偏移的 `LocalDateTime`，也不用 epoch 毫秒。
10. **金额、价格、数量用 JSON number，不用字符串**。依据是调查结果：服务端本来就用 `BigDecimal`，公开契约和 Agent 内部契约里已经全是 `number`，Agent 生成代码把它映射成 `Decimal`，前端按 number 处理；为新接口单独引入字符串会让同一概念有两种表示，前端和 Agent 都要写两套。配套规则：服务端计算一律 `BigDecimal`，新增的金额类字段不用 `double`；契约里写明精度（金额 2 位、价格 3 位、数量 2 位，与现有 Agent 契约的取值一致）；序列化结果不出现科学计数法（实现阶段要验证 Jackson 配置，见「后果」）；客户端做金额运算要用十进制库，只展示时才可以直接用 number。将来出 `/api/v2/` 时可以重新评估字符串。
11. **说明文字**：每个 operation 必须有 `operationId`（camelCase 动宾结构）、`summary`、权限说明。

### 3. 旧接口怎么处理

- **不一次性改**。已有的路径保持原样，继续由 `OpenApiSpecIT` 守着不漂移。
- **迁移时才动**：要改某组旧接口，先在 `/api/v1` 下按本约定提供新路径，旧路径在契约里标 `deprecated: true`，前端切到新路径；旧路径一直保留到仓库内的前端和 Agent 都不再调用、并且后端访问日志里连续 14 天没有调用（Java 每个请求结束时记一行，见 [development.md](../development.md#日志与请求关联)），才删除。
- **优先级按风险排**，不按好不好看：带 `{userId}`、请求体里有 `userId` 的写接口 → 交易接口（缺幂等键、返回裸字符串）→ 用 POST/不限方法做读和 GET 能触发写的接口 → 其余。
- 新旧路径共用同一个 service，不复制业务逻辑；`AccessControlIT` 对新旧路径各有用例，直到旧路径删除。

### 4. 待维护者决定的事项

| 事项 | 说明 | 倾向 |
|---|---|---|
| 小程序 `Wx*` 接口（18 个路径，`/wx/*`、`/wxstock/*`、`/wxnews/*`）的去留 | 仓库内前端不调用，调用方在仓库之外，无法确认是否还在用 | 先确认小程序是否仍在运营；不用了就整组下线，仍在用就冻结（不改、不迁、不扩）并在契约里标 `deprecated` |
| `/stock_data/*` 等旧行情接口 | 前端有 1 处引用，`/api/v1` 下还没有对应的行情读取接口 | 迁移时按本约定在 `/api/v1/market/...` 下新开，具体资源划分另起契约评审 |
| 金额用 number（第 2 条第 10 点） | 兼容现状，但不如字符串精确 | 采用 number，v2 时再评估 |
| 两种分页形态（第 2 条第 8 点） | 偏移 + 游标并存 | 采用，限定适用范围 |
| `/api/v1/admin/` 前缀（第 2 条第 5 点） | 现有管理员接口分散在 `/api/v1/user-management`、`/api/v1/user-role`、`/users` 等路径 | 新接口采用，存量迁移时再归并 |
| 交易接口补 `Idempotency-Key` | 这是行为变更（缺键的请求会被拒绝），前端要同步改 | 迁移到 `/api/v1` 时一并做，不改旧路径 |
| 旧路径删除的观察期 | 暂定访问日志连续 14 天无调用 | 可调整，只要写进迁移验收 |

### 5. SSE 接口的契约写法

SSE 接口在 OpenAPI 里仍是一个 operation：响应类型是 `text/event-stream`，并用扩展字段 `x-sse-events` 列出事件：每个事件的名字、`data` 的 schema（`$ref` 到 `components/schemas`，和普通响应共用一套类型）、是否终态、`id` 的含义、是否支持 `Last-Event-ID` 重连、心跳用什么形式（现在是注释帧 `: ping`）、连接寿命上限。事件 schema 单独定义，不写在说明文字里。支持重连的接口，`Last-Event-ID` / `after` 只是位置，**必须按连接建立时 JWT 里的用户过滤**：带着别人的事件 ID 来，只能得到自己的事件（从该用户最近的事件开始，或按「找不到」处理），不能回放别人的事件。现有的 `GET /api/notifications/stream` 是第一个要补的。

不引入 AsyncAPI：现在只有两处 SSE（Java 通知流；Agent 的 `/v1/chat` 和任务事件流），一份 OpenAPI 加扩展字段够用，多一套工具链的维护成本更高。事件种类明显增多，或要描述 MQ 等非 HTTP 通道时再评估 AsyncAPI。

Agent 对外接口目前没有契约，有一个并行任务正在为它写契约和事件描述，**还没有合并**。本 ADR 只给出原则；该任务采用的具体写法（包括扩展字段名）以它合并后的结果为准，如果和上面不同，再修订本 ADR，不在这里预设它已经存在。

### 6. 契约变更的兼容性规则

**破坏性变更**（必须走新版本路径，或在确认文件里登记后由维护者批准）：

- 删除或重命名路径、HTTP 方法、参数、请求或响应字段、枚举值；
- 参数、请求字段或请求头从可选变必填，或新增必填项；
- 收紧请求约束（更小的 `maximum`、新的 `pattern`、更短的 `maxLength`、请求枚举去掉取值）；
- 改变类型、`format`、单位、精度、时区，或把必有的响应字段改成可空；
- 改变成功状态码（例如 200 改 202）、改变分页默认值或上限、改变默认排序；
- 改变或删除已经发布的错误 `code`，或改变它出现的条件；
- 授权变严（原来普通用户能调，现在要管理员）；幂等语义变化（可选改必填）。

**非破坏性变更**：新增路径；新增可选的请求参数或字段；响应里新增字段；放宽请求约束；新增错误 `code`；标记 `deprecated`；只改文字说明。两条客户端义务写进约定：**忽略响应里不认识的字段**，**对不认识的错误 `code` 按状态码兜底**。响应枚举新增取值默认也算破坏性，除非契约在该字段上明确写了「客户端必须容忍未知取值」。

登记方式：破坏性变更要在专门的确认文件里登记，写清变更内容、受影响的调用方、迁移办法和确认人。登记文件的位置、格式，以及自动比较新旧契约的检查脚本，**有一个并行任务正在做，还没有合并**。在它合并之前，破坏性变更在 PR 描述里单独列出，等维护者确认后才合并。

## 考虑过的其他方案

- **继续代码先行（现状）**：零成本，但上面的统计就是它的结果：同一概念多种写法，风险点（userId 入参、读写混用方法、缺幂等键）靠事后审阅发现。契约评审排在代码评审之后，意见只能变成返工。不选。
- **整体改成契约先行并全部重写**：手写 OpenAPI，用生成器产出服务端接口，一次性把 147 个路径迁完。一致性最好，但要推翻 ADR 0006、同时动前端、小程序、Agent 的所有调用点，改动面大、回滚困难，而且 `Wx*` 的调用方根本不在仓库里，没法验证。不选；新接口先守约定，存量按风险逐组迁，手写契约留到以后痛点明确时再议。
- **只写规范、不加流程**：规范会和 ADR 0006 之前的手写文档一样被忽略。至少要有「契约提交先评审」这一步，和后续的检查脚本守住。
- **GraphQL**：适合前端自由组合字段的场景，但这里的客户端是固定的前端页面、Agent 和 MCP，Agent 的工具参数 Schema 直接从 OpenAPI 导出（ADR 0003）；按字段授权、缓存、N+1 和 SSE 推送都要另外解决，ADR 0005 的「按记录归属校验」也要重做一遍。不选。
- **gRPC**：浏览器要经 grpc-web，Python/Java 之间已经围绕 OpenAPI 生成客户端、MCP 工具也从同一份契约导出；二进制协议对 curl、Postman、nginx 日志都不友好。性能不是当前瓶颈。不选。
- **金额改用字符串**：精度最保险，但与现有 `number` 的契约、Agent 的 `Decimal` 映射、前端处理方式都不一致；单独给新接口用会造成两种表示。留到 v2 评估。

## 后果

- 好处：风险点（身份入参、读写方法、幂等、分页上限）在契约评审时就能看见，不用等到代码评审；新旧接口有了明确的界线，前端和 Agent 少写适配；契约本身成了评审对象。
- 代价：每个新接口多一轮契约评审；契约提交里有空实现，评审人要能读 YAML diff；存量迁移要同时维护新旧两套路径，直到旧路径下线。
- 本 ADR 里依赖尚未存在的东西的部分：兼容性检查脚本和确认文件（并行任务，未合并）、Agent 对外契约（并行任务，未合并）。在它们合并之前，这两件事靠人工评审。
- 需要在实现阶段验证、现在不能下结论的几点：Jackson 序列化 `BigDecimal` 是否会出现科学计数法；`/api/v1/admin/**` 与 `SecurityConfig.ADMIN_PATHS` 的配合；统一的 Problem Details 处理器要覆盖公开接口，不能只靠 `AgentProblemHandler`。

### 迁移路线

| 阶段 | 内容 | 验收标准 |
|---|---|---|
| 0 | 文档：本 ADR、[api-style.md](../api-style.md)、对 development.md 和 CONTRIBUTING.md 的引用 | 维护者确认本 ADR 并回答「待维护者决定」里的各项；状态改为已接受 |
| 1 | 把流程变成检查：对新增或修改的 operation 检查路径命名、`/api/v1/` 前缀、无 `userId` 入参、错误响应已声明、写接口声明幂等、列表有分页和上限；兼容性检查接入（并行任务）；存量违规写成基线文件，只减不增（做法同 `frontend/quality-baseline.json`） | 新接口违反约定时本地检查失败；基线文件提交；对一次故意制造的破坏性变更检查能拦住 |
| 2 | 按风险迁存量：带 `userId` 的写接口 → 交易接口（补幂等键、结构化响应）→ POST/不限方法的读接口和 GET 能触发写的接口。每组一个 PR | 每组迁完：新路径在 `/api/v1`、旧路径标 `deprecated`、前端已切换、`AccessControlIT` 新旧路径都有用例、基线数字下降。阶段结束时：路径含 `{userId}` 的接口从 21 降到只剩 `Wx*`（等维护者决定）；声明里不限方法的 `@RequestMapping` 从 16 降到 0 |
| 3 | 公开接口统一的 Problem Details 处理器和分页响应；SSE 事件契约（含 Agent 并行任务的成果）；Jackson 金额序列化验证 | 公开契约里 `application/problem+json` 覆盖所有新接口；`GET /api/notifications/stream` 有 `x-sse-events`；金额序列化有测试 |
| 4 | 删除没有调用方的旧路径；`Wx*` 按维护者的决定下线或冻结 | 前端和 Agent 不再引用、访问日志连续 14 天无调用后才删；每次删除单独一个 PR，契约同步 |

每个阶段的 PR 都按 [AGENTS.md](../../AGENTS.md) 走一轮审阅、核实、本地验证和评论；阶段 2、3、4 会改 `docs/api/` 下的契约文件，范围要在各自的 PR 里单独说明、需要时先问维护者。
