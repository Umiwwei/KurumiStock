# P2 进度

- 当前阶段：**A 基础设施 + B 入库与检索 已完成并验收**；C 混合检索、D 引用、E 新闻、F MCP 未开始
- 最近更新：2026-11-01 20:10
- 本轮参数（占位符未填，取 runbook §2 默认值）：目标阶段 B（A+B，T1–T4）；并行度 2；预算 ¥10；时长 8 小时（自 2026-11-01 14:00 起）

## 已完成

| 任务 | PR | 验证过的 head SHA | 合并提交 | 验证数字 |
|---|---|---|---|
| T1 pgvector 基础设施 | #49 | 53b8001 | ad88600 | 镜像固定 `pgvector/pgvector:0.8.7-pg16`；容器实测 `create extension vector` 0.8.7（幂等）、`vector(1024)`+hnsw 可用；后端 `mvnw clean verify` 148 测试 0 失败；前端 build + baseline（135 类型 / 9 lint）；agent 376 passed + `evals check --db`；行情工具 18 tests；e2e 冒烟 12/12（3 条设计跳过）pass^k 100%、P95 3282 ms、费用 0.00 元 |
| T2 rag schema 与迁移入口 | #50 | 78a25c6 | 9c134b6 | 迁移幂等（第二次跳过、`rag.schema_migration` 1 行）；`rag.chunk vector(1024)` + hnsw 余弦索引；pgvector 依赖 + 可选 `rag` extra（默认不装）；20 条 RAG 测试；全量 pytest 395 passed；e2e 冒烟 12/12、P95 4470 ms、费用 0.00 元 |
| T3 入库作业 | #51 | 765ce74 | 58b3377 | 真实模型（Qwen3-Embedding-0.6B，显式 float32，CPU）：首次新增 75、重跑新增 0/更新 75、`--rebuild` 新增 75；库内 `count=75`、7 个 source、`vector_dims=1024`、L2 范数 1.0；全量 pytest 423 passed；e2e 冒烟 12/12、P95 4187 ms、费用 0.00 元 |
| T4 检索接口与指标口 | #52 | d78adb4 | 0691c1b | 真实索引 232 条标注集：**开发集 R@5 97.4% / MRR@10 0.913 / 拒答拦截 85.7%（12/14）**（D8 门禁 ≥96.0%/≥0.90/≥80% 全部通过）；留出集 R@5 98.8% / MRR 0.929（方向一致，拒答仅 3 条作参考）；标定阈值 `RAG_MIN_SCORE_HELP=0.535`；查询侧官方检索指令与 ADR 0015/`compare.py` 逐字节一致；全量 pytest 455 passed；查询 p50/p95 159.3/188.7 ms（低负载一轮） |

阶段 A/B 验收数字已写进 [p2-rag-plan.md](p2-rag-plan.md) §10 与 [design.md](design.md) 的 P2 行。

## 审阅与安全事项（AGENTS.md：每个 PR 只审一轮，修复不再送审）

| PR | DeepSeek 结论 | 安全类意见与维护者决定 | 处置 |
|---|---|---|---|
| #49 T1 | 阻塞 0 / 建议 6 | 镜像 tag 浮动（供应链）→ 维护者定：按建议固定版本 | 4 处固定 `0.8.7-pg16`；其余属实项修复、Testcontainers 项不成立（理由见 PR 评论） |
| #50 T2 | 阻塞 0 / 建议 10 | CLI `--db-url` 密码可能进 shell history/进程列表 → 维护者定：保留参数但明确标注仅本地调试 | 其余属实项修复（含迁移版本记录表、数字排序、异常处理等）；2 条不成立（pgvector 依赖提前加、uv.lock revision） |
| #51 T3 | 1 阻塞 / 建议 14 | 无安全标记 | 阻塞（`--rebuild`+`--source` 清表丢数据）已修；12 条属实项修复；2 条不修（私有 `_redact` 跨模块、CREATEDB skip 说明） |
| #52 T4 | 阻塞 0 / 建议 11 | search() 异常未脱敏（连接串可能进日志）→ 维护者定：按建议修复 SearchError 脱敏 | 1 条安全项修复；其余属实项修复；#9 私有导入不修（同 T3 处理） |

每次安全类意见都按停止条件先停下报告、由维护者拍板后才继续；没有跳过维护者自行放行的安全项。

## 环境与前置事实（本轮实测）

- 本机 5432 是 Homebrew PostgreSQL 17（无 pgvector，且沙箱不允许写系统目录），本地 RAG/评测库统一用
  docker `pgvector/pgvector:0.8.7-pg16` 起在 `127.0.0.1:5433`（容器 `p2-pgvector`，kurumi/kurumi）；CI 与
  `docker compose` 走 5432。
- 沙箱不允许写 `~/.m2`、`~/.npm`、`~/.cache/uv`：Maven 本地库 `/tmp/p2-m2`、npm 缓存 `/tmp/p2-npm-cache`、
  uv 缓存 `/tmp/p2-uv-cache`；agent 的 rag extra venv 复用 `/tmp/p2-rag-venv`
  （torch 2.15.0 / sentence-transformers 6.2.0 / transformers 5.22.1）。
- Qwen3-Embedding-0.6B 缓存在 `/tmp/p2-hf-cache/Qwen3-Embedding-0.6B`（真实模型验证用，不入库）。
- `sentence-transformers` 默认按模型 config 加载 bfloat16（CPU 上慢 3–4 倍），T3 encoder 已强制 float32 并断言。
- 已知环境 flake：`agent/tests/test_faults.py::test_live_agent_abort_interrupts_running_conversation`
  在高负载（load average 20+）下偶发失败，main 基线同样复现；负载回落后通过，CI 记录如实写明。
- 本轮所有写操作都在独立 worktree（/tmp/p2-t1…t4、/tmp/p2-docs）完成，主工作区只 fetch；合并均为带
  expected head 的 merge commit，无 force push、无历史改写。

## 阻塞 / 待维护者

- 无。观察项：PR #48（M3）、#45（历史待办）与本阶段无关，未动。
- 遗留（不阻塞 B 验收）：ADR 0016（rag schema 与 Agent 访问边界）待补（不晚于 T9）；新闻阈值仍是占位 0.0（T7 标定）；`rag/app/__init__.py` 的模块说明未列 `search.py`
  （后续 T5/T9 顺手补）；检索延迟本轮唯一一轮有效测量在低负载时（高负载下 p95 可到秒级，见 #52 评论），部署前需在目标机复测。

## 下一步

- C（T5 混合检索与重排）：同一标注集不劣于纯向量 1 个百分点、留出集方向一致、记录延迟。
- D（T6 引用）：`done.citations` + 前端来源卡片 + 一致性测试；E（T7 新闻）：Java 内部只读接口 + RSS 标题/摘要入库 + 新闻 qrels；F（T8 MCP 只读适配器）依赖 T5/T7。
- T9 P2 收尾：把 C–F 的验收数字补进本文件与 p2-rag-plan，更新 design.md 的 P2 状态。
