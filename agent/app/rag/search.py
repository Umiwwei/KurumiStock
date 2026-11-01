"""向量检索：用户问题 → 编码 → pgvector 余弦 top-k（docs/agent/p2-rag-plan.md §4.2、§5 T4、D2/D4）。

口径：

- 相似度用 pgvector 余弦距离：``score = 1 - (embedding <=> query_vec)``，按距离升序返回；
- 默认 k 取 ``RagSettings.rag_top_k``（默认 5）；默认阈值按 ``corpus`` 选：``help`` 用
  ``RagSettings.rag_min_score_help``（D4 的「95% 可回答问题 top1 分数」标定值，见 agent/evals/rag/），
  ``news`` 用 ``RagSettings.rag_min_score_news``（T7 标定前是占位 0.0）；显式传参可覆盖；
- 低于 ``min_score`` 的结果全部丢弃，返回空列表：拒答文案由引用/服务层决定，这里不生成（T4 不越界）；
- 查询向量用与入库同一个编码器（app/rag/encoder.py，显式 float32，ADR 0015），
  pgvector 参数用 ``pgvector.psycopg.register_vector`` 注册（与入库同一套写法）；
- 查询文本按 Qwen3-Embedding 官方检索用法加任务指令、文档不加（ADR 0015 的选型脚本
  evals/retrieval/compare.py 用的是同一句 query_prompt；T3 的编码器没有 prompt 参数，所以这里拼到文本上）；
- 连接串取显式 ``db_url`` 参数或环境变量 ``RAG_DB_URL``；缺失时抛带操作指引的 ``SearchError``，
  不加载模型（CLI 退出码 2）。检索不做写操作，连接一律 ``with psycopg.connect(...)``。

CLI（冒烟用）：

    RAG_DB_URL=postgresql://kurumi:kurumi@localhost:5433/kurumi python -m app.rag.search "怎么下市价单"
    RAG_DB_URL=... python -m app.rag.search "怎么下市价单" --k 3 --min-score 0.6
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from typing import Literal

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from pydantic import ValidationError

from app.config import MAX_TOP_K, RagSettings
from app.rag.encoder import EmbeddingEncoder, SentenceTransformerEncoder

# 同包内部工具：复用 migrate 的脱敏/配置错误口径（与 app/rag/ingest.py 相同；公共抽象留后续重构，
# DeepSeek 审阅第 9 条按「与 T3 一致、不修」处理）
from app.rag.migrate import _invalid_fields, _redact

# 建连超时（秒）：检索是请求路径，库连不上时不能无限挂起（DeepSeek 审阅）
CONNECT_TIMEOUT_S = 5

# Qwen3-Embedding 官方检索用法：查询加任务指令、文档不加（ADR 0015「问题按各模型官方的检索用法编码」；
# 与 evals/retrieval/compare.py 的 query_prompt 同一句，两边指标可直接对比）。换模型要重新对照用法。
QUERY_INSTRUCTION = "Instruct: 根据用户的问题，检索能回答它的帮助文档章节\nQuery:"

# 余弦相似度 `1 - (embedding <=> query_vec)`；where 里重复一次表达式做阈值过滤，order by 用距离升序。
# 三个向量参数是同一个查询向量（pgvector 的 <=> 返回余弦距离，1 - 距离 = 余弦相似度）。
_SEARCH_SQL = """
select id, title, body, 1 - (embedding <=> %s::vector) as score
from rag.chunk
where 1 - (embedding <=> %s::vector) >= %s
order by embedding <=> %s::vector
limit %s
"""


class SearchError(Exception):
    """检索失败（配置/数据/库状态问题）。message 直接给用户看，不能带连接串密码。"""


@dataclass(frozen=True)
class SearchHit:
    """一条检索命中：块 ID、标题（文件标题 > 节标题）、入库正文（Chunk.context）与余弦相似度分数。"""

    id: str
    title: str
    body: str
    score: float


def _load_settings() -> RagSettings:
    """读取 RAG 配置；只报字段名，不带配置值（与 app/rag/migrate.py 的脱敏口径一致）。"""
    try:
        return RagSettings()
    except ValidationError as exc:
        raise SearchError(f"RAG 配置无效：{_invalid_fields(exc)}") from None


def _resolve_db_url(settings: RagSettings, db_url: str | None) -> str:
    """显式参数优先，否则取 RAG_DB_URL；都没有时抛带操作指引的 SearchError。"""
    if db_url:
        return db_url
    url = settings.rag_db_url
    if url is None:
        raise SearchError(
            "没有配置向量库连接串。请设置环境变量 RAG_DB_URL（见 docs/development.md 的 RAG 一节），"
            "并先运行 python -m app.rag.migrate 建表、python -m app.rag.ingest 入库。"
        )
    return url.get_secret_value()


def _resolve_k(k: int | None, settings: RagSettings) -> int:
    value = settings.rag_top_k if k is None else k
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"k 必须是整数：{value!r}")
    if value < 1:
        raise ValueError("k 必须大于 0")
    if value > MAX_TOP_K:
        raise ValueError(f"k 最多 {MAX_TOP_K}：一次检索不要超过 {MAX_TOP_K} 条")
    return value


# 语料 → 默认拒答阈值字段（帮助文档 T4 已标定，新闻等 T7 标定；两条语料分开配阈值，D4）
_CORPUS_MIN_SCORE = {"help": "rag_min_score_help", "news": "rag_min_score_news"}


def _resolve_min_score(min_score: float | None, settings: RagSettings, corpus: str) -> float:
    if corpus not in _CORPUS_MIN_SCORE:
        raise ValueError(f"corpus 只能是 'help' 或 'news'：{corpus!r}")
    default = getattr(settings, _CORPUS_MIN_SCORE[corpus])
    value = default if min_score is None else float(min_score)
    if not -1.0 <= value <= 1.0:
        raise ValueError(f"min_score 必须在 [-1, 1] 之间（余弦相似度的范围）：{value}")
    return value


def _check_schema(conn: psycopg.Connection) -> None:
    """建表是独立入口（python -m app.rag.migrate），这里缺表时给可操作的报错。"""
    if conn.execute("select to_regclass('rag.chunk')").fetchone()[0] is None:
        raise SearchError("向量表 rag.chunk 不存在：先运行 python -m app.rag.migrate 建表")


def query_text(query: str) -> str:
    """实际送去编码的查询文本：Qwen3-Embedding 官方检索指令 + 用户问题。"""
    return f"{QUERY_INSTRUCTION}{query}"


def _build_encoder(settings: RagSettings) -> EmbeddingEncoder:
    """默认编码器：与入库同一个模型、同样显式 float32（ADR 0015）；惰性 import torch。"""
    return SentenceTransformerEncoder(settings.rag_embedding_model, dim=settings.rag_embedding_dim)


def search(
    query: str,
    k: int | None = None,
    min_score: float | None = None,
    *,
    encoder: EmbeddingEncoder | None = None,
    db_url: str | None = None,
    corpus: Literal["help", "news"] = "help",
) -> list[SearchHit]:
    """按余弦相似度检索语料块，返回按分数降序（距离升序）的 ``SearchHit`` 列表。

    ``k`` 默认 ``RagSettings.rag_top_k``；``min_score`` 默认按 ``corpus`` 取配置：
    ``help`` → ``RagSettings.rag_min_score_help``（T4 标定值），``news`` → ``RagSettings.rag_min_score_news``
    （T7 标定前是占位 0.0）。显式传参覆盖默认值。低于阈值的命中一律丢弃（全部低于阈值时返回空列表）。
    编码器已保证返回 float32 归一化向量（app/rag/encoder.py），所以这里的余弦直接对应点积，不再做二次转换。
    """
    if not isinstance(query, str) or not query.strip():
        raise SearchError("检索问题不能为空")
    question = query.strip()
    if corpus not in _CORPUS_MIN_SCORE:
        raise ValueError(f"corpus 只能是 'help' 或 'news'：{corpus!r}")

    settings = _load_settings()
    top_k = _resolve_k(k, settings)
    threshold = _resolve_min_score(min_score, settings, corpus)
    url = _resolve_db_url(settings, db_url)
    active_encoder = encoder if encoder is not None else _build_encoder(settings)

    values = active_encoder.encode([query_text(question)])[0]
    if len(values) != active_encoder.dim:
        raise SearchError(f"查询向量维度是 {len(values)}，编码器配置的维度是 {active_encoder.dim}")
    query_vector = Vector([float(value) for value in values])

    try:
        with psycopg.connect(url, connect_timeout=CONNECT_TIMEOUT_S) as conn:
            register_vector(conn)
            _check_schema(conn)
            rows = conn.execute(
                _SEARCH_SQL, (query_vector, query_vector, threshold, query_vector, top_k)
            ).fetchall()
    except psycopg.Error as exc:
        # 库层异常在库函数里统一收敛成 SearchError 并脱敏连接串：调用方（服务/CLI）只处理
        # SearchError，避免把带密码的 DSN 打到 stderr 或日志里（DeepSeek 审阅，安全）。
        raise SearchError(f"检索失败：{_redact(str(exc), url)}") from None
    return [SearchHit(id=row[0], title=row[1], body=row[2], score=float(row[3])) for row in rows]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.rag.search",
        description="按余弦相似度检索帮助文档向量（docs/agent/p2-rag-plan.md §4.2、§5 T4）",
    )
    parser.add_argument("query", help="用户问题")
    parser.add_argument(
        "--k", type=int, default=None, metavar="N", help=f"返回条数，默认 RAG_TOP_K（1–{MAX_TOP_K}）"
    )
    parser.add_argument(
        "--min-score",
        type=float,
        default=None,
        metavar="X",
        help="拒答阈值（余弦相似度，-1 到 1），默认 RAG_MIN_SCORE_HELP",
    )
    args = parser.parse_args(argv)

    # 先校验配置与连接串再加载模型：缺 RAG_DB_URL / 参数非法时不必等模型加载
    try:
        settings = _load_settings()
        top_k = _resolve_k(args.k, settings)
        threshold = _resolve_min_score(args.min_score, settings, "help")
        db_url = _resolve_db_url(settings, None)
    except (SearchError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    print(f"加载向量模型 {settings.rag_embedding_model}（CPU，float32）…", file=sys.stderr, flush=True)
    try:
        encoder = _build_encoder(settings)
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"错误：加载向量模型失败：{exc}", file=sys.stderr)
        return 1

    started = time.perf_counter()
    try:
        hits = search(args.query, k=args.k, min_score=args.min_score, encoder=encoder, db_url=db_url)
    except SearchError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    elapsed_ms = (time.perf_counter() - started) * 1000

    for hit in hits:
        print(f"{hit.id}\t{hit.title}\t{hit.score:.4f}")
    if hits:
        print(
            f"命中 {len(hits)} 条（k={top_k}，min_score={threshold:.4f}），{elapsed_ms:.0f} ms",
            file=sys.stderr,
        )
    else:
        print(
            f"没有命中（k={top_k}，min_score={threshold:.4f}）：低于阈值或向量表为空，触发拒答；"
            f"{elapsed_ms:.0f} ms",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
