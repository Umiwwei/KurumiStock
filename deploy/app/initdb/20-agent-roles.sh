#!/bin/sh
# 新卷自动执行；已有卷升级时显式重跑此脚本，账号与 schema 创建幂等。
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v runtime_pw="$AGENT_DB_PASSWORD" -v migration_pw="$AGENT_MIGRATION_DB_PASSWORD" \
  -v audit_pw="${AGENT_AUDIT_DB_PASSWORD:-}" <<'SQL'
SELECT format('CREATE ROLE kurumi_agent LOGIN PASSWORD %L', :'runtime_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='kurumi_agent') \gexec
SELECT format('CREATE ROLE kurumi_agent_migrator LOGIN PASSWORD %L', :'migration_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='kurumi_agent_migrator') \gexec
SELECT 'CREATE ROLE kurumi_agent_audit NOLOGIN'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='kurumi_agent_audit') \gexec
SELECT format('ALTER ROLE kurumi_agent_audit LOGIN PASSWORD %L', :'audit_pw')
WHERE :'audit_pw' <> '' \gexec
SELECT 'ALTER ROLE kurumi_agent_audit NOLOGIN PASSWORD NULL'
WHERE :'audit_pw' = '' \gexec
GRANT CONNECT ON DATABASE kurumi TO kurumi_agent, kurumi_agent_migrator;
CREATE SCHEMA IF NOT EXISTS agent_runtime AUTHORIZATION kurumi_agent_migrator;
SQL
