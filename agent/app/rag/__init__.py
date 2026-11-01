"""RAG（P2）：向量库迁移入口。

建表 SQL 在 agent/db/rag/，由 `python -m app.rag.migrate` 显式应用；
服务启动时不会自动迁移、也不会自动编码（docs/agent/p2-rag-plan.md D3）。
入库（T3）与检索（T4）后续加在这个包里。
"""
