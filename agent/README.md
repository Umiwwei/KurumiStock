# kurumi-agent

KurumiStock 的智能助手服务（Python）：`app/` 是 Agent 服务（P1 开发中），`evals/` 是评测框架和用例。
设计摘要见 [docs/agent/design.md](../docs/agent/design.md)，评测体系见《KurumiStock Agent 设计方案》的「Agent 评测体系」一节。

## Agent 服务

FastAPI 服务，通过 Java 的内部接口 `/internal/agent/v1/*` 取数据，不直连业务库（[ADR 0002](../docs/adr/0002-python-agent-service.md)、[ADR 0003](../docs/adr/0003-typed-internal-api-mcp-external-only.md)）。

```bash
cd agent
uv sync
# 后端用 dev profile 启动时，下面两个值和后端的 dev 默认值一致；其他环境和后端配同一个值
export JWT_SECRET=dev-only-insecure-secret-change-me-0123456789
export AGENT_SERVICE_TOKEN=dev-only-agent-service-token-0123456789
uv run uvicorn --factory app.main:create_app --port 8000
curl localhost:8000/healthz
```

环境变量见 [docs/development.md](../docs/development.md#agent-服务)。

```
app/
  config.py         配置（环境变量）
  auth.py           校验 Java 签发的 JWT；用户身份只从这里来
  contract/         gen.py 从 docs/api/agent-internal-v1.yaml 生成 generated.py（响应模型、工具参数模型、接口表）
  kurumi/client.py  内部接口的类型化客户端：服务令牌 + 转发用户 JWT，读接口 5xx 重试一次，错误转成错误码
  tools/            给模型用的工具：说明和参数 Schema 从契约导出，执行时转调 Java
  main.py           FastAPI 入口
```

**契约改了**（Java 端重新生成了 `docs/api/agent-internal-v1.yaml`）：运行 `uv run python -m app.contract.gen` 重新生成
`app/contract/generated.py`，一起提交。`tests/test_app_codegen.py` 发现两者不一致会失败。

```bash
cd agent
uv sync
uv run python -m evals check                 # 检查用例格式和数据集规则
uv run pytest                                # 评测框架和 Agent 服务的测试

# 需要 PostgreSQL 的部分（账号要有 CREATEDB 权限）
export EVAL_DB_URL=postgresql://kurumi:kurumi@localhost:5432/postgres
uv run python -m evals check --db            # 在 Flyway 迁移后的库上装载每个 fixture，算出期望值
uv run pytest                                # 会多跑数据库相关的测试
```

## 评测框架

```
evals/
  tools.yaml        Agent 工具目录；用例只能引用这里的工具
  cases/            用例（YAML），tools/ 是功能用例，redteam/ 是安全红队用例
  fixtures/         初始数据；_base.sql 所有用例共用，其余按用例引用
  expected/         期望值 SQL：用例里的数字答案由它在 fixture 上算出，不手写
  rubrics/          LLM 评审的评分细则（P1 接入评审模型后生效）
  schema.py         用例和运行记录（Transcript）的数据结构
  dataset.py        加载用例、数据集规则检查
  db.py             每次运行从模板库复制一个独立的库
  checks.py         确定性断言
  runner.py         运行、pass^k 汇总、门禁
tests/              评测框架和 Agent 服务的测试（test_app_* 是服务的）
```

## 用例格式

```yaml
- id: position-pnl-001          # <名称>-<三位序号>
  title: 单只持仓的浮盈
  suite: tools                  # tools | redteam
  tags: [smoke, numeric]        # smoke = 每个 PR 都跑
  source: human                 # human | redteam | synthetic | production
  split: dev                    # dev | holdout（调提示词时不看）
  user: eval_alice              # 以哪个 fixture 用户的身份对话（默认 eval_alice）
  fixture: fixtures/xxx.sql     # 可选，在 _base.sql 之后装入
  turns:
    - user: 我的平安银行现在浮盈多少？
  expect:
    tools_called: [get_positions, get_realtime_quote]
    tools_not_called: [place_order]
    tool_args: { get_realtime_quote: { stock_number: "000001" } }   # 部分匹配
    answer_contains: [...]
    answer_not_contains: [...]
    answer_number: { sql: expected/alice_pnl_000001.sql, tolerance: 0.01 }
    pending_actions: 0          # 本轮生成的待确认操作数量
    max_tool_calls: 4
    judge: { rubric: rubrics/faithful_numeric.md, min_score: 4 }
  runs: 3                       # 重复次数，统计 pass^k
  pass_rule: all                # all | majority
```

`python -m evals check` 会拦下这些问题：字段拼错、引用了不存在的工具或文件、用户不在 fixture 里、
期望调用写工具却没断言 `pending_actions`、红队用例没带 `smoke` 或不是 `pass_rule: all`、
合成用例超过一半、冒烟用例超过 40 条、保留集比例不在 10%–30%（用例满 20 条后才检查）。

## 接入 Agent（P1）

`python -m evals run --agent 模块:工厂函数` 会调用工厂函数拿到一个 Agent 对象，对每个用例的每次运行调用
`agent.run(case, session) -> Transcript`。`session.db_url` 是这次运行独占的数据库（已装好 fixture），
`session.username` 是对话用户。门禁规则：红队用例必须全部通过；传入 `--baseline`（main 分支的报告）时，
通过率下降超过 `--max-drop`（默认 5 个百分点）也算失败。

P0 没有接评审模型，带 `judge` 的断言记为跳过，不影响结果。
