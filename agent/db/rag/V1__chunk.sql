-- RAG 向量表（docs/agent/p2-rag-plan.md §4.1、D1/D3）。
-- 由 `python -m app.rag.migrate` 应用，不进 Flyway 主链（Java 不读向量表，避免 jOOQ 代码生成遇到 vector 类型）。
-- 迁移入口不记录版本，靠下面的 if not exists 保证重复执行结果相同（幂等）。
create extension if not exists vector;

create schema if not exists rag;

create table if not exists rag.chunk (
    id          text primary key,        -- "文件#节ID"，与 evals.retrieval.Chunk.id 一致
    source      text not null,           -- docs/help/xxx.md 或 news:<id>
    title       text not null,           -- "文件标题 > 节标题"
    body        text not null,           -- Chunk.context
    embedding   vector(1024) not null,   -- Qwen3-Embedding-0.6B，float32（ADR 0015 定 1024 维）
    updated_at  timestamptz not null default now()
);

-- 余弦相似度检索：HNSW + vector_cosine_ops（p2-rag-plan §4.2）
create index if not exists chunk_embedding_idx on rag.chunk using hnsw (embedding vector_cosine_ops);
