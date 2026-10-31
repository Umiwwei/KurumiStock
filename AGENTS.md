# AI 代理工作约定

所有在这个仓库里写代码、开 PR、审阅 PR 的 AI 代理（Claude Code、Codex 等）都按这一页做。
分支、提交、PR 描述的通用规范见 [CONTRIBUTING.md](CONTRIBUTING.md)，环境与命令见 [docs/development.md](docs/development.md)，这里只写代理额外要遵守的流程。

## PR 流程

自己开的 PR，以及被要求审阅的 PR，都要走完下面的步骤才能合并。Claude Code 里可以用 `/review-pr <PR 编号>` 一次跑完。

### 1. DeepSeek 审阅

```bash
python3 scripts/deepseek_review.py --base origin/main --head <PR 分支> --description <PR 描述文件> --output <结果文件>
```

- 模型固定用 `deepseek-flash`（脚本里写死了），不要换。
- Key 在环境变量 `DEEPSEEK_API_KEY` 里，不要打印，也不要写进文件或日志。
- PR 描述文件里放 PR 的标题和正文，从 GitHub 上取。这个文件和结果文件都放在仓库外面（比如临时目录），不要提交。
- 审阅意见只是参考，最终以核实结果为准。
- 结果按「阻塞 / 建议」分级，每条带文件和行号。

### 2. 逐条核实

DeepSeek 的意见不能照单全收，每一条都要对照代码确认：

- **属实**：修掉，推到 PR 分支。一个问题一个提交，提交说明里注明来自 DeepSeek 审阅。修复也要审：用原来的 head 作为 `--base` 再跑一次脚本。
- **不成立**：在 PR 上回复，说明理由（引用代码、文档或运行结果）。

### 3. 本地跑完 CI 的全部步骤

GitHub Actions 分不到 runner 时，CI 不会跑，必须在本地把 `.github/workflows/ci.yml` 的每一步跑一遍：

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

- 验证要在 PR 的最新提交上跑；推了新的修复，就要重跑。
- 改了接口要重新生成契约，见 [development.md](docs/development.md#接口文档)。
- Maven Central 返回 429 时，等一会儿再重试，不要换镜像源。

### 4. 在 PR 上发一条评论

写清楚：

- DeepSeek 审阅出了哪些问题，每条是否属实、怎么处理的（修复的提交 / 不修的理由）；
- 本地验证结果：每一步的命令和结果（测试个数、基线数字）；
- CI 的状态：没有跑的话要说明原因。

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
