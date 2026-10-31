#!/usr/bin/env bash
# 对真实服务跑端到端评测：起 Java 后端（jar）和 Agent 服务，跑 python -m evals run，结束后关掉。本地和 CI 共用。
#
# 前提：
#   - 已经在仓库根目录 mvn package 出 target/*.jar（可以 -DskipTests）
#   - EVAL_DB_URL 指向一个有 CREATEDB 权限的 PostgreSQL 账号，例如 postgresql://kurumi:kurumi@localhost:5432/postgres
#   - DEEPSEEK_API_KEY 已设置（会真实调用模型、产生费用：冒烟用例约 30 轮对话）
#
# 用法（在 agent/ 下）：evals/e2e.sh --smoke --out report.json
# 任务模式（M2 任务接口）：EVAL_TASK_MODE=1 evals/e2e.sh --suite longrun --require-suite longrun --out report.json
#   - 给 Agent 进程加 AGENT_TASKS_ENABLED=true，--agent 换成 app.eval_adapter:create_tasks（走 /v1/tasks + 事件流）；
#   - 可选 EVAL_TASK_RECONNECT_AFTER=<N>：每个任务收到第 N 条带 id 的事件后主动断开，用 Last-Event-ID 重连一次；
#   - 不设 EVAL_TASK_MODE 时行为与原来完全一致（走 /v1/chat）。
# 参数原样传给 python -m evals run。
set -euo pipefail
cd "$(dirname "$0")/.."

: "${EVAL_DB_URL:?需要设置 EVAL_DB_URL}"
: "${DEEPSEEK_API_KEY:?需要设置 DEEPSEEK_API_KEY}"
JAR=$(ls ../target/*.jar 2>/dev/null | grep -v -- "-plain.jar" | head -1 || true)
[ -n "$JAR" ] || { echo "找不到 target/*.jar，先在仓库根目录运行 mvn -DskipTests package" >&2; exit 1; }

# 任务模式开关：默认关闭，走原来的 /v1/chat 适配器
# AGENT_TASKS_ENABLED 只加在 Agent 进程的环境里（不要 export 到整个脚本，避免评测进程也继承）
AGENT_FACTORY=app.eval_adapter:create
AGENT_TASKS_ENABLED_VALUE=false
if [ "${EVAL_TASK_MODE:-0}" = "1" ]; then
  AGENT_FACTORY=app.eval_adapter:create_tasks
  AGENT_TASKS_ENABLED_VALUE=true
  echo "任务模式：开（--agent ${AGENT_FACTORY}）"
fi

KURUMI_PORT=${KURUMI_PORT:-18080}
AGENT_PORT=${AGENT_PORT:-18000}
LOG_DIR=${E2E_LOG_DIR:-$(mktemp -d)}
mkdir -p "$LOG_DIR"
# 「现场库」会被反复强制删除重建（DROP DATABASE … WITH (FORCE)），不要指向任何有用的库。
# 默认名带上端口，同一台机器上用不同端口同时跑两次评测时不会互相删库
export EVAL_LIVE_DB=${EVAL_LIVE_DB:-kurumi_eval_live_$KURUMI_PORT}
# 两个服务共用的随机密钥，只在这次运行里有效
export JWT_SECRET=${JWT_SECRET:-$(python3 -c 'import secrets; print(secrets.token_hex(32))')}
export AGENT_SERVICE_TOKEN=${AGENT_SERVICE_TOKEN:-$(python3 -c 'import secrets; print(secrets.token_hex(32))')}

pids=()
cleanup() {
  # uv run 会再起一个子进程（uvicorn），连子进程一起结束并等它们退出，免得端口被残留的进程占着
  for p in "${pids[@]}"; do pkill -TERM -P "$p" 2>/dev/null || true; kill "$p" 2>/dev/null || true; done
  for p in "${pids[@]}"; do wait "$p" 2>/dev/null || true; done
}
trap cleanup EXIT

wait_for() {  # wait_for <名称> <URL> <可以接受的 HTTP 状态>
  for _ in $(seq 1 120); do
    code=$(curl -s -o /dev/null -w '%{http_code}' "$2" || true)
    [ "$code" = "$3" ] && return 0
    sleep 1
  done
  echo "$1 没有在 120 秒内启动，日志在 $LOG_DIR" >&2
  exit 1
}

# Java：连现场库，不跑 Flyway（表由评测框架从迁移文件建好），不用 dev profile（不装演示数据）
eval "$(uv run python -m app.eval_adapter)"
SPRING_PROFILES_ACTIVE=eval SPRING_FLYWAY_ENABLED=false SERVER_PORT=$KURUMI_PORT \
  java -jar "$JAR" > "$LOG_DIR/kurumi.log" 2>&1 &
pids+=($!)

# Agent：评测时放宽配额，所有用例都用同一个 fixture 用户，不放宽会互相触发限流
# 预算记录放进这次运行的日志目录，不和本机其他 Agent 实例共用；全站预算也放宽，评测的花费由月度预算的总账另算
KURUMI_API_URL=http://localhost:$KURUMI_PORT AGENT_REQUESTS_PER_MINUTE=1000 AGENT_STATE_DIR="$LOG_DIR/state" AGENT_MONTHLY_BUDGET_CNY=100000 \
AGENT_DAILY_TOKENS_USER=100000000 AGENT_DAILY_TOKENS_ADMIN=100000000 AGENT_TASKS_ENABLED="$AGENT_TASKS_ENABLED_VALUE" \
  uv run uvicorn --factory app.main:create_app --port "$AGENT_PORT" > "$LOG_DIR/agent.log" 2>&1 &
pids+=($!)

wait_for "Java 后端" "http://localhost:$KURUMI_PORT/internal/agent/v1/account" 401
wait_for "Agent 服务" "http://localhost:$AGENT_PORT/healthz" 200
echo "服务已启动，日志在 $LOG_DIR"

EVAL_AGENT_URL=http://localhost:$AGENT_PORT EVAL_KURUMI_URL=http://localhost:$KURUMI_PORT \
  uv run python -m evals run --agent "$AGENT_FACTORY" "$@"
