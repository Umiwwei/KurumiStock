# KurumiStock 前端

Vue 3 + Vite + Pinia，UI 组件和布局外壳都用 Element Plus，图标用 `@element-plus/icons-vue`。整体架构见 [docs/architecture.md](../docs/architecture.md)。

## 开发

```bash
npm ci                    # 安装依赖（连不上镜像源见 docs/development.md 常见问题）
npm run dev               # http://localhost:5173，后端需要在 :8080 运行
```

演示账号：`demo@kurumi.local / demo123`，`admin@kurumi.local / admin123`。

## 脚本

| 命令 | 作用 |
|---|---|
| `npm run dev` | 开发服务器 |
| `npm run build-only` | 生产构建，输出到 `dist/` |
| `npm run check-baseline` | 类型错误和 lint 错误不能超过 `quality-baseline.json`（CI 也跑这个） |
| `npm run check-api-types` | `src/api/generated/openapi.d.ts` 要和 `docs/api/openapi.yaml` 一致（CI 也跑这个） |
| `npm run gen:api` | 契约变了之后重新生成 `src/api/generated/openapi.d.ts`，和契约一起提交 |
| `npm run type-check` | 只做类型检查 |
| `npm run lint` | ESLint，**带 `--fix`，会直接改文件** |
| `npm run build` | 类型检查 + 构建 |

## 约定

- **接口类型**：来自契约，`src/api/generated/openapi.d.ts` 由 `npm run gen:api` 从 `docs/api/openapi.yaml` 生成，不要手改；`src/api/*.ts` 通过 `contract.ts` 的 `Schemas` / `RequireKeys` 引用它（`trading`、`notifications`、`memory` 已迁移，其余仍是手写类型，迁移时同理）。契约变了要重新生成并一起提交，`npm run check-api-types` 检查是否过期。
- **请求后端**：按领域写在 `src/api/`（`trading`、`community`、`personal`、`admin`）里，页面只调这些函数；新接口也加到这里。全局 axios 拦截器会自动带上 `Authorization: Bearer <token>`，令牌过期时跳回登录页。后端地址取 `.env` 里的 `VITE_APP_API_URL`。
- **显示别人的用户名、头像**：用 `core/services/ProfileService.ts` 的 `fetchProfile` / `fetchProfiles`，不要请求 `/users`（只有管理员能用）或 `/users/{id}`（只能看本人）。
- **不要在前端放任何密钥**：`VITE_` 开头的变量会被打包进浏览器代码。前端也不直接调用大模型，智能助手由后端提供。
- **智能助手「小祥」**（`src/views/assistant/AssistantPage.vue`）：通过 `core/services/AgentService.ts` 调 Agent 服务的 `POST /v1/chat`（SSE），地址取 `.env` 里的 `VITE_AGENT_API_URL`，带同一个登录令牌。给用户看的错误提示、工具进度文案都在 `core/data/agentMessages.ts`，按错误码映射，不用模型生成的文字。模型的回答先转义 HTML 再渲染 Markdown。
- **质量基线**：类型错误和 lint 错误都已清零（`quality-baseline.json` 是 0），不要再新增。
- **界面**：只用 Element Plus 组件和 `@element-plus/icons-vue` 图标。颜色、圆角、阴影只用 `src/styles/theme.scss` 里的 `--kc-*` 变量，不要在页面里写死颜色（深色模式靠这些变量切换）。行情颜色按 A 股习惯红涨绿跌：`--kc-rise`、`--kc-fall`，涨跌数字用 `KcChange`。
- **页面骨架**：页面根元素用 `.kc-page`，并排的区块用 `.kc-grid`（`--stats` 指标卡、`--main-side` 主内容加侧栏、`--halves`、`--thirds`）。内容卡片一律用 `KcPanel`（标题、副标题、右上角操作区；表格贴边时加 `flush`），指标卡用 `KcStat`，头像用 `KcAvatar`，图表用 `KcChart`（已套好主题，切换明暗自动重绘）。这几个组件在 `src/components/ui/`。
- **侧栏菜单**改 `src/layouts/menu.ts`，只有一级；同一模块的子功能放在页面里用 `el-segmented` 切换。管理员菜单放在 `admin: true` 的分组里，对应路由加 `meta.admin`。顶栏标题取路由的 `meta.pageTitle`，子页面用 `meta.parent` 显示上级链接。
- **改版前的地址**（`/financial/table` 等）在 `src/router/index.ts` 的 `legacyRedirects` 里跳到新页面，不要删。

## 目录

| 目录 | 内容 |
|---|---|
| `src/views/` | 页面，按模块分目录：`dashboard/`、`trade/`（行情交易、持仓与订单、自选股、历史行情）、`assistant/`、`news/`、`forum/`、`messages/`、`notifications/`（通知中心）、`personal/`（待办、笔记、天气、意见反馈）、`admin/`、`auth/`、`errors/` |
| `src/api/` | 按领域封装的后端接口和类型 |
| `src/components/ui/` | 全站通用组件：`KcPanel`、`KcStat`、`KcAvatar`、`KcChange`、`KcChart` |
| `src/composables/` | `useQuotes`：股票名称和最新价的页面级缓存；`useNotificationUnread`：顶栏和通知中心共用的未读数轮询 |
| `src/core/` | `services/`（`ApiService`、`JwtService`、`ProfileService`、`AgentService`）、`helpers/`（格式化、下载、安全 Markdown）、`data/`（智能助手文案） |
| `src/stores/` | Pinia：`auth`、`theme` |
| `src/router/` | 路由 |
| `src/layouts/` | 布局外壳：`AppLayout`、`AuthLayout`、`SystemLayout`，菜单 `menu.ts` |
| `src/styles/` | `theme.scss`（设计变量）、`page.scss`（全局基础样式和工具类） |
| `scripts/` | `check-baseline.mjs`；`gen-api-types.mjs`、`check-api-types.mjs`（共用 `api-types.mjs`）生成和检查接口类型 |
