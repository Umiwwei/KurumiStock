# kurumi-agent

KurumiStock 的智能助手服务（Python）。P0 阶段只有**评测框架**和第一批冷启动用例，Agent 本身在 P1 实现。
设计见《KurumiStock Agent 设计方案》的「Agent 评测体系」一节。

```bash
cd agent
uv sync
uv run python -m evals check                 # 检查用例格式和数据集规则
uv run pytest                                # 评测框架自己的测试

# 需要 PostgreSQL 的部分（账号要有 CREATEDB 权限）
export EVAL_DB_URL=postgresql://kurumi:kurumi@localhost:5432/postgres
uv run python -m evals check --db            # 在 Flyway 迁移后的库上装载每个 fixture，算出期望值
uv run pytest                                # 会多跑数据库相关的测试
```

## 目录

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
tests/              评测框架自己的测试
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
