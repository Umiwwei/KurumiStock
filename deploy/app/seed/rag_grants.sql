-- rag 迁移之后给运行账号 kurumi_rag 授权（ADR 0016：rag schema 的 USAGE + rag.chunk 的 SELECT/INSERT/UPDATE/DELETE，
-- 不给 schema 级 CREATE，也不给业务 schema 任何权限）。幂等：重复 GRANT 没有副作用，每次升级 rag-init 后都会再跑一遍。
GRANT USAGE ON SCHEMA rag TO kurumi_rag;
GRANT SELECT, INSERT, UPDATE, DELETE ON rag.chunk TO kurumi_rag;
