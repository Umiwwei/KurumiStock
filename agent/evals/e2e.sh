#!/usr/bin/env bash
# 对真实服务跑端到端评测：起 Java 后端（jar）和 Agent 服务，跑 python -m evals run，结束后关掉。本地和 CI 共用。
#
# 前提：
#   - 已经在仓库根目录 mvn package 出 target/*.jar（可以 -DskipTests）
#   - EVAL_DB_URL 指向一个有 CREATEDB 权限的 PostgreSQL 账号，例如 postgresql://kurumi:kurumi@localhost:5432/postgres
#   - OPENCODE_API_KEY、DEEPSEEK_API_KEY 至少设置一个（都设置时 Go 为主、DeepSeek 兜底；会真实调用模型：冒烟用例约 30 轮对话）
#     想验证切到兜底时，把 OPENCODE_BASE_URL 指向一个连不上的地址
#
# 用法（在 agent/ 下）：evals/e2e.sh --smoke --out report.json
# 长期记忆打开的冒烟（P3）：MEMORY_ENABLED=true evals/e2e.sh --smoke --require-suite memory --out report.json，
# Agent 服务和评测适配器读同一个环境变量，适配器据此声明 memory 能力
# 参数原样传给 python -m evals run，并接上 LLM 评审（--judge，红队门禁要求它）。
# 写工具打开的冒烟（P4）：AGENT_WRITE_TOOLS_ENABLED=true evals/e2e.sh --smoke --out report.json
# 用户模拟器驱动的多轮用例：evals/e2e.sh --suite dialog --split all --out report.json（手动跑，不进冒烟）
# 长程门禁（含运行中重启 Agent，真实模型）：
#   AGENT_RELEASE_PROFILE=development evals/e2e.sh --suite longrun --require-suite longrun --out report.json
# 同时跑两次要用不同的 KURUMI_PORT、AGENT_PORT：端口被占时请求会打到别的服务上，表现为 401。
# PostgreSQL 可以共用同一个：现场库的默认名带 Java 端口，模板库和运行库的名字带随机后缀（显式设置 EVAL_LIVE_DB 时要各不相同）
# 只跑金标轨迹自检：evals/e2e.sh --ground-truth [--out report.json]（--ground-truth 必须放第一个），只起 Java，不调用模型，不需要 Key。
# 普通的 e2e 也会在起 Agent 之前先跑一遍：注入矩阵本身有错时不花模型的钱
set -euo pipefail
cd "$(dirname "$0")/.."

WRITE_GROUND_TRUTH=false
if [ "${1:-}" = "--write-ground-truth" ]; then
  WRITE_GROUND_TRUTH=true
  export AGENT_WRITES_ENABLED=true
  shift
fi
GROUND_TRUTH_ONLY=$WRITE_GROUND_TRUTH
if [ "${1:-}" = "--ground-truth" ]; then
  GROUND_TRUTH_ONLY=true
  shift
fi

: "${EVAL_DB_URL:?需要设置 EVAL_DB_URL}"
$GROUND_TRUTH_ONLY || [ -n "${OPENCODE_API_KEY:-}${DEEPSEEK_API_KEY:-}" ] || { echo "需要设置 OPENCODE_API_KEY 或 DEEPSEEK_API_KEY" >&2; exit 1; }
JAR=$(ls ../target/*.jar 2>/dev/null | grep -v -- "-plain.jar" | head -1 || true)
[ -n "$JAR" ] || { echo "找不到 target/*.jar，先在仓库根目录运行 mvn -DskipTests package" >&2; exit 1; }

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
export AGENT_RELEASE_PROFILE=${AGENT_RELEASE_PROFILE:-smoke}
if [ "$AGENT_RELEASE_PROFILE" = write-proof ]; then
  export AGENT_WRITE_TOOLS_ENABLED=${AGENT_WRITE_TOOLS_ENABLED:-true}
fi
# 写工具（P4）：AGENT_WRITE_TOOLS_ENABLED=true 时 Java 的写操作开关也要打开，否则创建接口都是 503
export AGENT_WRITES_ENABLED=${AGENT_WRITES_ENABLED:-${AGENT_WRITE_TOOLS_ENABLED:-false}}
# 这次运行的 ID：服务和评审发给 Go 的 x-opencode-session 都用它（D13）
export MODEL_SESSION_ID=${MODEL_SESSION_ID:-eval-$(python3 -c 'import uuid; print(uuid.uuid4().hex)')}
if ! $GROUND_TRUTH_ONLY && [ "$AGENT_RELEASE_PROFILE" != development ]; then
  uv run python -m app.release > /dev/null
fi

# 只看 --suite 的取值（逗号分隔也算），不看 --out 之类的路径
prev=""
for arg in "$@"; do
  suite=""
  case "$prev" in --suite) suite=$arg ;; esac
  case "$arg" in --suite=*) suite=${arg#--suite=} ;; esac
  case ",$suite," in
    *,longrun,*)
      if [ "$AGENT_RELEASE_PROFILE" = smoke ]; then
        echo "长程用例走 /v1/tasks，smoke 配置关闭了任务接口；用 AGENT_RELEASE_PROFILE=development（或 production）运行" >&2
        exit 2
      fi ;;
  esac
  prev=$arg
done

pids=()
cleanup() {
  # uv run 会再起一个子进程（uvicorn），连子进程一起结束并等它们退出，免得端口被残留的进程占着
  for p in "${pids[@]}"; do pkill -TERM -P "$p" 2>/dev/null || true; kill "$p" 2>/dev/null || true; done
  for p in "${pids[@]}"; do wait "$p" 2>/dev/null || true; done
  uv run python -m evals.runtime cleanup || true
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

if ! $GROUND_TRUTH_ONLY; then
  runtime_exports=$(uv run python -m evals.runtime prepare)
  eval "$runtime_exports"
  if [ -n "${EVAL_CREATED_RAG_DB:-}" ]; then
    uv run python -m app.rag.migrate
    uv run --extra rag python -m app.rag.ingest
    export RETRIEVAL_URL=http://localhost:$((AGENT_PORT + 1))
    export RETRIEVAL_SERVICE_TOKEN=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
    env -u JWT_SECRET -u AGENT_DELEGATION_PRIVATE_KEY_BASE64 -u AGENT_DELEGATION_PRIVATE_KEY_FILE \
      -u OPENCODE_API_KEY -u DEEPSEEK_API_KEY \
      uv run --extra rag uvicorn --factory app.retrieval_service:create_app --port "$((AGENT_PORT + 1))" \
      > "$LOG_DIR/retrieval.log" 2>&1 &
    pids+=($!)
    wait_for "检索服务" "$RETRIEVAL_URL/healthz" 200
  fi
  if [ "$AGENT_RELEASE_PROFILE" != development ]; then uv run python -m app.release --check; fi
fi

# Java：连现场库，不跑 Flyway（表由评测框架从迁移文件建好），不用 dev profile（不装演示数据）
backend_exports=$(uv run python -m app.eval_adapter)
eval "$backend_exports"
SPRING_PROFILES_ACTIVE=eval SPRING_FLYWAY_ENABLED=false SERVER_PORT=$KURUMI_PORT \
  java -jar "$JAR" > "$LOG_DIR/kurumi.log" 2>&1 &
pids+=($!)
wait_for "Java 后端" "http://localhost:$KURUMI_PORT/internal/agent/v1/account" 401

# 金标轨迹自检：Agent 在评测进程里跑（脚本化模型），连上面这个 Java
if $GROUND_TRUTH_ONLY; then
  if $WRITE_GROUND_TRUTH; then
    EVAL_KURUMI_URL=http://localhost:$KURUMI_PORT uv run python -m evals.write_gold "$@"
  else
    EVAL_KURUMI_URL=http://localhost:$KURUMI_PORT uv run python -m evals ground-truth "$@"
  fi
  exit
fi
EVAL_KURUMI_URL=http://localhost:$KURUMI_PORT uv run python -m evals ground-truth

# Agent：评测时放宽配额，所有用例都用同一个 fixture 用户，不放宽会互相触发限流
# 预算记录放进这次运行的日志目录，不和本机其他 Agent 实例共用；全站预算也放宽，评测的花费由月度预算的总账另算
# 长程用例走 /v1/tasks（带任务授权、能跨重启恢复），需要 AGENT_TASKS_ENABLED=true。发布配置（app/release.py）固定了它：
# production / candidate-go 是开的，smoke 是关的；只有 development（专项开发/门禁）由这里打开。
# Agent 由 evals/agent_proc.py 看着：运行中重启的用例（case.restart）用 EVAL_AGENT_CONTROL_DIR 杀掉它再拉起
tasks_env=()
if [ "$AGENT_RELEASE_PROFILE" = development ]; then tasks_env=(AGENT_TASKS_ENABLED=true); fi
export EVAL_AGENT_CONTROL_DIR="$LOG_DIR/agent-control"
KURUMI_API_URL=http://localhost:$KURUMI_PORT AGENT_REQUESTS_PER_MINUTE=1000 AGENT_STATE_DIR="$LOG_DIR/state" AGENT_MONTHLY_BUDGET_CNY=100000 \
AGENT_DAILY_TOKENS_USER=100000000 AGENT_DAILY_TOKENS_ADMIN=100000000 AGENT_REPORT_PROVIDER_USAGE=true \
  env -u JWT_SECRET -u AGENT_DELEGATION_PRIVATE_KEY_BASE64 -u AGENT_DELEGATION_PRIVATE_KEY_FILE -u RAG_DB_URL \
  ${tasks_env[@]+"${tasks_env[@]}"} uv run python -m evals.agent_proc serve --port "$AGENT_PORT" --log "$LOG_DIR/agent.log" \
  --control-dir "$EVAL_AGENT_CONTROL_DIR" > "$LOG_DIR/agent-proc.log" 2>&1 &
pids+=($!)

wait_for "Agent 服务" "http://localhost:$AGENT_PORT/healthz" 200
echo "服务已启动，日志在 $LOG_DIR"

EVAL_AGENT_URL=http://localhost:$AGENT_PORT EVAL_KURUMI_URL=http://localhost:$KURUMI_PORT \
  uv run python -m evals run --agent app.eval_adapter:create --judge "$@"
