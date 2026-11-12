# KurumiStock

模拟炒股平台：行情查询、模拟交易（市价单 / 限价单）、自选与持仓、站内通知（成交/撤单提醒）、财经新闻与 RSS、论坛、好友聊天、客服反馈，以及微信小程序入口。正在接入智能助手（Agent），取代原来散落在前端的 AI 调用。

- 后端：Java 21、Spring Boot 4.1、Spring Security（JWT）、MyBatis-Plus（新代码用 jOOQ）、PostgreSQL 16 + Flyway
- 前端：Vue 3、Vite、Pinia、Element Plus
- 消息（[ADR 0026](docs/adr/0026-default-outbox-in-process-consumers.md)）：交易事件默认由 PostgreSQL Outbox + 进程内消费者生成通知和每日统计；可切换 RocketMQ。行情 Kafka 在本地默认关闭，`deploy/app` 默认部署开启并通过独立消费组推送报价
- Agent：Python 3.12、FastAPI、LangGraph、Langfuse（P0 已完成评测框架，服务本身从 P1 开始）

## 快速开始

需要 JDK 21、Docker、Node.js 22。

```bash
docker compose up -d                  # PostgreSQL
./mvnw spring-boot:run                # 后端 http://localhost:8080（自动建表、装入演示数据）
cd frontend && npm ci && npm run dev  # 前端 http://localhost:5173
```

消息队列是可选的，只有验证 Kafka / RocketMQ 时才需要：

```bash
docker compose --profile messaging up -d   # 单节点 Kafka:9092、RocketMQ:9876
```

运行方式和配置见 [docs/development.md](docs/development.md#消息队列可选)。

演示账号：`demo@kurumi.local / demo123`（普通用户），`admin@kurumi.local / admin123`（管理员）。

环境变量、测试、常见问题见 [开发指南](docs/development.md)。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/architecture.md](docs/architecture.md) | 系统组成、后端分层、一次请求怎么走 |
| [docs/development.md](docs/development.md) | 环境、启动、环境变量、测试、CI、常见问题 |
| [docs/security.md](docs/security.md) | 认证与访问控制约定、新增接口检查清单、已知缺口 |
| [docs/database.md](docs/database.md) | Flyway 迁移规则、演示数据、持久层注意事项 |
| [docs/api/openapi.yaml](docs/api/openapi.yaml) | 接口文档（由代码生成，CI 校验） |
| [docs/api/agent-internal-v1.yaml](docs/api/agent-internal-v1.yaml) | Agent 内部接口契约（由代码生成，CI 校验） |
| [docs/adr/](docs/adr/) | 架构决策记录 |
| [docs/agent/design.md](docs/agent/design.md) | 智能助手设计摘要与落地路线 |
| [agent/README.md](agent/README.md) | Agent 评测框架与用例格式 |
| [frontend/README.md](frontend/README.md) | 前端开发说明 |
| [deploy/app/README.md](deploy/app/README.md) | 单机部署（云服务器，docker compose） |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 分支、提交、PR 与 CI 要求 |

## 目录

```
src/                 Spring Boot 后端（main/java、main/resources/db 迁移与演示数据、test 集成测试）
frontend/            Vue 前端
agent/               智能助手：evals/ 评测框架（P1 起加入 app/ 服务）
docs/                文档
db/                  演示数据生成脚本
deploy/app/          单机部署栈（docker compose：后端 + Agent(RAG) + 前端 + 定时新闻入库 + MCP）
deploy/messaging/    RocketMQ 单节点 broker 配置（docker-compose.yml 的 messaging profile）
deploy/langfuse/     自托管 Langfuse
docker-compose.yml   本地 PostgreSQL
```

## 功能规划

最初的课程项目规划，部分功能尚未实现或依赖仓库外的服务（新闻情感分析的 `localhost:5000/analyze`、必盈实时行情等）。

<details>
<summary>展开</summary>

| 分类          | 功能                             |
|-------------|--------------------------------|
| 用户管理        | 常规用户管理（七字经+排序+API）             |
|             | 增加密码通过邮箱找回                     |
|             | 昵称、头像等个人信息管理                   |
| 权限管理        | 常规用户管理（七字经+排序+API）             |
|             | 增加密码通过邮箱找回                     |
| 用户创作内容      | 用户日记，记录每日想法                    |
|             | 用户文章管理                         |
| 数据仓库        | 24小时从对应网站拉取行情数据，保存进数据库         |
|             | 对数据进行管理                        |
| 行情查询        | 显示国内外期货股票及汇率指标                 |
|             | 显示某个指标的行情K线，要用K线图显示（蜡烛图）       |
| 客服系统        | 客服用户管理（工号）                     |
|             | 客服记录管理                         |
|             | 客服对话窗                          |
|             | AI客服                           |
| 持仓管理        | 管理用户持仓，显示当前交易，历史交易及统计          |
|             | 自选管理                           |
| 交易管理        | 下单、平仓、撤单等管理                    |
|             | 下单的时候要能实时下单和挂单下单，参考MT5的挂单功能    |
| 反馈系统        | 调查问卷                           |
|             | 投诉反馈功能                         |
| 财经新闻        | 录入财经新闻                         |
|             | 显示财经新闻、可进行评论，滚动显示              |
| 深度学习分析      | 根据财经新闻以及大盘行情，利用NLP应用生成投资建议     |
| 用户论坛管理      | 用户发帖功能，评论、回复功能                 |
|             | 日志管理                           |
| 微信小程序       | 和微信挂接，从微信也可点菜单进入               |
|             | 需要拉取用户信息                       |
|             | 用户可从微信注册                       |
| 日志管理        | 程序日志管理（所有的操作）                  |
| 天气信息和todo列表 | 获取天气信息并显示管理                    |
|             | todo管理系统，像是之前的作业               |
| 驾驶舱         | 每个人做自己part的驾驶舱，对自己part的数据进行可视化 |

</details>

## 参考

- 模拟炒股：[stockscan.io](https://stockscan.io/stock-market-simulator)、[MetaTrader 5](https://www.metaquotes.net/en/metatrader5)、[东方财富行情中心](https://quote.eastmoney.com/center/)
- 数据接口：[AKShare](https://github.com/akfamily/akshare)
- 入门：[菜鸟教程 Python 量化交易](https://www.runoob.com/python-qt/qt-step1.html)
