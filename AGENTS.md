# AI 代理工作约定

所有在这个仓库里写代码、开 PR、审阅 PR 的 AI 代理（Claude Code、Codex 等）都按这一页做。
分支、提交、PR 描述的通用规范见 [CONTRIBUTING.md](CONTRIBUTING.md)，环境与命令见 [docs/development.md](docs/development.md)，这里只写代理额外要遵守的流程。

## PR 流程

自己开的 PR，以及被要求审阅的 PR，都要走完下面的步骤才能合并。Claude Code 里可以用 `/review-pr <PR 编号>` 一次跑完。

### 1. DeepSeek 审阅（只审一轮）

```bash
python3 scripts/deepseek_review.py --base origin/main --head <PR 分支> --description <PR 描述文件> --output <结果文件>
```

- 模型固定（脚本里写死了），不要换：主用 OpenCode Go 的 `deepseek-v4.1-flash`，出故障时脚本自动切到 DeepSeek 官方的 `deepseek-flash`。
- Key 在环境变量 `OPENCODE_API_KEY`、`DEEPSEEK_API_KEY` 里，至少配一个，不要打印，也不要写进文件或日志。
- PR 描述文件里放 PR 的标题和正文，从 GitHub 上取。这个文件和结果文件都放在仓库外面（比如临时目录），不要提交。
- 只对 PR 的完整 diff 审一轮（`--base origin/main`）。按意见修完就结束，**不再**用上一轮的 head 作 `--base` 去审修复提交。
- 审阅意见只是参考，最终以核实结果为准。
- 结果按「阻塞 / 建议」分级，每条带文件和行号。

### 2. 逐条核实

DeepSeek 的意见不能照单全收，每一条都要对照代码确认：

- **属实**：修掉，推到 PR 分支。一个问题一个提交，提交说明里注明来自 DeepSeek 审阅。修复不再送审。
- **不成立**：在 PR 上回复，说明理由（引用代码、文档或运行结果）。

### 3. 本地跑完 CI 的全部步骤

GitHub Actions 暂停使用（`ci.yml` 只保留手动触发），验证一律在本地按 `.github/workflows/ci.yml` 的步骤跑：

- **什么时候跑**：这一轮审阅意见全部修完之后，在最终的 head 上跑**一次**完整 CI。不要每修一处就跑一次。之后如果又推了代码改动，再跑一次。
- **只改文档的 PR 不跑**：`git diff --name-only origin/main...HEAD` 列出的每个文件都在 `docs/` 下（`docs/api/` 除外，契约文件要跑后端检查）或以 `.md` 结尾时，不跑后端、前端、行情工具、Agent 四套检查，在 PR 评论里注明「只改文档，未跑 CI」。列表里有任何别的文件（包括 `.github/`、配置文件）就要跑。

```bash
# 本机 PostgreSQL 16：账号 kurumi/kurumi（CREATEDB），库 kurumi、kurumi_test。已经建过的话会报 already exists，可以忽略
sudo -u postgres psql -c "CREATE ROLE kurumi LOGIN PASSWORD 'kurumi' CREATEDB"
sudo -u postgres createdb -O kurumi kurumi
sudo -u postgres createdb -O kurumi kurumi_test
```

```bash
# 后端
TEST_DB_URL=jdbc:postgresql://localhost:5432/kurumi_test ./mvnw clean verify
```

```bash
# 前端
cd frontend
npm ci --registry=https://registry.npmjs.org/ --replace-registry-host=always
npm run build-only
npm run check-baseline
```

```bash
# Agent 评测框架
cd agent
export EVAL_DB_URL=postgresql://kurumi:kurumi@localhost:5432/postgres
uv run ruff check .
uv run python -m evals check --db
uv run pytest
```

```bash
# 行情工具（转换脚本，只用标准库，Python 3.10+）
python3 -m unittest discover -s tools/marketdata -v
```

```bash
# 股票搜索词生成脚本（需要 pypinyin）
uv run --with pypinyin==0.55.0 python3 -m unittest discover -s db -v
```

```bash
# 接口契约兼容性：和 origin/main 上的 docs/api/*.yaml 对比，破坏性变更要在 docs/api/breaking-changes-ack.yaml 里确认（需要 PyYAML 6.0.3）
git fetch origin main
uv run --with pyyaml==6.0.3 python3 -m unittest discover -s scripts -v
uv run --with pyyaml==6.0.3 python3 scripts/check_api_compat.py --base-ref origin/main
```

```bash
# Agent 端到端冒烟评测：真实调用模型（OpenCode Go 为主、DeepSeek 兜底，冒烟一次约 30 轮对话），需要后端的 jar
./mvnw -B -DskipTests package
cd agent
EVAL_DB_URL=postgresql://kurumi:kurumi@localhost:5432/postgres evals/e2e.sh --smoke --out <结果文件>
```

```bash
# Agent 长程门禁（含运行中重启）：约 1 分钟、约 ¥0.1，前提同冒烟。触发条件见下方列表
# 固定用 development：smoke 配置关闭了任务接口
cd agent
EVAL_DB_URL=postgresql://kurumi:kurumi@localhost:5432/postgres AGENT_RELEASE_PROFILE=development \
  evals/e2e.sh --suite longrun --require-suite longrun --timeout-s 600 --out <结果文件>
```

- 长程门禁只在 diff 碰到这些路径时跑：`agent/app/` 下的 `tasks.py`、`task_api.py`、`task_grants.py`、`runner.py`、`checkpointing.py`、`journal*.py`、`quota.py`、`budget.py`、`admission.py`、`sse.py`、`graph/`，以及 `agent/evals/`、`agent/db/runtime/`。
- 长程门禁的通过条件和排障见 [development.md](docs/development.md#长程-e2e-门禁含运行中重启)。不花钱的 `fault-restart-001` 已在 `uv run pytest` 里，没改上面这些部分的 PR 不用跑长程门禁。

- 改了接口要重新生成契约，见 [development.md](docs/development.md#接口文档)。
- Maven Central 返回 429 时，等一会儿再重试，不要换镜像源。

### 4. 在 PR 上发一条评论

写清楚：

- DeepSeek 审阅出了哪些问题，每条是否属实、怎么处理的（修复的提交 / 不修的理由）；
- 本地验证结果：每一步的命令和结果（测试个数、基线数字）；

评论末尾加上代理自己的署名。

### 5. 合并

下面几条**同时满足**才能合并，合并方式用 merge commit：

- 本地验证全部通过；
- 没有还没处理的阻塞问题；
- 没有冲突；
- PR 的 head 就是验证过的那个提交（合并时带上 expected head SHA）。

### 必须停下来问人的情况

遇到下面任何一种情况，都不要合并，先问维护者：

- DeepSeek 提出了安全问题。即使核实后认为不成立，也要先问。
- 修改超出这个 PR 的范围：改接口契约（`docs/api/` 下的文件）、改表结构、大的重构。
- PR 在处理过程中已经被合并或关闭。后续修改要从最新的 `main` 新开分支和 PR，不要往已合并的分支上推。
