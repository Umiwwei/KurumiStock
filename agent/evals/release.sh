#!/usr/bin/env bash
# 发布验收必须和部署使用同一个命名配置；smoke 不代表发布验收。
set -euo pipefail
cd "$(dirname "$0")/.."
export AGENT_RELEASE_PROFILE=${1:-production}
if [ "$#" -gt 0 ]; then shift; fi
case "$AGENT_RELEASE_PROFILE" in
  production|candidate-go|write-proof) ;;
  *) echo "发布验收只接受 production、candidate-go 或 write-proof" >&2; exit 2 ;;
esac
exec bash evals/e2e.sh --smoke --require-suite memory "$@"
