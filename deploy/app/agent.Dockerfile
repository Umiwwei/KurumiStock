# Agent 服务 / MCP 只读适配器 / RAG 迁移与入库任务共用的镜像（构建上下文是仓库根目录）。
#
# torch 的装法由 TORCH_VARIANT 决定：
#   cpu（默认）：torch 从 PyTorch 官方 CPU 源装（与 uv.lock 同一版本），其余依赖按 uv.lock 的精确版本装、不再解析，
#                镜像比带 CUDA 的小几个 GB；需要能访问 download.pytorch.org
#   locked     ：完全按 uv.lock 装（PyPI 上 Linux 版 torch 会带 CUDA 依赖，镜像大很多，但只需要 PyPI）
#
# 单阶段构建：依赖直接装进最终镜像的 /opt/venv（多阶段 COPY 会把几个 GB 的 venv 再复制一份）。
FROM python:3.12-slim
ARG TORCH_VARIANT=cpu
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu

ENV VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_NO_CACHE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    HF_HOME=/models \
    AGENT_STATE_DIR=/state \
    HF_HUB_DISABLE_TELEMETRY=1

# uv 从 PyPI 装（固定版本）：只依赖 PyPI，不需要访问 ghcr.io
RUN pip install --no-cache-dir uv==0.11.32

WORKDIR /app/agent
COPY agent/pyproject.toml agent/uv.lock ./
RUN uv venv /opt/venv \
 && if [ "$TORCH_VARIANT" = "cpu" ]; then \
      uv export --locked --no-dev --extra rag --no-hashes --no-emit-project > /tmp/locked.txt \
      && torch_version="$(sed -n 's/^torch==\([^ ;]*\).*/\1/p' /tmp/locked.txt)" \
      && test -n "$torch_version" \
      && grep -v -E '^(torch|triton|nvidia-[a-z0-9-]+|cuda-[a-z0-9-]+)==' /tmp/locked.txt > /tmp/requirements.txt \
      && uv pip install --python /opt/venv "torch==${torch_version}" --index-url "$TORCH_INDEX_URL" \
      && uv pip install --python /opt/venv --no-deps -r /tmp/requirements.txt \
      && rm /tmp/locked.txt /tmp/requirements.txt; \
    elif [ "$TORCH_VARIANT" = "locked" ]; then \
      UV_PROJECT_ENVIRONMENT=/opt/venv uv sync --locked --no-dev --extra rag --no-install-project; \
    else \
      echo "TORCH_VARIANT 只能是 cpu 或 locked：$TORCH_VARIANT" >&2; exit 1; \
    fi

# /models：向量模型缓存（HF_HOME）；/state：Agent 跨重启保留的状态（月度预算 budget.json，AGENT_STATE_DIR）。
# 在镜像里先建好并交给运行用户：compose 的命名卷第一次挂载时会继承这个属主
RUN useradd --system --uid 10001 --home-dir /app kurumi && mkdir -p /models /state && chown kurumi /models /state
# 帮助文档入库读 docs/help（evals/retrieval 按 agent/../docs/help 找），所以保留 agent 与 docs 的相对位置
COPY agent/ /app/agent/
COPY docs/help/ /app/docs/help/
USER kurumi
EXPOSE 8000 19000
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
