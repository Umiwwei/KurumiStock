#!/bin/sh
# 首次初始化数据库卷时由 postgres 镜像执行（/docker-entrypoint-initdb.d，已有数据卷时不会再跑）。
# 账号划分（ADR 0016）：
#   postgres   超级用户：只给初始化、rag 迁移（建 vector 扩展）与授权用，运行时的服务都不用它
#   kurumi     业务库属主（非超级用户）：后端运行 + Flyway 迁移 biz schema、写 RSS 源
#   kurumi_rag rag 运行账号：只有 rag.chunk 的增删改查（授权在 rag 迁移之后由 rag-grants 做），没有业务表权限
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_pw="$APP_DB_PASSWORD" -v rag_pw="$RAG_DB_PASSWORD" <<'SQL'
CREATE ROLE kurumi LOGIN PASSWORD :'app_pw';
ALTER DATABASE kurumi OWNER TO kurumi;
CREATE ROLE kurumi_rag LOGIN PASSWORD :'rag_pw';
GRANT CONNECT ON DATABASE kurumi TO kurumi_rag;
SQL
