#!/usr/bin/env bash
# 本地压测：起独立的 PostgreSQL、Java、假模型和 Agent，跑 k6，核对账目，结束后全部关掉并删除数据。
#
# 用法（在仓库根目录）：
#   load/run.sh                       # Java + Agent 基线，各 5 分钟
#   load/run.sh backend               # 只压 Java
#   RATE=100 DURATION=10m load/run.sh backend
#
# 可调：RATE（Java 每秒请求数，默认 20）、AGENT_RATE（Agent 每秒轮数，默认 2）、DURATION（默认 5m）、
#       USERS（账号数，默认 100）、HOLDINGS（每账号初始持仓种类数，默认 8）、JVM_HEAP（默认 1g）。
# 结果在 load/results/<时间>/。任一步不达标时退出码非 0，但会跑完并保留结果。
set -uo pipefail
cd "$(dirname "$0")/.."

MODE=${1:-all}
case "$MODE" in all|backend|agent) ;; *) echo "用法：load/run.sh [all|backend|agent]" >&2; exit 2 ;; esac
WORKLOAD=${WORKLOAD:-mixed}
case "$WORKLOAD" in mixed|assets) ;; *) echo "WORKLOAD 只能是 mixed 或 assets" >&2; exit 2 ;; esac
[ "$MODE:$WORKLOAD" != agent:assets ] || { echo "assets 场景必须运行后端负载" >&2; exit 2; }

RATE=${RATE:-20}
AGENT_RATE=${AGENT_RATE:-2}
DURATION=${DURATION:-5m}
USERS=${USERS:-100}
HOLDINGS=${HOLDINGS:-8}
WARMUP_REQUESTS=${WARMUP_REQUESTS:-0}
JVM_HEAP=${JVM_HEAP:-1g}
export LOAD_DB_PORT=${LOAD_DB_PORT:-15440}
JAVA_PORT=${JAVA_PORT:-18180}
JAVA_MGMT_PORT=${JAVA_MGMT_PORT:-18181}
AGENT_PORT=${AGENT_PORT:-18100}
MOCK_PORT=${MOCK_PORT:-18999}
# 演示账号的密码（docs/development.md），seed.sql 让压测账号沿用它
LOAD_PASSWORD=demo123

for tool in k6 docker uv python3 curl; do
  command -v "$tool" >/dev/null || { echo "缺少 $tool" >&2; exit 2; }
done

for value in "$RATE" "$AGENT_RATE" "$USERS"; do
  [[ "$value" =~ ^[1-9][0-9]*$ ]] || { echo "RATE、AGENT_RATE、USERS 必须是正整数" >&2; exit 2; }
done
[[ "$HOLDINGS" =~ ^(0|[1-9][0-9]*)$ ]] || { echo "HOLDINGS 必须是非负整数" >&2; exit 2; }
[[ "$WARMUP_REQUESTS" =~ ^(0|[1-9][0-9]*)$ ]] || { echo "WARMUP_REQUESTS 必须是非负整数" >&2; exit 2; }
[ "$WARMUP_REQUESTS" = 0 ] || [ "$WORKLOAD" = assets ] || { echo "预热只用于 assets 场景" >&2; exit 2; }
# 在创建任何服务前检查端口，避免把旧进程的就绪响应当成这次服务启动成功。
ports=("$LOAD_DB_PORT" "$JAVA_PORT" "$JAVA_MGMT_PORT")
[ "$MODE" = backend ] || ports+=("$AGENT_PORT" "$MOCK_PORT")
python3 - "${ports[@]}" <<'PY' || exit 2
import socket
import sys
ports = [int(value) for value in sys.argv[1:]]
if len(ports) != len(set(ports)):
    raise SystemExit("各服务必须使用不同的端口")
for port in ports:
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            raise SystemExit(f"端口 {port} 不可用，请选择其他端口") from None
PY

OUT="load/results/$(date +%Y%m%d-%H%M%S)-$$"
mkdir -p "$OUT"
OUT_ABS="$PWD/$OUT"
COMPOSE=(docker compose -p "kurumi-load-$$" -f load/docker-compose.yml)
psql_load() { "${COMPOSE[@]}" exec -T postgres psql -U kurumi -d kurumi -v ON_ERROR_STOP=1 "$@"; }

pids=()
cleanup() {
  for p in "${pids[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null; done
  for p in "${pids[@]:-}"; do [ -n "$p" ] && wait "$p" 2>/dev/null; done
  "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1
  echo "环境已清理。结果在 $OUT"
}
trap cleanup EXIT

wait_for() {  # wait_for <名称> <URL> <PID>
  for _ in $(seq 1 120); do
    kill -0 "$3" 2>/dev/null || { echo "$1 已退出，日志在 $OUT" >&2; exit 1; }
    [ "$(curl --max-time 2 -s -o /dev/null -w '%{http_code}' "$2")" = 200 ] && return 0
    sleep 1
  done
  echo "$1 没有在 120 秒内就绪，日志在 $OUT" >&2
  exit 1
}

echo "== 启动 PostgreSQL（端口 ${LOAD_DB_PORT}）"
"${COMPOSE[@]}" up -d --wait postgres || exit 1
PG_CONTAINER=$("${COMPOSE[@]}" ps -q postgres)

if [ -z "${LOAD_JAR:-}" ] && [ "${SKIP_BUILD:-}" != 1 ]; then
  echo "== 打包后端"
  ./mvnw -B -q -DskipTests package \
    -Djooq.codegen.url="jdbc:postgresql://localhost:$LOAD_DB_PORT/kurumi" >"$OUT/build.log" 2>&1 \
    || { echo "打包失败，见 $OUT/build.log" >&2; exit 1; }
fi
RUNTIME_COMMIT=$(git rev-parse HEAD)
if [ -n "${LOAD_JAR:-}" ]; then
  JAR=$LOAD_JAR
  [ -f "$JAR" ] || { echo "LOAD_JAR 不是现有文件" >&2; exit 1; }
  [ -n "${APP_REVISION:-}" ] || { echo "外部 jar 必须通过 APP_REVISION 注明来源提交" >&2; exit 1; }
  RUNTIME_COMMIT=$(git rev-parse --verify "${APP_REVISION}^{commit}") || exit 1
else
  jars=()
  for candidate in target/*.jar; do
    [ -f "$candidate" ] || continue
    [[ "$candidate" = *-plain.jar ]] || jars+=("$candidate")
  done
  [ "${#jars[@]}" = 1 ] || {
    echo "期望唯一的可执行 jar，实际找到 ${#jars[@]} 个；请先 clean package 清理旧产物" >&2
    exit 1
  }
  JAR=${jars[0]}
fi

# 只在这次运行里有效的随机密钥
JWT_SECRET=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
AGENT_SERVICE_TOKEN=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
export JWT_SECRET AGENT_SERVICE_TOKEN

echo "== 启动 Java（端口 ${JAVA_PORT}，堆 ${JVM_HEAP}）"
# dev profile 才有演示数据和行情。RSS 抓取推迟一天，压测期间不请求外部网站；挂单撮合照常运行
SPRING_PROFILES_ACTIVE=dev SERVER_PORT=$JAVA_PORT MANAGEMENT_SERVER_PORT=$JAVA_MGMT_PORT \
DB_URL="jdbc:postgresql://localhost:$LOAD_DB_PORT/kurumi?currentSchema=biz&stringtype=unspecified" \
DB_USERNAME=kurumi DB_PASSWORD=kurumi APP_RSS_FETCH_INITIAL_DELAY_MS=86400000 \
SCHEDULING_ENABLED=true AGENT_WRITES_ENABLED=false APP_MARKETDATA_REPLAY_ENABLED=false TZ=Asia/Shanghai \
  java "-Xms$JVM_HEAP" "-Xmx$JVM_HEAP" -jar "$JAR" >"$OUT/java.log" 2>&1 &
JAVA_PID=$!
pids+=("$JAVA_PID")
wait_for "Java" "http://127.0.0.1:$JAVA_MGMT_PORT/actuator/health/readiness" "$JAVA_PID"

psql_load -q -v users="$USERS" -v holdings="$HOLDINGS" -f - <load/seed.sql >/dev/null \
  || { echo "写入压测账号或初始持仓失败" >&2; exit 1; }
SYMBOLS=$(psql_load -Atc "select string_agg(symbol, ',') from (select symbol from biz.latest_quote order by symbol limit 20) s")
[ -n "$SYMBOLS" ] || { echo "latest_quote 是空的，下单和行情都测不了" >&2; exit 1; }
EXPECTED_POSITION_VALUE=$(psql_load -Atc "select min(position_value) from load_test.expected_assets
    having count(*) > 0 and count(distinct position_value) = 1") || exit 1
[ -n "$EXPECTED_POSITION_VALUE" ] || { echo "当前资产 fixture 的预期市值必须一致" >&2; exit 1; }
EXPECTED_CASH=$(psql_load -Atc "select min(cash) from load_test.expected_assets
    having count(*) > 0 and count(distinct cash) = 1") || exit 1
[ -n "$EXPECTED_CASH" ] || { echo "当前资产 fixture 的初始现金必须一致" >&2; exit 1; }
psql_load -At -F $'\t' -c "select 'accounts', count(*) from load_test.initial_assets
    union all select 'initial_positions', count(*) from load_test.initial_positions
    union all select 'quotes', count(*) from biz.latest_quote
    union all select 'minute_bars', count(*) from biz.market_bar_1m
    union all select 'pending_orders', count(*) from biz.pending_orders" >"$OUT/dataset.tsv" || exit 1

capture_sql() {
  psql_load -c "select calls, round(total_exec_time::numeric, 1) as total_ms,
                       round(mean_exec_time::numeric, 2) as mean_ms,
                       round(max_exec_time::numeric, 1) as max_ms, rows, shared_blks_hit, shared_blks_read,
                       left(regexp_replace(query, '\s+', ' ', 'g'), 160) as query
                from public.pg_stat_statements order by total_exec_time desc limit 15" >"$1"
}

AGENT_PID=
MOCK_PID=
if [ "$MODE" != backend ]; then
  echo "== 启动假模型（端口 ${MOCK_PORT}）和 Agent（端口 ${AGENT_PORT}）"
  (cd agent && uv sync --locked --quiet) || exit 1
  agent/.venv/bin/python load/mock_llm.py --port "$MOCK_PORT" >"$OUT/mock.log" 2>&1 &
  MOCK_PID=$!
  pids+=("$MOCK_PID")
  # 只有 DeepSeek 一个供应商，地址指向假模型：确保不会调用真实服务。配额和预算放开，否则很快只剩 429/503
  (cd agent && exec env -u OPENCODE_API_KEY -u OTEL_EXPORTER_OTLP_ENDPOINT -u LANGFUSE_PUBLIC_KEY -u LANGFUSE_SECRET_KEY \
    DEEPSEEK_API_KEY=mock-key MODEL_BASE_URL="http://127.0.0.1:$MOCK_PORT" MODEL_NAME=mock \
    KURUMI_API_URL="http://127.0.0.1:$JAVA_PORT" \
    RAG_ENABLED=false MEMORY_ENABLED=false AGENT_WRITE_TOOLS_ENABLED=false AGENT_TASKS_ENABLED=false LOG_LEVEL=WARNING \
    AGENT_STATE_DIR="$OUT_ABS/agent-state" AGENT_REQUESTS_PER_MINUTE=100000 AGENT_MONTHLY_BUDGET_CNY=100000000 \
    AGENT_DAILY_TOKENS_USER=100000000000 AGENT_DAILY_TOKENS_ADMIN=100000000000 \
    .venv/bin/uvicorn --factory app.main:create_app --host 127.0.0.1 --port "$AGENT_PORT") >"$OUT/agent.log" 2>&1 &
  AGENT_PID=$!
  pids+=("$AGENT_PID")
  wait_for "Agent" "http://127.0.0.1:$AGENT_PORT/healthz" "$AGENT_PID"
fi

# 每 5 秒记一次资源占用；CPU 是单核百分比，RSS 单位 KB
sample_resources() {
  echo "time,java_cpu,java_rss_kb,agent_cpu,agent_rss_kb,postgres_cpu,postgres_mem"
  while :; do
    java_stat=$(ps -o %cpu=,rss= -p "$JAVA_PID" | awk '{print $1","$2}')
    agent_stat=,
    [ -n "$AGENT_PID" ] && agent_stat=$(ps -o %cpu=,rss= -p "$AGENT_PID" | awk '{print $1","$2}')
    pg_stat=$(docker stats --no-stream --format '{{.CPUPerc}},{{.MemUsage}}' "$PG_CONTAINER" | tr -d '%')
    echo "$(date +%H:%M:%S),$java_stat,$agent_stat,$pg_stat"
    sleep 5
  done
}
sample_resources >"$OUT/resources.csv" 2>/dev/null &
pids+=("$!")

status=0
export MODE RATE AGENT_RATE DURATION USERS HOLDINGS JVM_HEAP WORKLOAD EXPECTED_POSITION_VALUE EXPECTED_CASH
export WARMUP_REQUESTS RUNTIME_COMMIT
python3 - "$OUT" "$JAR" <<'PY' || exit 1
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import platform
import subprocess
import sys

def output(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT).strip()

root = Path(sys.argv[1])
files = sorted(path for path in Path('load').iterdir() if path.is_file())
digest = hashlib.sha256()
for path in files:
    digest.update(str(path).encode() + b'\0' + path.read_bytes() + b'\0')
manifest = {key.lower(): os.environ[key] for key in
            ('MODE', 'RATE', 'AGENT_RATE', 'DURATION', 'USERS', 'HOLDINGS', 'WORKLOAD', 'WARMUP_REQUESTS')}
manifest.update(heap=os.environ['JVM_HEAP'], commit=output('git', 'rev-parse', 'HEAD'),
                runtime_commit=os.environ['RUNTIME_COMMIT'],
                source_sha256=digest.hexdigest(), jar_sha256=hashlib.sha256(Path(sys.argv[2]).read_bytes()).hexdigest(),
                dirty=bool(output('git', 'status', '--porcelain')), platform=platform.platform(),
                cpus=os.cpu_count(), docker=output('docker', 'info', '--format', '{{.NCPU}} cpus {{.MemTotal}} bytes'),
                k6=output('k6', 'version'), java=output('java', '-version').splitlines()[0],
                python=platform.python_version(), started_at=datetime.now(timezone.utc).isoformat(),
                expected_assets={'cash': os.environ['EXPECTED_CASH'], 'position_value': os.environ['EXPECTED_POSITION_VALUE']},
                mock={key: os.environ.get(key) or default for key, default in
                      (('MOCK_FIRST_CHUNK_MS', '300'), ('MOCK_CHUNK_MS', '20'), ('MOCK_CHUNKS', '30'))},
                build='external' if os.environ.get('LOAD_JAR') else
                      ('reused' if os.environ.get('SKIP_BUILD') == '1' else 'fresh'))
(root / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
PY
{
  echo "mode=$MODE rate=$RATE agent_rate=$AGENT_RATE duration=$DURATION users=$USERS heap=$JVM_HEAP"
  echo "commit=$(git rev-parse --short HEAD) dirty=$(git status --porcelain | wc -l | tr -d ' ')"
  echo "host=$(sysctl -n hw.ncpu 2>/dev/null || nproc) cpus; docker=$(docker info --format '{{.NCPU}} cpus {{.MemTotal}} bytes')"
} >"$OUT/meta.txt"

export BASE_URL="http://127.0.0.1:$JAVA_PORT" AGENT_URL="http://127.0.0.1:$AGENT_PORT" \
       SYMBOLS USERS DURATION LOAD_PASSWORD

if [ "$MODE" != agent ]; then
  psql_load -q -c "select public.pg_stat_statements_reset()" >/dev/null || exit 1
  echo "== k6：Java，$RATE 请求/秒，$DURATION"
  RATE=$RATE k6 run --quiet --summary-export "$OUT/backend-summary.json" load/backend.js 2>&1 | tee "$OUT/backend.txt"
  code=${PIPESTATUS[0]}
  echo "$code" >"$OUT/backend.exit"
  [ "$code" = 0 ] || status=1
  capture_sql "$OUT/backend-sql.txt" || status=1
fi

if [ "$MODE" != backend ]; then
  psql_load -q -c "select public.pg_stat_statements_reset()" >/dev/null || exit 1
  echo "== k6：Agent，$AGENT_RATE 轮/秒，$DURATION"
  RATE=$AGENT_RATE k6 run --quiet --summary-export "$OUT/agent-summary.json" load/agent.js 2>&1 | tee "$OUT/agent.txt"
  code=${PIPESTATUS[0]}
  echo "$code" >"$OUT/agent.exit"
  [ "$code" = 0 ] || status=1
  capture_sql "$OUT/agent-sql.txt" || status=1
fi

echo "== 核对账目"
psql_load -q -At -F $'\t' -f - <load/check_ledger.sql >"$OUT/ledger.tsv" || status=1
cat "$OUT/ledger.tsv"
python3 load/report.py "$OUT" || status=1

# 后端错误、Agent 错误的条数，方便一眼看有没有异常
{
  echo "java_errors=$(grep -c ' ERROR ' "$OUT/java.log")"
  [ -f "$OUT/agent.log" ] && echo "agent_errors=$(grep -cE 'ERROR|Traceback' "$OUT/agent.log")"
} >>"$OUT/meta.txt"

exit "$status"
