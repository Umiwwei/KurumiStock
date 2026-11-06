---
name: review-pr
description: 按 AGENTS.md 的 PR 流程处理一个 PR：用 deepseek-flash 审阅一轮、逐条核实并修复或回复、修完后本地跑一次完整 CI（只改文档的 PR 不跑）、在 PR 上评论，满足条件时用 merge commit 合并。用法：/review-pr <PR 编号>
---

# 处理 PR $ARGUMENTS

规则以 [AGENTS.md](../../../AGENTS.md) 的「PR 流程」为准；这里是执行顺序和容易漏掉的细节。没有给 PR 编号时，处理当前分支对应的 PR。

1. **确认 PR 状态。** 从 GitHub 取 PR 的状态、head 分支、head SHA、标题和描述。
   - 已经合并或关闭：停下来，告诉用户，不要继续往这个分支上推。
   - 记下 head SHA，后面的验证和合并都针对这个提交。
2. **切到 PR 分支。** `git fetch origin <head 分支> main && git switch -C <head 分支> origin/<head 分支>`，确认 `git rev-parse HEAD` 等于第 1 步记下的 head SHA。
3. **DeepSeek 审阅。**
   - 把标题和描述写进草稿目录（scratchpad，没有的话用 `mktemp`）里的一个文件，不要放进仓库。然后运行：
     `python3 scripts/deepseek_review.py --base origin/main --head HEAD --description <文件> --output <结果文件>`
   - 这一步要几分钟，放到后台跑，同时可以开始第 5 步的准备。
   - 不要打印 `OPENCODE_API_KEY`、`DEEPSEEK_API_KEY`。
4. **逐条核实。** 对照代码判断每条意见是否属实。
   - 属实：修复，补测试，按 CONTRIBUTING 的规范提交，推到 PR 分支。head SHA 会变，记下新的。
   - 只审这一轮：修复提交不再送 DeepSeek 审。
   - 不成立：记下理由，第 6 步写进评论。
   - 任何一条是安全问题，或者修复要改接口契约、表结构、做大的重构：可以先在分支上准备好，但**不要合并**，最后问用户。
5. **本地验证。** 第 4 步的修复全部推完后，在最终的 head 上按 AGENTS.md 第 3 步跑一次后端、前端、行情工具、Agent 四部分。什么时候跑、哪些 PR 属于「只改文档」可以不跑、再推提交后要不要重跑，都以 AGENTS.md 第 3 步为准，这里不重复。
   - GitHub Actions 暂停使用，不看它的结果。
   - 先确认本机 PostgreSQL 在运行，容器重启后要重新启动：`pg_ctlcluster 16 main start`。
   - 后端和前端可以并行跑。
   - 失败了先找原因，修复后重跑。不要跳过、禁用或删掉测试。
6. **在 PR 上评论。** 一条评论写全：
   - 每条意见的结论和处理方式，不成立的写明理由；
   - 每一步验证的命令和结果（只改文档的 PR 写「未跑 CI」）。
7. **合并或停下。**
   - 同时满足这几条就用 merge commit 合并：本地验证全部通过、没有还没处理的阻塞问题、PR 的 mergeable 状态没有冲突。合并时带上 expected head SHA。
   - 否则停下来，告诉用户还差什么、需要用户决定什么。
