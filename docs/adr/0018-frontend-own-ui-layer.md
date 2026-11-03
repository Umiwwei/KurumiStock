# 0018. 前端去掉 Metronic，Element Plus 加一层自建组件，页面按功能扁平组织

- 状态：提议中
- 日期：2026-11-03

## 背景

前端最早基于 Metronic 模板（Bootstrap + 自带 Sass/JS 组件 + keenicons），后来的页面又陆续直接用 Element Plus 写，
结果同一个站里有两套栅格、两套按钮和表格样式、三种图标，菜单是两级嵌套、很多功能拆成了单独的小页面（持仓、挂单、成交记录各一页，
提交反馈和我的反馈各一页）。[design.md](../agent/design.md) 已经定了「只模仿 Metronic 的布局和视觉风格，不保留它的代码和素材」。

约束：

- 保留现有的美术风格：绿色品牌色、Inter 字体、浅/深色主题、浅灰底白卡片；
- 不改后端接口；
- 旧地址（收藏夹、帮助文档里的链接）不能直接 404。

## 决策

1. **只用 Element Plus + 一层很薄的自建组件**：`src/components/ui/` 下的 `KcPanel`（内容卡片）、`KcStat`（指标卡）、
   `KcAvatar`、`KcChange`（涨跌数字）、`KcChart`（ApexCharts 包装，跟随主题）。页面只用这些和 Element Plus，不再写各自的卡片样式。
2. **样式只有两份全局文件**：`styles/theme.scss` 定义 `--kc-*` 设计变量并覆盖 Element Plus 变量（深色主题挂在 `html.dark`），
   `styles/page.scss` 放页面栅格和少量工具类。涨跌颜色按 A 股习惯：红涨（`--kc-rise`）绿跌（`--kc-fall`）。
3. **页面按功能扁平组织**：菜单只有一级，按「交易 / 智能 / 资讯与社区 / 个人 / 管理」分组；同一功能的子视图放进页面内的标签页
   （例如「持仓与订单」合并了持仓、挂单、成交记录）。原「驾驶舱」改名 Dashboard。
4. **接口调用集中到 `src/api/`**：按领域分文件、带类型，页面不直接拼 URL。
5. **旧地址保留跳转**：路由里的 `legacyRedirects` 把改版前的地址连同查询参数转到新页面。
6. 删除 Metronic 的 Sass、JS 组件、keenicons、演示图片，以及不再使用的 37 个 npm 依赖（Bootstrap、FullCalendar、TinyMCE 等）。

## 考虑过的其他方案

- 继续在 Metronic 外壳里逐页替换：两套样式要长期并存，授权问题也不能了结。
- 换一个完整的后台模板或 UI 库（如 Naive UI、Ant Design Vue）：Element Plus 已经覆盖了需要的组件，换库的迁移成本高，收益只是外观。
- 用 Tailwind 重写样式：要引入新的构建依赖和写法，团队里没有人在用，现有的 Sass 变量体系已经够用。

## 后果

- 前端类型错误和 lint 错误清零，`quality-baseline.json` 调到 0/0，以后新增的错误会直接被拦下。
- 打包体积和依赖数量明显下降；去掉了 Bootstrap 与 Element Plus 的样式冲突。
- 帮助文档 `docs/help/` 里的页面名称、路径要跟着改，改完需要重新入库并跑检索评测（另开 PR）。
- 新页面要遵守「只用 `KcPanel` 等组件和设计变量，不写硬编码颜色」，审阅时要盯住。
