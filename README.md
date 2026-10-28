# KurumiStock
A stock simullator .

# 功能规划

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

# 本地运行

**环境要求**：JDK 21、PostgreSQL 16（或 Docker）、Node.js 22、Python 3.12+ 与 [uv](https://docs.astral.sh/uv/)（只有跑评测才需要）

```bash
# 1. 启动 PostgreSQL（库 kurumi，账号 kurumi/kurumi）
docker compose up -d               # 或者用本机已有的 PostgreSQL 建同名库和账号

# 2. 启动后端（http://localhost:8080）
#    Flyway 启动时自动建表；默认的 dev profile 还会装入演示数据（db/demo/afterMigrate.sql，可重复执行）
./mvnw spring-boot:run

# 3. 启动前端（http://localhost:5173）
cd frontend && npm ci && npm run dev
```

演示账号：`demo@kurumi.local` / `demo123`（普通用户），`admin@kurumi.local` / `admin123`（管理员）。

后端环境变量：

| 变量 | 说明 | 默认值 |
|---|---|---|
| `DB_URL` / `DB_USERNAME` / `DB_PASSWORD` | 数据库连接 | `localhost:5432/kurumi`，kurumi/kurumi |
| `JWT_SECRET` | 签发登录令牌的密钥，至少 32 字节；生产环境必填 | dev profile 下有一个不安全的默认值 |
| `CORS_ALLOWED_ORIGINS` | 允许跨域的前端地址，逗号分隔 | `http://localhost:5173` |
| `SPRING_PROFILES_ACTIVE` | 生产环境设为 `prod` 之类的非 dev 值，就不会装入演示数据 | `dev` |

说明：
- 所有接口（登录、注册除外）都要带 `Authorization: Bearer <token>`，令牌由 `POST /login` 签发；
  用户只能访问自己的数据，管理接口需要管理员角色。
- 前端不再直连任何大模型，也不保存任何第三方 Key；智能助手按 Agent 设计方案在后续阶段由后端提供。
- 股票基础信息来自 `frontend/src/assets/stock.json`；行情数据是 `db/gen_demo_data.py` 生成的模拟数据，
  只有 000001、600519、000858、601318、300750、600036、002594、688018 这几只有行情。
- 新闻情感分析依赖的 `localhost:5000/analyze` 服务、必盈实时行情等外部接口不在本仓库中，相关功能不可用。

# 测试与 CI

```bash
./mvnw verify                      # 后端单元测试 + 集成测试（*IT，跑在真实 PostgreSQL 上）
```

集成测试默认用 Testcontainers 启动 PostgreSQL（需要 Docker）。没有 Docker 时，
可以指向一个空库：`TEST_DB_URL=jdbc:postgresql://localhost:5432/kurumi_test ./mvnw verify`。

Agent 评测框架在 `agent/`，用法见 [agent/README.md](agent/README.md)。

GitHub Actions（`.github/workflows/ci.yml`）在每个 PR 上跑三项：后端 `verify`、前端构建与质量基线
（类型错误和 lint 错误只能比 `frontend/quality-baseline.json` 少）、评测框架自检。

链路追踪用自托管 Langfuse，部署方法见 `deploy/langfuse/docker-compose.yml` 文件头。

# 项目结构
```
Kurumistock/
│
├── frontend/                 # Vue前端项目
│   ├── public/               # 静态资源
│   ├── src/                  # Vue源代码
│   │   ├── assets/           # 图片等资源
│   │   ├── components/       # Vue组件
│   │   ├── router/           # Vue Router
│   │   ├── store/            # Vuex store
│   │   ├── views/            # 页面级组件
│   │   ├── App.vue           # 根组件
│   │   └── main.js           # 入口文件
│   ├── package.json          # npm配置文件
│   └── vue.config.js         # Vue CLI配置文件
│
├── backend/                  # Spring Boot后端项目
│   ├── src/
│   │   ├── main/
│   │   │   ├── java/com/xinwei/kurumistock/
│   │   │   │   ├── config/               # 配置类
│   │   │   │   ├── controller/           # 控制器
│   │   │   │   ├── model/                # 数据模型
│   │   │   │   ├── repository/           # 数据访问层
│   │   │   │   ├── service/              # 业务逻辑层
│   │   │   │   └── BackendApplication.java      # 启动类
│   │   │   └── resources/
│   │   │       ├── static/               # 静态资源
│   │   │       ├── templates/            # 模板文件
│   │   │       └── application.properties # 配置文件
│   │   └── test/                         # 测试代码
│   └── pom.xml                           # Maven配置文件
│
├── .gitignore                # Git忽略文件
└── README.md                 # 项目说明文档
```
# 后端结构
1. config 包
   作用：包含应用程序的配置类。
    - 存放各种 Spring 配置类，如数据源配置、安全配置、Web MVC 配置等。
    - 通常使用 @Configuration 注解标记这些类。
      例如：DatabaseConfig.java, SecurityConfig.java, WebConfig.java

2. controller 包
   作用：包含 HTTP 请求处理器。
    - 处理来自客户端的 HTTP 请求，并返回响应。
    - 通常使用 @RestController 或 @Controller 注解标记这些类。
    - 负责请求的路由和简单的请求处理逻辑。
      例如：UserController.java, MarketDataController.java

3. model 包
   作用：包含应用程序的数据模型（实体类）。
    - 代表数据库表的 Java 对象。
    - 通常使用 JPA 注解（如 @Entity）标记这些类。
    - 可能还包括 DTO（数据传输对象）和 VO（视图对象）。
      例如：User.java, MarketData.java

4. repository 包
   作用：包含数据访问层接口。
    - 定义与数据库交互的方法。
    - 通常扩展 Spring Data 接口，如 JpaRepository。
    - 使用 @Repository 注解标记这些接口。
      例如：UserRepository.java, MarketDataRepository.java

5. service 包
   作用：包含业务逻辑处理类。
    - 实现核心业务逻辑。
    - 协调不同的 repository 和外部服务。
    - 通常使用 @Service 注解标记这些类。
      例如：UserService.java, MarketDataService.java

6. util 包
   作用：包含通用工具类。
    - 存放可以在整个应用程序中重用的辅助方法和类。
    - 通常是静态方法的集合或通用功能的实现。
      例如：DateUtils.java, StringUtils.java



# 参考网站

stockscan.io/stock-market-simulator  
MT5 https://www.metaquotes.net/en/metatrader5  
东方财富 https://quote.eastmoney.com/center/  

# 参考资料

菜鸟教程 Python量化交易
https://www.runoob.com/python-qt/qt-step1.html  
股市接口
https://github.com/akfamily/akshare

# 技术栈

- 后端：Java 21、Spring Boot 4.1、Spring Security（JWT）、MyBatis-Plus（新代码改用 jOOQ，逐步迁移）、PostgreSQL 16 + Flyway
- 前端：Vue 3、Vite、Pinia，Node.js 22
- Agent（规划中）：Python 3.12、FastAPI、LangGraph、Langfuse

# **分支管理**
理论上  
不能在main和develop分支上直接修改  
添加功能时，基于develop分支新建分支，命名为feature-xxx，功能完成后合并回develop  
develop的一个版本稳定后，合并到main分支  
**一定**保证develop上的代码能够通过编译

# git命令 参考

1. **克隆仓库 (Clone)**: 从远程仓库克隆一份代码到本地。
   ```
   git clone <远程仓库地址>
   ```

2. **拉取更新 (Pull)**: 从远程仓库拉取最新的代码更新到本地。

***在执行PULL前提交或舍弃之前的编辑***

   ```
   git pull
   ```

若出现冲突

3. **推送更新 (Push)**: 将本地的代码推送到远程仓库。
   ```
   git push
   ```

4. **分支管理 (Branch)**: 创建、切换、合并分支等。
    - 创建分支: `git branch <分支名>`
    - 切换分支: `git checkout <分支名>`
    - 合并分支: `git merge <分支名>`

5. **冲突解决 (Merge)**: 当多人修改同一文件时,需要手动解决合并冲突。

6. **状态查看 (Status)**: 查看当前分支的状态,包括工作区、暂存区和远程仓库的差异。
   ```
   git status
   ```

7. **提交更改 (Commit)**: 将工作区的变更提交到本地仓库。
   ```
   git add <文件名>
   git commit -m "提交说明"
   ```
   可以通过IDEA的可视化界面完成


8. **代码回退 (Reset)**: 取消某次提交或恢复某个文件到指定版本。
    - 取消上一次提交: `git reset HEAD~1`
    - 恢复文件到指定版本: `git checkout <提交ID> <文件名>`

9. **分支对比 (Diff)**: 查看当前分支与其他分支的差异。
   ```
   git diff <分支名>
   ```
10. **git clean 命令**用于从工作目录中删除**未跟踪的文件**。

**清理工作目录**: 在准备部署或打包项目时,可以使用 `git clean` 命令清理工作目录,删除那些没有被 Git 跟踪的文件和目录。

```
git clean -df
```

`-d`: 删除未跟踪的目录  
`-f`: 强制删除
需要注意的是,`git clean` 命令会删除所有未被 Git 跟踪的文件和目录,因此使用时需要谨慎。在实际操作前,可以先使用 `-n`
参数进行预览,确认删除的内容是否符合预期。

```
git clean -dn # 预览将要删除的内容
git clean -df # 执行删除操作
```

11. **IDEA的git图形化界面**  
    Checkout 即git checkout 变更到某分支  
    New Branch from <kbd>develop</kbd> :   
   从 develop 分支创建一个新的分支。这个新分支会完全复制 develop 分支的内容。  
    Checkout and Rebase onto <kbd>main</kbd> :   
   切换到当前分支,并将当前分支的提交记录"重放"到 main 分支上。这样可以将当前分支的提交变更整合到 main 分支上。  
    Compare with <kbd>main</kbd> :  
    比较当前分支与 main 分支之间的差异。这可以帮助你了解当前分支相比于 main 分支有哪些变更。  
    Show Diff with Working Tree:  
    显示当前工作目录中的文件与最后一次提交之间的差异。这可以帮助你查看当前有哪些未提交的变更。  
    Rebase <kbd>main</kbd> onto <kbd>develop</kbd> :  
    将 main 分支的提交记录"重放"到 develop 分支之上。这可以将 main 分支的变更合并到 develop 分支,并保持线性的提交历史。  
    Merge <kbd>develop</kbd> into <kbd>main</kbd> :  
    将 develop 分支合并到 main 分支。这将把 develop 分支上的所有变更合并到 main 分支中。

