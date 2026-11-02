-- 新闻发布时间（P2 上线收口）：rag.chunk 加可空的 published_at（只增不改，帮助文档行保持 null）。
-- 由 `python -m app.rag.migrate` 应用（rag.schema_migration 记录版本，重复执行跳过），不进 Flyway 主链。
-- 用途：服务检索时按「最近 N 天」过滤新闻（RAG_NEWS_MAX_AGE_DAYS），news_ingest --prune-older-than-days 清理过期新闻。
-- 已入库的新闻在本迁移后 published_at 为 null：重跑一次 news_ingest 即可回填。
alter table rag.chunk add column if not exists published_at timestamptz;

-- 过期清理按 source 前缀 + 发布时间删除；只给有发布时间的行建索引（帮助文档行都是 null）
create index if not exists chunk_published_at_idx on rag.chunk (published_at) where published_at is not null;
