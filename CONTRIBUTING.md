# 贡献指南

## 分支

- `main` 是唯一的长期分支，必须始终能构建、能通过本地检查（见下方「本地检查」）。不要直接往 `main` 推送。
- 从最新的 `main` 拉一个分支开发，命名为 `feature/xxx`、`fix/xxx`、`docs/xxx`，完成后发 PR 合回 `main`。
- 早期的 `develop`、`feature-*` 等分支已经打成 `archive/*` 标签后删除，需要时用 `git checkout archive/<名称>` 查看。

## 提交

- 提交说明用中文，第一行一句话说清改了什么（不超过 50 字左右），需要时空一行再写原因和细节。
- 一个提交只做一件事；格式调整和逻辑改动分开提交。
- 不要提交密钥、`.env`、构建产物（`target/`、`frontend/dist/`、`node_modules/`）。

## Pull Request

合并前需要满足：

- [ ] 本地检查通过：后端 `./mvnw verify`、前端构建与质量基线、Agent 评测框架（GitHub Actions 暂停使用；只改文档的 PR 不用跑）
- [ ] 改了接口：重新生成 `docs/api/` 下的契约（`OPENAPI_UPDATE=1 ./mvnw verify -Dit.test=OpenApiSpecIT`）
- [ ] 新增接口：按 [接口设计规范](docs/api-style.md) 设计，先提交契约再写实现（[ADR 0028](docs/adr/0028-api-first-conventions.md) 被接受后生效，此前作参考）
- [ ] 新增或修改了接口：过一遍 [安全检查清单](docs/security.md#新增接口检查清单)，并在 `AccessControlIT` 里补用例
- [ ] 改了表结构：新增 Flyway 迁移，没有修改已合并的迁移（见 [database.md](docs/database.md#写迁移)）
- [ ] 改了 Mapper：有对应的集成测试
- [ ] 前端没有新增类型错误或 lint 错误；修掉了一些的话，同步调低 `frontend/quality-baseline.json`
- [ ] 做了影响面大的技术决策：在 `docs/adr/` 新增一篇 ADR
- [ ] 相关文档已同步更新

PR 描述写清楚：改了什么、为什么改、怎么验证的、有没有不兼容的变更。

## 本地检查

```bash
./mvnw verify                                  # 后端
cd frontend && npm run build-only && npm run check-baseline
cd agent && uv run ruff check . && uv run python -m evals check && uv run pytest
python3 -m unittest discover -s tools/marketdata  # 行情转换脚本
```

详细说明见 [docs/development.md](docs/development.md)。

AI 代理（Claude Code、Codex 等）另外按 [AGENTS.md](AGENTS.md) 的 PR 流程做：DeepSeek 审阅一轮、逐条核实、修完后本地跑一次 CI、评论后再合并。

## 常用 git 操作

```bash
git switch main && git pull                    # 更新 main
git switch -c feature/xxx                      # 新建分支
git add -p && git commit                       # 分块确认后提交
git fetch origin && git merge origin/main      # 把 main 的新改动合进来，解决冲突
git push -u origin feature/xxx                 # 推送，然后在 GitHub 上发 PR
```

已经推送到远端的提交不要 rebase 或强制推送，用 merge 同步 `main`。
