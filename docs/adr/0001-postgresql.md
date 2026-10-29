# 0001. 数据库统一到 PostgreSQL

- 状态：已接受
- 日期：2026-10-27

## 背景

原系统用 MySQL，但原数据库已经丢失，只能根据代码反推重建，所以迁移几乎没有成本。Agent 还需要向量检索（RAG）、会话状态持久化（LangGraph checkpointer）和审计日志。如果业务库和这些能力用不同的存储，就要多维护一两套服务。

## 决策

业务数据、Agent 状态和向量都放在同一个 PostgreSQL 16 实例里，按 schema 区分：业务表在 `biz`。表结构由 Flyway 管理。向量检索默认用 pgvector；P2 的检索评测不达标时再引入 Elasticsearch。

## 考虑过的其他方案

- 继续用 MySQL，向量另外接 Elasticsearch 或 Milvus：要多运维一套服务，LangGraph 官方持久化也不支持 MySQL。
- 业务和向量分开两个 PostgreSQL 实例：现阶段数据量不需要拆分。

## 后果

- 注解 SQL 里的 MySQL 方言已经全部改写（`LIMIT`、`CONCAT`、日期函数、布尔值等），由 Mapper 集成测试覆盖。
- JDBC 连接需要 `stringtype=unspecified`，以兼容旧代码里用字符串传参的写法。
- 本地开发和 CI 都依赖 PostgreSQL：本地用 Docker，CI 用 Testcontainers。
