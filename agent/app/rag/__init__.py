"""RAG（P2）：向量库迁移入口、向量编码、帮助文档与新闻入库、检索。

建表 SQL 在 agent/db/rag/，由 `python -m app.rag.migrate` 显式应用；
服务启动时不会自动迁移、也不会自动编码（docs/agent/p2-rag-plan.md D3）。

- migrate.py：应用 rag schema 迁移（幂等）；
- encoder.py：EmbeddingEncoder 协议 + CPU 上的 sentence-transformers 编码器（显式 float32，ADR 0015）；
- ingest.py：切块 → 编码 → 幂等 upsert 进 rag.chunk 的 CLI（`python -m app.rag.ingest`）；
- search.py：检索（默认纯向量；`mode="hybrid"` 为 BM25 + 向量 RRF，`python -m app.rag.search --mode hybrid`）；
- bm25.py / hybrid.py：BM25 词法口径（与 evals/retrieval/compare.py 共用）与 RRF 融合的纯函数；
- news.py：新闻条目模型、块文本（标题 + 摘要、去 HTML）与 ``news:<id>`` 语料标记（T7）；
- news_ingest.py：新闻幂等入库 CLI（`python -m app.rag.news_ingest --fixture|--api`，T7）。

入库与检索都只在显式 CLI / 请求路径里加载模型，不在服务启动流程里加载。
"""
