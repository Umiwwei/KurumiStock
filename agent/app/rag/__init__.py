"""RAG（P2）：向量库迁移入口、向量编码与帮助文档入库。

建表 SQL 在 agent/db/rag/，由 `python -m app.rag.migrate` 显式应用；
服务启动时不会自动迁移、也不会自动编码（docs/agent/p2-rag-plan.md D3）。

- migrate.py：应用 rag schema 迁移（幂等）；
- encoder.py：EmbeddingEncoder 协议 + CPU 上的 sentence-transformers 编码器（显式 float32，ADR 0015）；
- ingest.py：切块 → 编码 → 幂等 upsert 进 rag.chunk 的 CLI（`python -m app.rag.ingest`）。

入库与检索都只在显式 CLI / 请求路径里加载模型，不在服务启动流程里加载。
"""
