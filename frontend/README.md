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
| `npm run type-check` | 只做类型检查（目前有存量错误，会失败） |
| `npm run lint` | ESLint，**带 `--fix`，会直接改文件** |
| `npm run build` | 类型检查 + 构建；存量类型错误清完之前会失败，先用 `build-only` |

## 约定

- **请求后端**：用 `ApiService`，或者直接 `import axios`。全局 axios 拦截器会自动带上 `Authorization: Bearer <token>`，令牌过期时跳回登录页。后端地址取 `.env` 里的 `VITE_APP_API_URL`。
- **显示别人的用户名、头像**：用 `core/services/ProfileService.ts` 的 `fetchProfile` / `fetchProfiles`，不要请求 `/users`（只有管理员能用）或 `/users/{id}`（只能看本人）。
- **不要在前端放任何密钥**：`VITE_` 开头的变量会被打包进浏览器代码。前端也不直接调用大模型，智能助手由后端提供。
- **智能助手「小祥」**（`src/views/crafted/Financial/Chat.vue`）：通过 `core/services/AgentService.ts` 调 Agent 服务的 `POST /v1/chat`（SSE），地址取 `.env` 里的 `VITE_AGENT_API_URL`，带同一个登录令牌。给用户看的错误提示、工具进度文案都在 `core/data/agentMessages.ts`，按错误码映射，不用模型生成的文字。模型的回答先转义 HTML 再渲染 Markdown。
- **质量基线**：不要新增类型错误或 lint 错误；修掉一些之后，把 `quality-baseline.json` 里的数字改小。
- **新页面**用 Element Plus 组件和 `@element-plus/icons-vue` 图标，颜色、间距用 `src/styles/theme.scss` 里的 `--kc-*` 变量，不再用 Bootstrap / Metronic 的类名和 keenicons。部分旧页面还没迁移，仍依赖 Metronic 的样式和 JS 组件；移除完成之前仍视为未完成（见 [docs/agent/design.md](../docs/agent/design.md#已定事项)）。
- **侧栏菜单**改 `src/layouts/menu.ts`，页面标题和面包屑取路由的 `meta.pageTitle`、`meta.breadcrumbs`。

## 目录

| 目录 | 内容 |
|---|---|
| `src/views/` | 页面，按功能分目录（`forum/`、`chat/`、`news/`、`crafted/finance/` 等） |
| `src/components/` | 通用组件，以及还没迁移的 Metronic 组件 |
| `src/core/services/` | `ApiService`、`JwtService`、`ProfileService` |
| `src/stores/` | Pinia：`auth`、`theme` |
| `src/router/` | 路由 |
| `src/layouts/` | 布局外壳：`AppLayout`、`AuthLayout`、`SystemLayout`，菜单 `menu.ts` |
| `src/styles/` | 全局样式和设计变量 |
| `scripts/` | `check-baseline.mjs` |
