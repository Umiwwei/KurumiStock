"""检索：用户问题 → 编码 → 纯向量（pgvector 余弦）或混合（BM25 + 向量 RRF）top-k
（docs/agent/p2-rag-plan.md §4.2、§5 T4/T5、D2/D4/D8）。

两种模式共用同一套接口与返回结构，``mode`` 默认 ``"vector"``（T4 行为、D8 门禁口径）：

- ``mode="vector"``：编码问题 → pgvector 余弦距离 top-k（HNSW 索引），按距离升序返回；
- ``mode="hybrid"``（T5）：向量候选（同样走 HNSW 余弦）与 BM25 候选各取
  ``max(k, HYBRID_CANDIDATE_DEPTH)`` 个，用 RRF（``app/rag/hybrid.py``）融合两路名次。
  BM25 从 ``rag.chunk`` 全量语料建（中文二元组 + 英文按词，与 evals/retrieval/compare.py 同一份实现）。

口径：

- 相似度用 pgvector 余弦距离：``score = 1 - (embedding <=> query_vec)``，按距离升序返回；
- ``SearchHit.score`` 在两种模式下**都是余弦相似度**（混合模式里 BM25 独有的候选补算余弦，BM25 分数
  只用于排名、不进返回值）；``min_score`` 因此仍是余弦阈值：
  - 默认阈值按 ``corpus`` 选：``help`` 用 ``RagSettings.rag_min_score_help``（D4 的「95% 可回答问题 top1
    分数」标定值，见 agent/evals/rag/），``news`` 用 ``RagSettings.rag_min_score_news``（T7 标定前是占位 0.0）；
    显式传参可覆盖；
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
    RAG_DB_URL=... python -m app.rag.search "怎么下市价单" --mode hybrid   # T5 混合检索
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from pydantic import ValidationError

from app.config import MAX_TOP_K, RagSettings
from app.rag.encoder import EmbeddingEncoder, SentenceTransformerEncoder
from app.rag.hybrid import HYBRID_CANDIDATE_DEPTH, HYBRID_WEIGHTS, RRF_K, bm25_rank, rrf_fuse

# 同包内部工具：复用 migrate 的脱敏/配置错误口径（与 app/rag/ingest.py 相同；公共抽象留后续重构，
# DeepSeek 审阅第 9 条按「与 T3 一致、不修」处理）
from app.rag.migrate import _invalid_fields, _redact

# 建连超时（秒）：检索是请求路径，库连不上时不能无限挂起（DeepSeek 审阅）
CONNECT_TIMEOUT_S = 5

# 检索模式：默认纯向量（T4/D8 口径）；hybrid 是 T5 的 BM25 + 向量 RRF
RetrievalMode = Literal["vector", "hybrid"]
_MODES: tuple[RetrievalMode, ...] = ("vector", "hybrid")


# Qwen3-Embedding 官方检索用法：查询加任务指令、文档不加（ADR 0015「问题按各模型官方的检索用法编码」；
# 与 evals/retrieval/compare.py 的 query_prompt 同一句，两边指标可直接对比）。换模型要重新对照用法。
QUERY_INSTRUCTION = "Instruct: 根据用户的问题，检索能回答它的帮助文档章节\nQuery:"


def _source_condition(source_prefix: str | None) -> tuple[str, tuple[str, ...]]:
    """source 前缀过滤条件（SQL 片段 + 参数）；None 表示不过滤（默认行为不变）。

    ``rag.chunk`` 同时存帮助文档（``docs/help/xxx.md``）与新闻（``news:<id>``），``corpus`` 参数只选
    拒答阈值、不过滤语料；需要按语料隔离时（评测 / 只搜一种语料）传 ``source_prefix``，在 SQL 侧过滤，
    这样向量候选与混合模式的 BM25 语料都不会混入另一份语料。
    """
    if source_prefix is None:
        return "", ()
    if not isinstance(source_prefix, str) or not source_prefix.strip():
        raise ValueError("source_prefix 必须是非空字符串（如 docs/help/ 或 news:）")
    return "source like %s", (f"{source_prefix}%",)


def _and_clause(condition: str) -> str:
    return f"and {condition}" if condition else ""


def _where_clause(condition: str) -> str:
    return f"where {condition}" if condition else ""

# 余弦相似度 `1 - (embedding <=> query_vec)`；where 里重复一次表达式做阈值过滤，order by 用距离升序。
# 三个向量参数是同一个查询向量（pgvector 的 <=> 返回余弦距离，1 - 距离 = 余弦相似度）。
# {source_filter} 是可选语料隔离条件（见 search 的 source_prefix 参数），不使用时不拼任何条件。
_SEARCH_SQL = """
select id, title, body, 1 - (embedding <=> %s::vector) as score, published_at
from rag.chunk
where 1 - (embedding <=> %s::vector) >= %s {source_filter}
order by embedding <=> %s::vector
limit %s
"""

# 混合模式的向量候选：与 _SEARCH_SQL 同一个余弦表达式和排序，但不按阈值过滤——阈值是余弦口径，
# 要等 RRF 排完、BM25 独有候选补算余弦之后再统一过滤（否则 BM25 候选会被提前剪掉）。
# 第二排序键 id：RRF 的 rank 直接依赖候选顺序，余弦同分（或 pgvector 浮点比较相同）时必须有稳定
# 顺序才能复现结果；与 bm25_rank 的「同分按块 ID」一致。
_VECTOR_CANDIDATES_SQL = """
select id, title, body, 1 - (embedding <=> %s::vector) as score, published_at
from rag.chunk
{source_where}
order by embedding <=> %s::vector, id
limit %s
"""

# 混合模式的 BM25 语料：按需限定 source 前缀（不限定 = 全表扫；帮助文档 75 块，成本可忽略）；
# body 与向量编码用的是同一段文本
_CORPUS_SQL = "select id, title, body, published_at from rag.chunk {source_where}"

# BM25 独有候选的余弦补算：一次查回这些块的余弦相似度，SearchHit.score 在混合模式下仍是余弦
_COSINE_FOR_IDS_SQL = """
select id, 1 - (embedding <=> %s::vector) as score
from rag.chunk
where id = any(%s::text[])
"""


# rag 迁移 V2 的列：检索 SQL 都会 select 它，缺列时给可操作的报错而不是 UndefinedColumn
_PUBLISHED_AT_COLUMN_SQL = """
select 1 from information_schema.columns
where table_schema = 'rag' and table_name = 'chunk' and column_name = 'published_at'
"""


class SearchError(Exception):
    """检索失败（配置/数据/库状态问题）。message 直接给用户看，不能带连接串密码。"""


@dataclass(frozen=True)
class SearchHit:
    """一条检索命中：块 ID、标题（文件标题 > 节标题）、入库正文（Chunk.context）与余弦相似度分数。

    ``score`` 在两种检索模式下**都是余弦相似度**，但列表顺序不同：

    - ``mode="vector"``：按 ``score`` 降序（余弦距离升序）；
    - ``mode="hybrid"``：按 RRF（BM25 + 向量）融合顺序，``score`` 仍是该命中的余弦，但**不保证列表按
      ``score`` 降序**（RRF 第一名不一定是余弦最高的块）。

    服务层/拒答判断如果要「本次结果里最高的余弦」，用 ``max(hit.score for hit in hits)``，不要假设
    ``hits[0].score`` 最大（这是混合模式与 T4 纯向量模式的一个明确差异）。

    ``published_at`` 是 rag 迁移 V2 加的新闻发布时间（带时区）；帮助文档、以及 V2 之前入库还没回填的
    新闻为 ``None``。服务层用它做新闻时间窗口过滤、并在资料上下文里标出发布时间（app/rag_retrieval.py）。
    """

    id: str
    title: str
    body: str
    score: float
    published_at: datetime | None = None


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
    if conn.execute(_PUBLISHED_AT_COLUMN_SQL).fetchone() is None:
        raise SearchError("rag.chunk 缺 published_at 列（rag 迁移 V2）：先运行 python -m app.rag.migrate")


def query_text(query: str) -> str:
    """实际送去编码的查询文本：Qwen3-Embedding 官方检索指令 + 用户问题。"""
    return f"{QUERY_INSTRUCTION}{query}"


def _build_encoder(settings: RagSettings) -> EmbeddingEncoder:
    """默认编码器：与入库同一个模型、同样显式 float32（ADR 0015）；惰性 import torch。"""
    return SentenceTransformerEncoder(settings.rag_embedding_model, dim=settings.rag_embedding_dim)


def _resolve_mode(mode: str) -> RetrievalMode:
    if mode not in _MODES:
        raise ValueError(f"mode 只能是 'vector' 或 'hybrid'：{mode!r}")
    return mode


def _vector_hits(
    conn: psycopg.Connection,
    query_vector: Vector,
    *,
    top_k: int,
    threshold: float,
    source_prefix: str | None = None,
) -> list[SearchHit]:
    """纯向量路径：SQL 里按余弦阈值过滤 + 距离升序取 top-k（T4 行为，未改）。

    ``source_prefix`` 非 None 时在 SQL 里按 ``source like '<前缀>%'`` 限定语料（评测语料隔离用），
    默认 None 与 T4 完全一致。
    """
    condition, condition_params = _source_condition(source_prefix)
    rows = conn.execute(
        _SEARCH_SQL.format(source_filter=_and_clause(condition)),
        (query_vector, query_vector, threshold, *condition_params, query_vector, top_k),
    ).fetchall()
    return [
        SearchHit(id=row[0], title=row[1], body=row[2], score=float(row[3]), published_at=row[4]) for row in rows
    ]


def _hybrid_hits(
    conn: psycopg.Connection,
    query_vector: Vector,
    question: str,
    *,
    top_k: int,
    threshold: float,
    source_prefix: str | None = None,
) -> list[SearchHit]:
    """混合路径：向量候选 + BM25 候选 → RRF 融合 → 补算余弦 → 余弦阈值过滤 → 取前 top_k。

    阈值和返回分数都是余弦口径（与纯向量模式一致）：RRF 只决定顺序，低于阈值的候选照样丢弃，
    全被丢弃时返回空列表（拒答语义不变）。

    性能边界：当前实现**每个请求都全表扫描 ``rag.chunk`` 并重建 BM25 索引**（tokenize + IDF），
    只适合小语料（帮助文档 75 块，单次成本可忽略）。接入服务前需要缓存（按语料内容 hash 失效）
    或物化到单独表；新闻语料（T7）前必须评估——现在 hybrid 未接服务启动流程、RAG_ENABLED 默认关，
    所以暂不引入缓存。
    """
    depth = max(top_k, HYBRID_CANDIDATE_DEPTH)
    # 语料隔离（评测/只搜一种语料时传 source_prefix）：向量候选与 BM25 语料都限定 source 前缀，
    # 否则另一份语料的块会参与 RRF 排名、还会改变 BM25 的 N/df（IDF），把指标带偏。
    condition, condition_params = _source_condition(source_prefix)
    vector_rows = conn.execute(
        _VECTOR_CANDIDATES_SQL.format(source_where=_where_clause(condition)),
        (query_vector, *condition_params, query_vector, depth),
    ).fetchall()
    corpus_rows = conn.execute(
        _CORPUS_SQL.format(source_where=_where_clause(condition)), condition_params
    ).fetchall()

    # 两路候选各取 depth 个，按块在语料里的顺序无关；BM25 只用来排名，分数不进返回值
    bm25_ids = bm25_rank(question, [(row[0], row[2]) for row in corpus_rows], depth=depth)
    # 两路权重：向量为主、BM25 补充（HYBRID_WEIGHTS 的取值理由见 app/rag/hybrid.py）
    fused = rrf_fuse(
        [[row[0] for row in vector_rows], bm25_ids], k=RRF_K, weights=HYBRID_WEIGHTS
    )
    if not fused:
        return []

    # 余弦分数：向量候选本来就有；BM25 独有候选一次查回（SQL 里仍是 1 - 余弦距离）
    cosine = {row[0]: float(row[3]) for row in vector_rows}
    missing = [chunk_id for chunk_id, _ in fused if chunk_id not in cosine]
    if missing:
        for chunk_id, score in conn.execute(
            _COSINE_FOR_IDS_SQL, (query_vector, missing)
        ).fetchall():
            cosine[chunk_id] = float(score)

    titles = {row[0]: (row[1], row[2], row[3]) for row in corpus_rows}
    hits: list[SearchHit] = []
    for chunk_id, _ in fused:
        score = cosine.get(chunk_id)
        if score is None or score < threshold:
            continue
        entry = titles.get(chunk_id)
        if entry is None:
            # vector_rows 与 corpus_rows 是两条独立 SQL（READ COMMITTED 各自快照）：两次查询之间
            # 块被删除并提交时，融合结果里可能还有它、但语料行里已经没有了。跳过即可（下一次
            # 检索自然一致），不能让这里抛 KeyError（不是 psycopg.Error，会绕过 SearchError 收敛）。
            continue
        title, body, published_at = entry
        hits.append(SearchHit(id=chunk_id, title=title, body=body, score=score, published_at=published_at))
        if len(hits) == top_k:
            break
    return hits


def search(
    query: str,
    k: int | None = None,
    min_score: float | None = None,
    *,
    encoder: EmbeddingEncoder | None = None,
    db_url: str | None = None,
    corpus: Literal["help", "news"] = "help",
    mode: RetrievalMode = "vector",
    source_prefix: str | None = None,
) -> list[SearchHit]:
    """按余弦相似度检索语料块，返回 ``SearchHit`` 列表。

    默认 ``mode="vector"``：按余弦分数降序（距离升序）返回，与 T4 完全一致（D8 门禁口径）；
    ``mode="hybrid"``（T5）：按 RRF（BM25 + 向量）融合顺序返回，``SearchHit.score`` 仍是该命中的
    余弦相似度，因此 ``min_score`` 的余弦阈值语义与纯向量模式一致；但**列表不保证按 score 降序**
    （RRF 排序与余弦排序不同），需要最高余弦时用 ``max(hit.score for hit in hits)``。

    ``k`` 默认 ``RagSettings.rag_top_k``；``min_score`` 默认按 ``corpus`` 取配置：
    ``help`` → ``RagSettings.rag_min_score_help``（T4 标定值），``news`` → ``RagSettings.rag_min_score_news``
    （上线收口按真实 RSS 快照标定 0.5442）。显式传参覆盖默认值。低于阈值的命中一律丢弃（全部低于阈值时返回空列表）。
    编码器已保证返回 float32 归一化向量（app/rag/encoder.py），所以这里的余弦直接对应点积，不再做二次转换。

    ``corpus`` 只负责选默认阈值，**不过滤语料**（``rag.chunk`` 里帮助文档与新闻混存）；需要语料隔离时
    传 ``source_prefix``（如 ``docs/help/`` 或 ``news:``），它在 SQL 侧用 ``source like '<前缀>%'``
    过滤向量候选与混合模式的 BM25 语料。默认 ``None`` 检索全表，行为与 T4/T5 完全一致。

    异常约定：参数校验失败抛 ``ValueError``（``mode`` 不是 ``vector``/``hybrid``、``corpus`` 不是
    ``help``/``news``、``k`` 或 ``min_score`` 越界）；检索运行失败抛 ``SearchError``（缺连接串、
    库层错误、表缺失、查询向量维度不符等）。与 T4 的 corpus/k/min_score 校验保持同一类型，调用方
    需要同时处理这两种异常。
    """
    if not isinstance(query, str) or not query.strip():
        raise SearchError("检索问题不能为空")
    question = query.strip()
    if corpus not in _CORPUS_MIN_SCORE:
        raise ValueError(f"corpus 只能是 'help' 或 'news'：{corpus!r}")
    _resolve_mode(mode)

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
            if mode == "vector":
                return _vector_hits(
                    conn, query_vector, top_k=top_k, threshold=threshold,
                    source_prefix=source_prefix,
                )
            return _hybrid_hits(
                conn, query_vector, question, top_k=top_k, threshold=threshold,
                source_prefix=source_prefix,
            )
    except psycopg.Error as exc:
        # 库层异常在库函数里统一收敛成 SearchError 并脱敏连接串：调用方（服务/CLI）只处理
        # SearchError，避免把带密码的 DSN 打到 stderr 或日志里（DeepSeek 审阅，安全）。
        raise SearchError(f"检索失败：{_redact(str(exc), url)}") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.rag.search",
        description=(
            "检索帮助文档：默认纯向量余弦 top-k（docs/agent/p2-rag-plan.md §4.2、§5 T4），"
            "--mode hybrid 为 BM25 + 向量 RRF（§5 T5）"
        ),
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
    parser.add_argument(
        "--mode",
        choices=_MODES,
        default="vector",
        help="检索模式：vector=纯向量（默认，T4/D8 口径），hybrid=BM25 + 向量 RRF（T5）",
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
        hits = search(
            args.query,
            k=args.k,
            min_score=args.min_score,
            encoder=encoder,
            db_url=db_url,
            mode=args.mode,
        )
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
