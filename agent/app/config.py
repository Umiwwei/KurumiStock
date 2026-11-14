"""服务配置，全部来自环境变量（docs/development.md 的「Agent 服务」一节列出了每一项）。

密钥用 SecretStr 保存：打印配置、写日志时显示为 **********，不会泄露。
"""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .release import PROFILE_ENV, profile_environment

MIN_SECRET_BYTES = 32

# 单次检索返回条数上限（app/rag/search.py 与 evals/rag 共用）。放在配置模块是为了让
# RagSettings 校验与环境变量校验共用同一个上限，同时避免 search ↔ config 的环形 import。
MAX_TOP_K = 100


class ProfileSettings(BaseSettings):
    model_config = SettingsConfigDict(hide_input_in_errors=True)
    release_profile: str | None = Field(default=None, alias=PROFILE_ENV)

    @model_validator(mode="before")
    @classmethod
    def _release_defaults(cls, values):
        effective = profile_environment(values)
        aliases = {field.alias or name for name, field in cls.model_fields.items()}
        return {**values, **{key: value for key, value in effective.items() if key in aliases}}


class RagSettings(ProfileSettings):
    """RAG（P2）配置，见 docs/agent/p2-rag-plan.md §4。

    单独成一组：迁移入口（python -m app.rag.migrate）只需要这些配置，
    不需要 Agent 服务的必填密钥（AGENT_SERVICE_TOKEN / JWT_SECRET），因此可以单独构造。
    """

    model_config = SettingsConfigDict(env_file=None, extra="ignore", frozen=True)

    # 检索总开关：默认关闭，引用（D 阶段）完成前不影响现有对话（p2-rag-plan §7）。
    # 服务启动时不会因为打开它就去迁移或编码（D3），这些只在显式 CLI 里做。
    rag_enabled: bool = Field(default=False, alias="RAG_ENABLED")
    # 向量库连接串。向量存在同一个 PostgreSQL 实例的独立 rag schema 里，不进 Flyway 主链（D1），
    # 由 python -m app.rag.migrate 显式建表；默认不配，打开 RAG 时才必填。
    rag_db_url: SecretStr | None = Field(default=None, alias="RAG_DB_URL")
    # 编码和检索只在独立进程里执行，API 不加载向量模型。
    retrieval_url: str | None = Field(default=None, alias="RETRIEVAL_URL")
    retrieval_service_token: SecretStr | None = Field(default=None, alias="RETRIEVAL_SERVICE_TOKEN")
    # 检索返回条数（p2-rag-plan §4.2 的 search(query, k=5)）；上限与检索接口的 MAX_TOP_K 一致
    rag_top_k: int = Field(default=5, ge=1, le=MAX_TOP_K, alias="RAG_TOP_K")
    # 拒答阈值（D4，余弦相似度）：低于阈值的检索结果视为没有答案，触发拒答文案。
    # 帮助文档：2026-11-01 T4 用真实索引复跑 232 条标注集标定——开发集 173 条可回答问题 top1
    # 分数的 5% 分位（95% 的可回答问题不被误拒），对应开发集拒答拦截 12/14 = 85.7%（D8 门禁）。
    # 新闻：2026-11-02 上线收口用真实 RSS 快照重新标定（evals/rag/news/real/：BBC Business + Hacker News
    # 66 条、93 条标注，中文问英文新闻为主）——真实模型入库后 `python -m evals.rag --db --corpus news
    # --news-set real`，开发集 63 条可回答问题 top1 分数的 5% 分位 = 0.5442（简单负例拒答拦截 7/7，D8 门禁通过）。
    # 0.5442 时误拒：开发集 4/63、留出集 2/14（样本外偏高，样本少，作已知取舍）；之前 T7 用 24 条中文 fixture
    # 标定的 0.5842 在真实语料上误拒 11/77（跨语言相似度更低）。简单负例 top1 最高 0.411，离阈值有余量；
    # 近似负例（语料里有相关报道但没有问到的细节）只拦下 4/8，靠模型回答时说明资料里没有。RSS 源或语料规模变化时重标。
    rag_min_score_help: float = Field(default=0.535, ge=-1.0, le=1.0, alias="RAG_MIN_SCORE_HELP")
    rag_min_score_news: float = Field(default=0.5442, ge=-1.0, le=1.0, alias="RAG_MIN_SCORE_NEWS")
    # 新闻时间窗口（天）：服务检索只用发布时间在最近 N 天内的新闻，0 = 不按时间过滤。
    # 没有发布时间的新闻（rag 迁移 V2 之前入库、还没回填）在窗口打开时不参与检索——重跑一次
    # news_ingest 即可回填。评测 CLI 直接调 search()，不受这个窗口影响（fixture 的日期是固定的）。
    rag_news_max_age_days: int = Field(default=30, ge=0, le=3650, alias="RAG_NEWS_MAX_AGE_DAYS")
    # 向量模型与维度（ADR 0015：Qwen3-Embedding-0.6B，float32，1024 维）。
    # 改维度要同步改 agent/db/rag 里 rag.chunk.embedding 的列宽。
    rag_embedding_model: str = Field(default="Qwen/Qwen3-Embedding-0.6B", alias="RAG_EMBEDDING_MODEL")
    rag_embedding_dim: int = Field(default=1024, gt=0, alias="RAG_EMBEDDING_DIM")

    @model_validator(mode="after")
    def _enabled_needs_db_url(self) -> RagSettings:
        if self.rag_enabled and self.rag_db_url is None and self.retrieval_url is None:
            raise ValueError("RAG_ENABLED=true 时必须配置 RAG_DB_URL（向量库连接串）或 RETRIEVAL_URL（独立检索服务）")
        return self


class MemorySettings(ProfileSettings):
    """长期记忆（P3）配置，见 docs/agent/p3-memory-plan.md D2–D7。

    单独成一组：评测适配器（app/eval_adapter.py）按它声明 memory 能力，不需要 Agent 服务的必填密钥。
    """

    model_config = SettingsConfigDict(env_file=None, extra="ignore", frozen=True)

    # 总开关，默认关闭：关闭时不调记忆接口、提示词不变，对话行为和接入前完全一致（p3-memory-plan §7 回滚）
    memory_enabled: bool = Field(default=False, alias="MEMORY_ENABLED")
    # 一轮结束后的抽取（读记忆、调模型、写入）整体的超时（秒）。抽取在后台做，超时只记 warning；
    # 下一轮开始前最多等上一轮的抽取这么久，好让它读到刚写进去的记忆
    memory_extract_timeout_s: float = Field(default=15.0, gt=0, le=120, alias="MEMORY_EXTRACT_TIMEOUT_S")


# 服务配置 = RAG 配置（RagSettings，独立成组是为了迁移 CLI 不需要 Agent 服务的必填密钥）+ 记忆配置 + 下面这些
class WriteToolSettings(ProfileSettings):
    """只解析写工具开关，评测适配器和服务共用同一份解析，不会一边开一边关。"""

    model_config = SettingsConfigDict(env_file=None, extra="ignore", frozen=True)

    # 写工具总开关（p4-write-plan D15），默认关闭：关闭时用 system 提示词、不提供写工具，和接入前完全一致。
    # 打开时 Java 那边也要打开 AGENT_WRITES_ENABLED
    write_tools_enabled: bool = Field(default=False, alias="AGENT_WRITE_TOOLS_ENABLED")


class Settings(RagSettings, MemorySettings, WriteToolSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", frozen=True)

    # Java 后端：内部接口 /internal/agent/v1/* 的地址和服务令牌（和后端的 AGENT_SERVICE_TOKEN 是同一个值）
    kurumi_api_url: str = Field(default="http://localhost:8080", alias="KURUMI_API_URL")
    agent_service_token: SecretStr = Field(alias="AGENT_SERVICE_TOKEN")
    kurumi_api_timeout_s: float = Field(default=10.0, gt=0, alias="KURUMI_API_TIMEOUT_S")

    # 只接收受限委托；没有登录令牌的签名密钥。固定公钥用于离线测试，线上从 Java JWKS 读取。
    delegation_public_key: str | None = Field(default=None, alias="AGENT_DELEGATION_PUBLIC_KEY")
    jwt_issuer: str = Field(default="kurumistock", alias="JWT_ISSUER")

    # 模型：ID 和接口地址走配置，可替换（docs/agent/design.md「设计原则」）
    # MODEL_* 是兜底供应商 DeepSeek 官方的地址和模型；两个 Key 至少配一个，只配一个就只用那一个（app/providers.py）
    model_base_url: str = Field(default="https://api.deepseek.com", alias="MODEL_BASE_URL")
    model_name: str = Field(default="deepseek-flash", alias="MODEL_NAME")
    deepseek_api_key: SecretStr | None = Field(default=None, alias="DEEPSEEK_API_KEY")
    # 主供应商 OpenCode Go。不配 OPENCODE_API_KEY 就不走 Go
    opencode_api_key: SecretStr | None = Field(default=None, alias="OPENCODE_API_KEY")
    opencode_base_url: str = Field(default="https://opencode.ai/inference/go/openai/v1", alias="OPENCODE_BASE_URL")
    opencode_model: str = Field(default="deepseek-v4.1-flash", alias="OPENCODE_MODEL")
    # 所有调用都带这个 x-opencode-session（评测的运行 ID）；不设时对话用会话 ID 的摘要
    model_session_id: str | None = Field(default=None, alias="MODEL_SESSION_ID")
    # done.usage 里带上按供应商分开的用量。只给评测打开，默认不让终端用户看到供应商和额度
    report_provider_usage: bool = Field(default=False, alias="AGENT_REPORT_PROVIDER_USAGE")

    # 日志：部署时用 json，本地默认 text。级别只管 app 自己的日志
    log_format: Literal["text", "json"] = Field(default="text", alias="LOG_FORMAT")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(default="INFO", alias="LOG_LEVEL")

    # OpenTelemetry（ADR 0020）：配了 Collector 的地址才启用，优先于 Langfuse
    otel_endpoint: str | None = Field(default=None, alias="OTEL_EXPORTER_OTLP_ENDPOINT")
    # span 里是否带模型输入输出和工具参数（已脱敏，见 docs/security.md）；后端在第三方时可以关掉
    trace_content: bool = Field(default=True, alias="AGENT_TRACE_CONTENT")

    # 链路追踪（Langfuse，deploy/langfuse/）：三项都配了才启用
    langfuse_public_key: str | None = Field(default=None, alias="LANGFUSE_PUBLIC_KEY")
    langfuse_secret_key: SecretStr | None = Field(default=None, alias="LANGFUSE_SECRET_KEY")
    langfuse_host: str | None = Field(default=None, alias="LANGFUSE_HOST")

    # 浏览器直接调对话接口：允许跨域的前端地址，逗号分隔（和后端的 CORS_ALLOWED_ORIGINS 一样）
    cors_allowed_origins: str = Field(default="http://localhost:5173", alias="CORS_ALLOWED_ORIGINS")

    # 全站月度预算（app/budget.py）。只记 DeepSeek 官方的花费，OpenCode Go 是包月订阅，不计入。
    # 单价是元 / 百万 token，默认值取 deepseek-flash 的高峰价（budget.PEAK_PRICES，宁可早停）
    monthly_budget_cny: Decimal = Field(default=Decimal(100), gt=0, alias="AGENT_MONTHLY_BUDGET_CNY")
    price_input_cny: Decimal = Field(default=Decimal(2), ge=0, alias="MODEL_PRICE_INPUT_CNY")
    price_cached_input_cny: Decimal = Field(default=Decimal("0.04"), ge=0, alias="MODEL_PRICE_CACHED_INPUT_CNY")
    price_output_cny: Decimal = Field(default=Decimal(8), ge=0, alias="MODEL_PRICE_OUTPUT_CNY")
    # 需要跨重启保留的状态（目前只有预算记录 budget.json）放在这个目录
    state_dir: Path = Field(default=Path(".agent-state"), alias="AGENT_STATE_DIR")
    agent_db_url: SecretStr | None = Field(default=None, alias="AGENT_DB_URL")

    # 任务级限额（M1，docs/agent/long-horizon-plan.md §7）。默认值保持 P1 的单轮行为：
    # 最多 8 次工具调用、单次模型响应 4096 token、整轮输出跟随单次响应（默认 4096）。
    # AGENT_TASK_MAX_TOKENS / AGENT_TASK_WALL_CLOCK_S 默认不设；M2 的任务接口按任务配置打开。
    max_tool_calls: int = Field(default=8, ge=1, alias="AGENT_MAX_TOOL_CALLS")
    model_max_tokens: int = Field(default=4096, ge=1, alias="AGENT_MODEL_MAX_TOKENS")
    # 不设 = 跟随 AGENT_MODEL_MAX_TOKENS（保持 P1 的整轮输出上限）；显式设置才单独限制整轮输出
    task_max_output_tokens: int | None = Field(default=None, ge=1, alias="AGENT_TASK_MAX_OUTPUT_TOKENS")
    task_max_tokens: int | None = Field(default=None, ge=1, alias="AGENT_TASK_MAX_TOKENS")
    task_wall_clock_s: float | None = Field(default=None, gt=0, alias="AGENT_TASK_WALL_CLOCK_S")
    # 工具结果交给模型前的字符上限（M1-C）。不设 = 不限制，保持 P1 行为；M3 再调默认值。
    # 超限时按字段做有界投影（app/tools/compact.py），不是硬截断 JSON。下限 512：
    # 压缩元数据本身约 200 字符，再小就基本只剩元数据了。
    tool_result_max_chars: int | None = Field(default=None, ge=512, alias="AGENT_TOOL_RESULT_MAX_CHARS")

    # M2 进程内后台任务（app/tasks.py，docs/agent/long-horizon-plan.md §6 M2）。默认关闭灰度；
    # 开启后 /v1/tasks 才可用（HTTP 层按 tasks_enabled 决定是否暴露，见 app/task_api.py）。
    tasks_enabled: bool = Field(default=False, alias="AGENT_TASKS_ENABLED")
    # 重启后自动恢复满足条件的 /v1/tasks 任务（ADR 0029 F2）。关掉后任务不再做 checkpoint，
    # 重启时未完成的任务和 F2 之前一样标 interrupted（紧急回退用）
    recovery_enabled: bool = Field(default=True, alias="AGENT_RECOVERY_ENABLED")
    # 同时执行的 worker 数（排队中的任务状态保持 queued）
    task_concurrency: int = Field(default=4, ge=1, alias="AGENT_TASK_CONCURRENCY")
    # 每个用户同时 queued/running 的任务上限
    task_max_per_user: int = Field(default=2, ge=1, alias="AGENT_TASK_MAX_PER_USER")
    # 终态任务在内存里保留多久（秒），过期后在下次 create/get/list 时清理
    task_retention_s: float = Field(default=3600.0, gt=0, alias="AGENT_TASK_RETENTION_S")
    # 每个任务最多保留多少条事件；超出丢弃最老的，seq 不回退
    task_event_max: int = Field(default=5000, ge=10, alias="AGENT_TASK_EVENT_MAX")
    # 任务事件 SSE 心跳间隔（秒），HTTP 层用
    heartbeat_s: float = Field(default=15.0, gt=0, alias="AGENT_HEARTBEAT_S")
    # 每个用户同时打开的任务事件 SSE 连接上限
    task_sse_max_per_user: int = Field(default=5, ge=1, alias="AGENT_TASK_SSE_MAX_PER_USER")

    # 配额（docs/agent/design.md「配额与降级」）。评测时会调大，免得用例之间互相触发限流
    daily_tokens_user: int = Field(default=200_000, gt=0, alias="AGENT_DAILY_TOKENS_USER")
    daily_tokens_admin: int = Field(default=1_000_000, gt=0, alias="AGENT_DAILY_TOKENS_ADMIN")
    requests_per_minute: int = Field(default=10, gt=0, alias="AGENT_REQUESTS_PER_MINUTE")

    @field_validator("agent_service_token")
    @classmethod
    def _long_enough(cls, v: SecretStr, info) -> SecretStr:
        if len(v.get_secret_value().encode()) < MIN_SECRET_BYTES:
            raise ValueError(f"{info.field_name} 至少 {MIN_SECRET_BYTES} 字节")
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
