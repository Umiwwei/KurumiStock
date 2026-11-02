"""T5 混合检索：BM25 口径复用、RRF 融合、``search(mode="hybrid")`` 的 DB 路径与对比评测。

不依赖模型下载：DB 路径全部用确定性 FakeEncoder；真实模型只在验收时手动跑一次（见 p2-rag-plan §5 T5）。
数据库用例需要真实 PostgreSQL + pgvector：没有 EVAL_DB_URL 时跳过（沿用 conftest 的 eval_db 口径）。
为了不在 EVAL_DB_URL 指向的共享库里留数据，数据库用例在同一个实例里建临时库，用例之间清空 rag.chunk，
模块结束时删库（与 test_rag_search.py 同一套写法）。

混合检索的 fake 数据特意造了「BM25 排名第一、但向量排名在候选深度之外」的块：用来验证
BM25 独有候选进入融合后，score 是补算出来的余弦（不是 BM25 分），以及余弦阈值照常过滤。
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import uuid
from collections.abc import Iterator, Sequence

import psycopg
import pytest
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.config import MAX_TOP_K
from app.rag.bm25 import BM25 as AppBM25
from app.rag.bm25 import tokenize
from app.rag.hybrid import HYBRID_CANDIDATE_DEPTH, HYBRID_WEIGHTS, RRF_K, bm25_rank, rrf_fuse
from app.rag.ingest import ingest
from app.rag.migrate import migrate
from app.rag.search import SearchError, query_text, search
from evals.rag import (
    BASELINE_HELP_CHUNKS,
    HYBRID_MAX_REGRESSION,
    RANK_DEPTH,
    ScoredQuery,
    build_report,
    compare_modes,
    comparison_to_json,
    render_comparison,
)
from evals.retrieval import Chunk, RetrievalQuery, load_chunks, load_queries
from evals.retrieval import compare as compare_module

# 清掉外部 RAG_* 环境变量，避免开发者 shell 的配置干扰测试（与 test_rag_search.py 同一套）
RAG_ENV_VARS = (
    "RAG_ENABLED",
    "RAG_DB_URL",
    "RAG_TOP_K",
    "RAG_MIN_SCORE_HELP",
    "RAG_MIN_SCORE_NEWS",
    "RAG_EMBEDDING_MODEL",
    "RAG_EMBEDDING_DIM",
)


@pytest.fixture(autouse=True)
def _clean_rag_env(monkeypatch):
    for name in RAG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


class FakeEncoder:
    """确定性假编码器：同一文本永远得到同一个归一化向量（与 test_rag_search.py 同口径）。"""

    model_name = "fake-encoder"
    load_s = None

    def __init__(self, dim: int = 1024):
        self.dim = dim
        self.calls: list[list[str]] = []

    def encode(self, texts: Sequence[str], *, batch_size: int | None = None) -> list[list[float]]:
        batch = list(texts)
        self.calls.append(batch)
        return [self._vector(text) for text in batch]

    def _vector(self, text: str) -> list[float]:
        seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")
        rng = random.Random(seed)
        values = [rng.uniform(-1.0, 1.0) for _ in range(self.dim)]
        norm = math.sqrt(sum(value * value for value in values)) or 1.0
        return [value / norm for value in values]


# ---- 数据库夹具：临时库 + 用例间清空（与 test_rag_search.py 同一套） ----


@pytest.fixture(scope="module")
def rag_db_url(eval_db) -> Iterator[str]:
    """在 EVAL_DB_URL 的实例里建一个 kurumi_rag_hybrid_* 临时库并应用 RAG 迁移，模块结束删库。"""
    name = f"kurumi_rag_hybrid_{uuid.uuid4().hex[:10]}"
    try:
        with psycopg.connect(eval_db.admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
    except psycopg.errors.InsufficientPrivilege:
        pytest.skip("EVAL_DB_URL 的账号没有 CREATEDB 权限，跳过混合检索的数据库用例")
    # eval_db.url() 会带 search_path=biz，但临时库里没有 biz schema（RAG 迁移只建 rag schema 和
    # public 里的 vector 扩展），所以只换库名、去掉 options，让临时库的行为和真实 RAG 库一致
    params = conninfo_to_dict(eval_db.admin_url)
    params["dbname"] = name
    params.pop("options", None)
    url = make_conninfo(**params)
    try:
        try:
            migrate(url)
        except (psycopg.errors.InsufficientPrivilege, psycopg.errors.UndefinedFile):
            pytest.skip("临时库建不了 vector 扩展（需要 CREATE EXTENSION 权限或 pgvector 已装）")
        yield url
    finally:
        with psycopg.connect(eval_db.admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(name)))


@pytest.fixture
def clean_chunks(rag_db_url) -> Iterator[None]:
    """每个用例开始/结束都清空 rag.chunk：用例之间互不影响（临时库只有本模块在用）。"""

    def _clear() -> None:
        with psycopg.connect(rag_db_url) as conn:
            conn.execute("delete from rag.chunk")

    _clear()
    yield
    _clear()


# ---- 纯逻辑：BM25 口径复用（不需要数据库） ----


@pytest.mark.parametrize(
    "text",
    [
        "限价单 Limit Order T+1",
        "单",
        "怎么撤单 挂单列表",
        "T+1 settlement 和 T+0 有什么区别",
        "初始资金 100 万，怎么充值",
        "   ",
    ],
)
def test_tokenize_matches_compare_module(text):
    """token 规则与 evals/retrieval/compare.py 的 _tokens 逐字一致（T5「BM25 口径复用」）。"""
    assert tokenize(text) == compare_module._tokens(text)


def test_compare_module_reexports_shared_bm25():
    """compare.BM25 用同一份实现、仍是 Retriever 子类；compare._tokens 仍是同一个函数。"""
    assert issubclass(compare_module.BM25, AppBM25)
    assert issubclass(compare_module.BM25, compare_module.Retriever)
    retriever = compare_module.BM25()
    assert isinstance(retriever, compare_module.Retriever)
    assert retriever.name == "bm25"  # 协议属性仍可用
    assert compare_module._tokens is tokenize


def test_bm25_scores_match_compare_module():
    """同一语料、同一问句，混合检索用的 BM25 与离线选型脚本的 BM25 分数完全相同。"""
    docs = ["怎么撤单 挂单列表", "初始资金 100 万", "论坛发帖 社区规则", "市价单按什么价格成交"]
    app, legacy = AppBM25(), compare_module.BM25()
    app.index(docs)
    legacy.index(docs)
    for query in ["撤单", "市价单", "T+1", "完全无关的问题"]:
        assert app.search(query) == legacy.search(query)


def test_bm25_empty_corpus_returns_empty_scores():
    """空语料（混合检索扫到空表）不除零，返回空分数列表。"""
    bm25 = AppBM25()
    bm25.index([])
    assert bm25.search("撤单") == []


def test_bm25_rank_keeps_only_positive_matches():
    corpus = [("x#cancel", "怎么撤单 挂单列表"), ("y#fund", "初始资金 100 万"), ("z#forum", "论坛发帖")]
    assert bm25_rank("撤单", corpus, depth=10) == ["x#cancel"]
    assert bm25_rank("撤单", [], depth=10) == []
    with pytest.raises(ValueError, match="depth"):
        bm25_rank("撤单", corpus, depth=0)


def test_bm25_rank_tie_breaks_by_chunk_id():
    """同分按块 ID 排序，保证同一份语料每次跑出的候选顺序一致（语料顺序反过来也一样）。"""
    corpus = [("b#two", "撤单 挂单列表"), ("a#one", "撤单 挂单列表")]
    assert bm25_rank("撤单", corpus, depth=2) == ["a#one", "b#two"]


# ---- 纯逻辑：RRF 数学（不需要数据库） ----


def test_rrf_scores_and_accumulation():
    fused = dict(rrf_fuse([["a", "b"], ["b", "c"]], k=60))
    assert fused["a"] == pytest.approx(1 / 61)
    assert fused["b"] == pytest.approx(1 / 61 + 1 / 62)  # 两路都出现：分数累加
    assert fused["c"] == pytest.approx(1 / 62)
    order = [chunk_id for chunk_id, _ in rrf_fuse([["a", "b"], ["b", "c"]], k=60)]
    assert order == ["b", "a", "c"]  # 重复块只出现一次
    assert len(order) == len(set(order))


def test_rrf_empty_lists():
    assert rrf_fuse([]) == []
    assert rrf_fuse([[], []]) == []


def test_rrf_ties_keep_first_appearance_order():
    """同分时按首次出现顺序：路 1 的第 1 名排在同一分的路 2 名次之前。"""
    assert [chunk_id for chunk_id, _ in rrf_fuse([["a"], ["b"]])] == ["a", "b"]
    # x 和 y 分数完全相同（1/61 + 1/62），x 在路 1 先出现 → x 在前
    assert [chunk_id for chunk_id, _ in rrf_fuse([["x", "y"], ["y", "x"]])] == ["x", "y"]


def test_rrf_duplicate_within_same_list_counts_once():
    fused = rrf_fuse([["a", "a", "b"]], k=60)
    assert [chunk_id for chunk_id, _ in fused] == ["a", "b"]
    assert dict(fused)["a"] == pytest.approx(1 / 61)
    assert dict(fused)["b"] == pytest.approx(1 / 62)  # 去重后名次连续编号


def test_rrf_limit_truncates_after_fusion():
    full = rrf_fuse([["a", "b"], ["b", "c"]])
    assert rrf_fuse([["a", "b"], ["b", "c"]], limit=2) == full[:2]
    assert rrf_fuse([["a"]], limit=1) == [("a", pytest.approx(1 / 61))]
    with pytest.raises(ValueError, match="limit"):
        rrf_fuse([["a"]], limit=0)
    with pytest.raises(ValueError, match="k"):
        rrf_fuse([["a"]], k=0)


def test_zero_score_bm25_candidates_never_enter_fusion():
    """BM25 路只交出有词法命中的候选：零分块不会因为「排在 BM25 路」白拿融合分。"""
    corpus = [("match#cancel", "怎么撤单 挂单列表"), ("noise#fund", "初始资金 100 万")]
    assert bm25_rank("撤单", corpus, depth=10) == ["match#cancel"]  # 零分块不是候选
    fused = [chunk_id for chunk_id, _ in rrf_fuse([["vector#top"], bm25_rank("撤单", corpus, depth=10)])]
    assert fused == ["vector#top", "match#cancel"]
    assert "noise#fund" not in fused


def test_rrf_weights_scale_rank_contributions():
    """加权 RRF：分数 = Σ weight/(k+rank)；默认等权，权重能改变两路之间的排序。"""
    assert dict(rrf_fuse([["a"], ["b"]], k=60)) == {"a": pytest.approx(1 / 61), "b": pytest.approx(1 / 61)}
    weighted = dict(rrf_fuse([["a"], ["b"]], k=60, weights=(2.0, 1.0)))
    assert weighted["a"] == pytest.approx(2 / 61)
    assert weighted["b"] == pytest.approx(1 / 61)
    # 同一块在两路出现时也按各路权重累加
    both = dict(rrf_fuse([["x", "y"], ["y", "x"]], k=60, weights=(3.0, 1.0)))
    assert both["x"] == pytest.approx(3 / 61 + 1 / 62)
    assert both["y"] == pytest.approx(3 / 62 + 1 / 61)
    # 等权时 x/y 同分（按首次出现 x 在前），把第二路权重调大后 y 反超
    assert [chunk_id for chunk_id, _ in rrf_fuse([["x"], ["y"]])] == ["x", "y"]
    assert [chunk_id for chunk_id, _ in rrf_fuse([["x"], ["y"]], weights=(1.0, 3.0))] == ["y", "x"]


def test_rrf_weights_validation():
    with pytest.raises(ValueError, match="weights 个数"):
        rrf_fuse([["a"], ["b"]], weights=(1.0,))
    for bad in (0.0, -1.0, float("inf"), float("nan")):
        with pytest.raises(ValueError, match="权重"):
            rrf_fuse([["a"]], weights=(bad,))


# ---- search() 的 mode 参数：不需要数据库的校验 ----


def test_search_rejects_unknown_mode():
    with pytest.raises(ValueError, match="mode"):
        search("问题", encoder=FakeEncoder(), mode="bm25")
    with pytest.raises(ValueError, match="mode"):
        search("问题", encoder=FakeEncoder(), mode=None)


def test_hybrid_mode_keeps_k_and_empty_query_validation():
    """hybrid 模式复用纯向量模式的参数校验（k 上限、空问题、缺连接串），不会绕过。"""
    with pytest.raises(ValueError, match="k 最多"):
        search("问题", k=MAX_TOP_K + 1, encoder=FakeEncoder(), mode="hybrid")
    with pytest.raises(SearchError, match="不能为空"):
        search("   ", encoder=FakeEncoder(), mode="hybrid")
    with pytest.raises(SearchError, match="RAG_DB_URL"):
        search("问题", encoder=FakeEncoder(), mode="hybrid")


# ---- DB 路径：混合检索的候选融合、补算余弦与阈值 ----


HYBRID_QUESTION = "怎么撤单"
HYBRID_TARGET = "trading#cancel-order"
# > HYBRID_CANDIDATE_DEPTH：保证目标块「向量排不进候选深度」，只能从 BM25 一路进入融合
HYBRID_FILLERS = HYBRID_CANDIDATE_DEPTH + 5


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def _orthogonal(vector: Sequence[float], reference: Sequence[float]) -> list[float]:
    """Gram-Schmidt：返回与 reference 正交的单位向量。"""
    projection = _cosine(vector, reference)
    residual = [value - projection * base for value, base in zip(vector, reference, strict=True)]
    norm = math.sqrt(sum(value * value for value in residual)) or 1.0
    return [value / norm for value in residual]


def _insert_rows(url: str, rows: Sequence[tuple[str, str, str, list[float]]]) -> None:
    """把 (块 ID, 标题, 正文, 向量) 直接写进 rag.chunk（绕过 ingest，方便构造确定的相似度）。"""
    with psycopg.connect(url) as conn:
        register_vector(conn)
        for chunk_id, title, body, embedding in rows:
            conn.execute(
                "insert into rag.chunk (id, source, title, body, embedding) values (%s, %s, %s, %s, %s)",
                (chunk_id, f"docs/help/{chunk_id.partition('#')[0]}.md", title, body, Vector(embedding)),
            )


def _embedding_with_cosine(query_vector: Sequence[float], cosine: float, noise: Sequence[float]) -> list[float]:
    """构造与 query_vector 余弦恰好为 ``cosine`` 的单位向量（噪声向量先对 query 做正交化）。"""
    orthogonal = _orthogonal(noise, query_vector)
    return [
        cosine * base + math.sqrt(1 - cosine * cosine) * extra
        for base, extra in zip(query_vector, orthogonal, strict=True)
    ]


def _insert_hybrid_chunks(url: str, encoder: FakeEncoder) -> dict[str, list[float]]:
    """插入混合检索用例的数据：目标块 BM25 排第一、余弦固定 -0.5（向量候选深度之外）。

    返回 块 ID → 入库向量，供测试独立复算余弦。
    """
    question_vector = encoder._vector(query_text(HYBRID_QUESTION))
    # 与查询向量正交的抖动 + -0.5 的投影 → 目标块余弦恰好是 -0.5
    target_embedding = _embedding_with_cosine(
        question_vector, -0.5, encoder._vector("目标块的正交抖动")
    )
    rows: list[tuple[str, str, str, list[float]]] = []
    for index in range(HYBRID_FILLERS):
        rows.append(
            (
                f"help#filler-{index:02d}",
                f"填充 > 第 {index} 节",
                f"这是无关的说明文字 第 {index} 条",
                encoder._vector(f"filler-{index}"),
            )
        )
    rows.append(
        (
            HYBRID_TARGET,
            "交易与订单 > 撤单",
            "交易与订单 > 撤单\n怎么撤单 撤单 挂单列表",
            target_embedding,
        )
    )
    _insert_rows(url, rows)
    return dict((chunk_id, embedding) for chunk_id, _, _, embedding in rows)


def test_hybrid_search_recomputes_cosine_for_bm25_only_candidate(rag_db_url, clean_chunks, monkeypatch):
    """BM25 独有候选进入融合后，SearchHit.score 是补算的余弦（-0.5），不是 BM25 分数。

    用等权 RRF 触发这条路径：正式权重是 2:1（向量:BM25），此时 BM25 独有候选的融合分低于所有
    向量候选，正常 k 内不会出现；补算余弦的代码路径在等权/更高 BM25 权重下才用得上，这里直接覆盖它。
    """
    import app.rag.search as search_module

    monkeypatch.setattr(search_module, "HYBRID_WEIGHTS", (1.0, 1.0))
    encoder = FakeEncoder()
    embeddings = _insert_hybrid_chunks(rag_db_url, encoder)
    question_vector = encoder._vector(query_text(HYBRID_QUESTION))

    # 纯向量 top-k 里没有目标块：它的余弦 -0.5 在 25 个块里排最后
    vector_hits = search(HYBRID_QUESTION, k=5, min_score=-1, encoder=encoder, db_url=rag_db_url)
    assert HYBRID_TARGET not in [hit.id for hit in vector_hits]

    hits = search(
        HYBRID_QUESTION, k=5, min_score=-1, encoder=encoder, db_url=rag_db_url, mode="hybrid"
    )
    assert len(hits) == 5
    ids = [hit.id for hit in hits]
    assert HYBRID_TARGET in ids  # BM25 一路把它带进了结果
    # RRF：目标块 BM25 第 1 名 = 1/61，与向量第 1 名同分；同分按首次出现顺序 → 目标块排第 2
    assert ids.index(HYBRID_TARGET) == 1
    for hit in hits:
        # 每个命中（包括 BM25 独有候选）的分数都等于查询向量与该块入库向量的余弦
        assert hit.score == pytest.approx(_cosine(question_vector, embeddings[hit.id]), abs=1e-4)
    target_hit = next(hit for hit in hits if hit.id == HYBRID_TARGET)
    assert target_hit.score == pytest.approx(-0.5, abs=1e-4)
    assert target_hit.title == "交易与订单 > 撤单"
    assert target_hit.body.startswith("交易与订单 > 撤单")


def test_hybrid_recomputes_cosine_with_production_weights(rag_db_url, clean_chunks):
    """正式 2:1 权重下补算余弦也能端到端触发：大 k 让 BM25 独有候选落在 top-k 内。

    为什么不用 k=5：2:1 下 BM25 第 1 名的 RRF 分是 1/61≈0.0164，向量第 20 名是 2/80=0.025，
    BM25 独有候选排在所有向量候选之后，k≤20 时不会出现在结果里（风险 1 描述的边界）。
    这里取 k=63（候选深度 = max(k, 20) = 63）：向量第 62 名 2/122 = 1/61 与 BM25 第 1 名同分
    （同分按首次出现，向量在前），第 63 名 2/123 < 1/61，目标块正好落进第 63 名 → top-k 内。
    """
    encoder = FakeEncoder()
    question_vector = encoder._vector(query_text(HYBRID_QUESTION))
    top_k = 63  # 候选深度 = max(k, 20) = 63；语料 64 块，目标块（余弦 -0.5）在向量候选深度之外
    rows: list[tuple[str, str, str, list[float]]] = [
        (
            f"help#filler-{index:02d}",
            f"填充 > 第 {index} 节",
            f"这是无关的说明文字 第 {index} 条",
            encoder._vector(f"filler-{index}"),
        )
        for index in range(top_k)  # 63 个填充块 + 目标块 = 64 块语料
    ]
    rows.append(
        (
            HYBRID_TARGET,
            "交易与订单 > 撤单",
            "交易与订单 > 撤单\n怎么撤单 撤单 挂单列表",
            _embedding_with_cosine(question_vector, -0.5, encoder._vector("目标块的正交抖动")),
        )
    )
    _insert_rows(rag_db_url, rows)

    vector_ids = [
        hit.id
        for hit in search(
            HYBRID_QUESTION, k=top_k, min_score=-1, encoder=encoder, db_url=rag_db_url
        )
    ]
    assert HYBRID_TARGET not in vector_ids  # 目标块不在向量候选深度内

    hits = search(
        HYBRID_QUESTION, k=top_k, min_score=-1, encoder=encoder, db_url=rag_db_url, mode="hybrid"
    )
    assert len(hits) == top_k
    assert hits[-1].id == HYBRID_TARGET  # 权重 2:1、正式常量，没有 monkeypatch
    assert hits[-1].score == pytest.approx(-0.5, abs=1e-4)  # 补算的余弦，不是 BM25 分（正数）
    assert all(hit.score > -0.5 for hit in hits[:-1])


def test_hybrid_equals_vector_when_no_lexical_overlap(rag_db_url, clean_chunks):
    """问句和语料完全没有词法重叠时 BM25 候选为空，hybrid 的排序必须与纯向量完全一致。

    这是「零分候选不进 RRF」的关键断言：否则 BM25 路会给任意块一个固定的融合分，
    把纯向量的排名搅乱。
    """
    encoder = FakeEncoder()
    _insert_hybrid_chunks(rag_db_url, encoder)
    question = "zzz qqq"  # 英文 token，中文语料里一个都没有 → BM25 全部零分、候选为空
    vector_hits = search(question, k=5, min_score=-1, encoder=encoder, db_url=rag_db_url)
    hybrid_hits = search(
        question, k=5, min_score=-1, encoder=encoder, db_url=rag_db_url, mode="hybrid"
    )
    assert [hit.id for hit in hybrid_hits] == [hit.id for hit in vector_hits]
    assert [hit.score for hit in hybrid_hits] == pytest.approx([hit.score for hit in vector_hits])


def test_hybrid_search_threshold_filters_on_cosine(rag_db_url, clean_chunks, monkeypatch):
    """阈值仍是余弦口径：BM25 独有候选余弦 -0.5，低于 -0.2 的阈值时被丢弃（等权下才进候选）。"""
    import app.rag.search as search_module

    monkeypatch.setattr(search_module, "HYBRID_WEIGHTS", (1.0, 1.0))
    encoder = FakeEncoder()
    _insert_hybrid_chunks(rag_db_url, encoder)

    filtered = search(
        HYBRID_QUESTION, k=5, min_score=-0.2, encoder=encoder, db_url=rag_db_url, mode="hybrid"
    )
    assert len(filtered) == 5
    assert HYBRID_TARGET not in [hit.id for hit in filtered]
    assert all(hit.score >= -0.2 for hit in filtered)

    # 阈值高到超过所有分数：全部丢弃 → 空列表（拒答语义与纯向量一致）
    assert (
        search(HYBRID_QUESTION, k=5, min_score=1.0, encoder=encoder, db_url=rag_db_url, mode="hybrid")
        == []
    )


def test_hybrid_search_respects_k(rag_db_url, clean_chunks):
    encoder = FakeEncoder()
    _insert_hybrid_chunks(rag_db_url, encoder)
    for k in (1, 3):
        hits = search(
            HYBRID_QUESTION, k=k, min_score=-1, encoder=encoder, db_url=rag_db_url, mode="hybrid"
        )
        assert len(hits) == k


def test_search_default_mode_is_vector(rag_db_url, clean_chunks):
    """不传 mode 时行为与 T4 完全一致（纯向量），与显式 mode="vector" 结果相同。"""
    encoder = FakeEncoder()
    _insert_hybrid_chunks(rag_db_url, encoder)
    default_hits = search(HYBRID_QUESTION, k=5, min_score=-1, encoder=encoder, db_url=rag_db_url)
    vector_hits = search(
        HYBRID_QUESTION, k=5, min_score=-1, encoder=encoder, db_url=rag_db_url, mode="vector"
    )
    assert default_hits == vector_hits


def test_hybrid_weights_keep_bm25_only_candidate_below_dense(rag_db_url, clean_chunks, monkeypatch):
    """正式权重 2:1 下 BM25 独有候选排在所有向量候选之后；等权时它会挤进前 5（这就是调权的原因）。"""
    encoder = FakeEncoder()
    _insert_hybrid_chunks(rag_db_url, encoder)
    production_hits = search(
        HYBRID_QUESTION, k=5, min_score=-1, encoder=encoder, db_url=rag_db_url, mode="hybrid"
    )
    assert HYBRID_WEIGHTS == (2.0, 1.0)
    assert HYBRID_TARGET not in [hit.id for hit in production_hits]

    import app.rag.search as search_module

    monkeypatch.setattr(search_module, "HYBRID_WEIGHTS", (1.0, 1.0))
    equal_weight_hits = search(
        HYBRID_QUESTION, k=5, min_score=-1, encoder=encoder, db_url=rag_db_url, mode="hybrid"
    )
    assert HYBRID_TARGET in [hit.id for hit in equal_weight_hits]


def test_weighted_hybrid_reorders_dense_candidates_with_bm25_signal(rag_db_url, clean_chunks):
    """加权 RRF 的实际作用：向量排第 2、但 BM25 排第 1 的块被提到融合第 1（等权也是第 1，但 2:1 更稳）。"""
    encoder = FakeEncoder()
    question = "怎么撤单"
    query_vector = encoder._vector(query_text(question))
    cosines = {
        "help#dense-a": 0.90,
        "help#dense-b": 0.80,
        "help#dense-c": 0.70,
        "help#dense-d": 0.60,
        "help#dense-e": 0.50,
    }
    bodies = {
        "help#dense-b": "交易与订单 > 撤单\n怎么撤单 撤单 挂单列表",
    }
    rows = [
        (
            chunk_id,
            f"标题 > 第 {index} 节",
            bodies.get(chunk_id, f"这是无关的说明文字 第 {index} 条"),
            _embedding_with_cosine(query_vector, cosine, encoder._vector(f"noise-{index}")),
        )
        for index, (chunk_id, cosine) in enumerate(cosines.items())
    ]
    _insert_rows(rag_db_url, rows)

    vector_ids = [
        hit.id
        for hit in search(question, k=5, min_score=-1, encoder=encoder, db_url=rag_db_url)
    ]
    assert vector_ids == ["help#dense-a", "help#dense-b", "help#dense-c", "help#dense-d", "help#dense-e"]

    hybrid_ids = [
        hit.id
        for hit in search(
            question, k=5, min_score=-1, encoder=encoder, db_url=rag_db_url, mode="hybrid"
        )
    ]
    # 两路都有：dense-a 只拿向量分 2/61；dense-b 拿向量 2/62 + BM25 1/61 → 反超到第 1
    assert hybrid_ids == ["help#dense-b", "help#dense-a", "help#dense-c", "help#dense-d", "help#dense-e"]


def test_hybrid_search_uses_configured_weights(rag_db_url, clean_chunks):
    """search(mode="hybrid") 的排序 = 用 HYBRID_WEIGHTS 手工 RRF 融合两路候选的结果（权重已接线）。"""
    encoder = FakeEncoder()
    _insert_hybrid_chunks(rag_db_url, encoder)
    # 向量候选 = 纯向量取 20 条（与 hybrid 的候选深度一致）；BM25 候选只有目标块（其余块没有词法重叠）
    vector_ids = [
        hit.id
        for hit in search(
            HYBRID_QUESTION,
            k=HYBRID_CANDIDATE_DEPTH,
            min_score=-1,
            encoder=encoder,
            db_url=rag_db_url,
        )
    ]
    fused = [chunk_id for chunk_id, _ in rrf_fuse([vector_ids, [HYBRID_TARGET]], weights=HYBRID_WEIGHTS)]
    expected = fused[:5]
    actual = [
        hit.id
        for hit in search(
            HYBRID_QUESTION, k=5, min_score=-1, encoder=encoder, db_url=rag_db_url, mode="hybrid"
        )
    ]
    assert actual == expected
    # 生产权重是向量为主、BM25 补充信号（等权和加权结果不同：等权时目标块会进前 5）
    assert HYBRID_WEIGHTS == (2.0, 1.0)
    equal_weight_order = [
        chunk_id
        for chunk_id, _ in rrf_fuse([vector_ids, [HYBRID_TARGET]], weights=(1.0, 1.0))
    ][:5]
    assert equal_weight_order != actual


def test_vector_candidates_tie_break_by_chunk_id(rag_db_url, clean_chunks):
    """余弦同分时按块 ID 升序，保证 hybrid 的 RRF rank 可复现（与 bm25_rank 的同分口径一致）。"""
    from app.rag.search import _VECTOR_CANDIDATES_SQL

    encoder = FakeEncoder()
    query_vector = encoder._vector(query_text("固定问题"))
    tied_embedding = encoder._vector("所有块共用同一个向量")
    rows = [
        (f"help#tie-{index:02d}", f"标题 {index}", f"正文 {index}", tied_embedding)
        for index in range(5)
    ]
    _insert_rows(rag_db_url, rows)
    with psycopg.connect(rag_db_url) as conn:
        register_vector(conn)
        candidates = conn.execute(
            _VECTOR_CANDIDATES_SQL.format(source_where=""), (Vector(query_vector), Vector(query_vector), 20)
        ).fetchall()
    ids = [row[0] for row in candidates]
    assert ids == sorted(ids)
    assert ids == [f"help#tie-{index:02d}" for index in range(5)]
    assert len({row[3] for row in candidates}) == 1  # 确认确实是同分，测的是 tie-breaker


def test_hybrid_search_empty_table_returns_empty(rag_db_url, clean_chunks):
    assert (
        search(HYBRID_QUESTION, min_score=-1, encoder=FakeEncoder(), db_url=rag_db_url, mode="hybrid")
        == []
    )


def test_search_cli_hybrid_prints_hits(rag_db_url, clean_chunks, monkeypatch, capsys):
    """CLI --mode hybrid：输出格式与纯向量一致（id/title/score 三列 + stderr 命中行）。"""
    import app.rag.search as search_module

    encoder = FakeEncoder()
    _insert_hybrid_chunks(rag_db_url, encoder)
    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setattr(search_module, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())

    assert search_module.main(["怎么撤单", "--k", "2", "--mode", "hybrid", "--min-score", "-1"]) == 0
    captured = capsys.readouterr()
    lines = captured.out.strip().splitlines()
    assert len(lines) == 2
    for line in lines:
        chunk_id, title, score = line.split("\t")
        assert "#" in chunk_id and title and -1.0 <= float(score) <= 1.0
    assert "命中 2 条" in captured.err


def test_search_cli_default_mode_is_vector(rag_db_url, clean_chunks, monkeypatch, capsys):
    import app.rag.search as search_module

    encoder = FakeEncoder()
    _insert_hybrid_chunks(rag_db_url, encoder)
    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setattr(search_module, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())

    assert search_module.main(["怎么撤单", "--k", "3", "--min-score", "-1"]) == 0
    captured = capsys.readouterr()
    ids = [line.split("\t")[0] for line in captured.out.strip().splitlines()]
    assert HYBRID_TARGET not in ids  # 纯向量取不到 BM25 独有的目标块
    assert "命中 3 条" in captured.err


class _FakeResult:
    def __init__(self, rows: Sequence[tuple]):
        self._rows = list(rows)

    def fetchall(self) -> list[tuple]:
        return self._rows


class _FakeConn:
    """按调用顺序返回假结果；用来模拟 hybrid 的三段查询（向量候选 → 语料 → 余弦补算）。"""

    def __init__(self, responses: Sequence[Sequence[tuple]]):
        self._responses = [list(rows) for rows in responses]
        self.calls = 0

    def execute(self, sql, params=None) -> _FakeResult:
        rows = self._responses[self.calls]
        self.calls += 1
        return _FakeResult(rows)


def test_hybrid_hits_skips_chunk_deleted_between_queries():
    """向量候选与语料是两条独立 SQL：两次查询之间块被删除时，跳过它而不是 KeyError。"""
    from app.rag.search import _hybrid_hits

    vector_rows = [
        ("gone#block", "旧标题", "旧正文", 0.9, None),  # 第二次查询时已删
        ("kept#block", "标题", "正文", 0.8, None),
    ]
    corpus_rows = [("kept#block", "标题", "正文", None)]
    conn = _FakeConn([vector_rows, corpus_rows])
    hits = _hybrid_hits(conn, Vector([0.0] * 1024), "问题", top_k=5, threshold=-1.0)
    assert [hit.id for hit in hits] == ["kept#block"]
    assert conn.calls == 2  # 没有触发余弦补算（两个候选都有向量分数）


def _ingest_help_docs(url: str) -> dict[str, Chunk]:
    chunks = load_chunks()
    stats = ingest(url, encoder=FakeEncoder(), batch_size=16)
    assert stats.encoded == len(chunks)
    return chunks


def test_collect_hybrid_on_real_index(rag_db_url, clean_chunks):
    """评测采集函数支持 mode="hybrid"：真实索引（临时库）+ FakeEncoder 跑通。"""
    from evals.rag.__main__ import collect

    _ingest_help_docs(rag_db_url)
    queries = [item for item in load_queries() if item.split == "dev" and item.relevant][:2]
    scored = collect(
        queries, db_url=rag_db_url, encoder=FakeEncoder(), rank_depth=RANK_DEPTH, mode="hybrid"
    )
    assert len(scored) == 2
    assert all(len(item.ranked) == RANK_DEPTH for item in scored)
    assert all(item.latency_ms >= 0 for item in scored)


# ---- 对比报告与 T5 对比门禁：纯计算 ----


def _query(
    qid: str,
    text: str,
    relevant: Sequence[str] = (),
    tags: Sequence[str] = ("direct",),
    split: str = "dev",
    note: str | None = None,
) -> RetrievalQuery:
    return RetrievalQuery(
        id=qid, query=text, relevant=list(relevant), tags=list(tags), split=split, note=note
    )


def _scored(query: RetrievalQuery, ranked: Sequence[str], top1: float) -> ScoredQuery:
    return ScoredQuery(query=query, ranked=tuple(ranked), top1=top1, latency_ms=1.0)


def _good_split(split: str, prefix: int) -> list[ScoredQuery]:
    """全部答案排第一 + 2 条拒答类问题（top1 低于标定阈值）：R@5 = 1.0、MRR = 1.0、拒答拦截 100%。"""
    scored = [
        _scored(
            _query(f"rq-{prefix + index:03d}", f"{split} 问题 {index}", ["a#one"], split=split),
            ["a#one", "b#two"],
            0.9,
        )
        for index in range(5)
    ]
    scored.extend(
        _scored(
            _query(
                f"rq-{prefix + 90 + index:03d}",
                f"{split} 拒答问题 {index}",
                tags=("unanswerable",),
                split=split,
                note="文档里没有",
            ),
            ["x#other"],
            0.1,
        )
        for index in range(2)
    )
    return scored


def _regressed_dev_split() -> list[ScoredQuery]:
    """开发集 2/5 的答案被排到第 6 名之外（top1 也低于标定阈值）：R@5 和 MRR 都掉 0.4。"""
    scored = _good_split("dev", 1)
    for index in (0, 1):
        scored[index] = _scored(
            _query(f"rq-{index + 1:03d}", f"dev 问题 {index}", ["a#one"]),
            ["x#other", "y#why", "z#zed", "w#ww", "v#vv", "a#one"],
            0.2,
        )
    return scored


def _report(mode: str, dev_scored: list[ScoredQuery], holdout_scored: list[ScoredQuery]):
    return build_report(
        chunks=BASELINE_HELP_CHUNKS,
        chunks_in_db=BASELINE_HELP_CHUNKS,
        model="fake-encoder",
        dim=1024,
        model_load_s=None,
        dev_scored=dev_scored,
        holdout_scored=holdout_scored,
        eval_s=1.0,
        config_min_score=0.5,
        mode=mode,
    )


def _passing_pair():
    vector = _report("vector", _good_split("dev", 1), _good_split("holdout", 101))
    hybrid = _report("hybrid", _good_split("dev", 1), _good_split("holdout", 101))
    return vector, hybrid


def test_collect_top1_is_max_cosine_score(monkeypatch):
    """hybrid 的 RRF 顺序下 hits[0] 不一定是最高余弦：评测采集的 top1 必须取 max(score)。"""
    import evals.rag.__main__ as eval_module
    from app.rag.search import SearchHit

    hits = [
        SearchHit(id="a#one", title="标题", body="正文", score=0.5),
        SearchHit(id="b#two", title="标题", body="正文", score=0.9),
        SearchHit(id="c#three", title="标题", body="正文", score=0.2),
    ]
    queries = [_query("rq-001", "问题", ["a#one"])]
    monkeypatch.setattr(eval_module, "search", lambda *args, **kwargs: hits)
    scored = eval_module.collect(
        queries, db_url="postgresql://unused", encoder=FakeEncoder(), rank_depth=3, mode="hybrid"
    )
    assert scored[0].ranked == ("a#one", "b#two", "c#three")  # 排名顺序照旧（RRF 顺序）
    assert scored[0].top1 == pytest.approx(0.9)  # 但 top1 是最高余弦，不是 hits[0].score

    monkeypatch.setattr(eval_module, "search", lambda *args, **kwargs: [])
    empty = eval_module.collect(
        queries, db_url="postgresql://unused", encoder=FakeEncoder(), rank_depth=3, mode="hybrid"
    )
    assert empty[0].top1 == float("-inf")


def test_compare_modes_passes_when_hybrid_matches_vector():
    vector, hybrid = _passing_pair()
    comparison = compare_modes(vector, hybrid)
    assert comparison.passed is True
    assert comparison.failures == ()
    assert comparison.dev_recall_at_5_delta == pytest.approx(0.0)
    assert comparison.dev_mrr_at_10_delta == pytest.approx(0.0)
    assert comparison.hybrid_direction_consistent is True


def test_compare_modes_requires_vector_and_hybrid_reports():
    vector, hybrid = _passing_pair()
    with pytest.raises(ValueError, match="纯向量报告"):
        compare_modes(hybrid, vector)


def test_compare_modes_detects_dev_regression():
    """混合模式开发集 R@5 / MRR 掉超过 1 个百分点：T5 对比门禁失败（exit 1 由 CLI 转）。"""
    vector = _report("vector", _good_split("dev", 1), _good_split("holdout", 101))
    hybrid = _report("hybrid", _regressed_dev_split(), _good_split("holdout", 101))
    comparison = compare_modes(vector, hybrid)
    assert comparison.passed is False
    assert comparison.dev_recall_at_5_delta == pytest.approx(-0.4)
    assert comparison.dev_mrr_at_10_delta == pytest.approx(-1 / 3)
    assert any("R@5" in failure for failure in comparison.failures)
    assert any("MRR" in failure for failure in comparison.failures)
    assert all(">=" in failure or "不低" in failure for failure in comparison.failures)


def test_compare_modes_detects_holdout_direction_regression():
    """混合模式留出集方向不一致（留出集比开发集掉超过 2 个百分点）：对比门禁失败。"""
    vector = _report("vector", _good_split("dev", 1), _good_split("holdout", 101))
    bad_holdout = _good_split("holdout", 101)
    for index in (0, 1):
        bad_holdout[index] = _scored(
            _query(f"rq-{101 + index:03d}", f"holdout 问题 {index}", ["a#one"], split="holdout"),
            ["x#other", "y#why", "z#zed", "w#ww", "v#vv", "a#one"],
            0.2,
        )
    hybrid = _report("hybrid", _good_split("dev", 1), bad_holdout)
    comparison = compare_modes(vector, hybrid)
    assert comparison.passed is False
    assert comparison.dev_recall_at_5_delta == pytest.approx(0.0)  # 开发集没退化
    assert comparison.hybrid_direction_consistent is False
    assert any("留出集方向不一致" in failure for failure in comparison.failures)


def test_render_comparison_and_json():
    vector, hybrid = _passing_pair()
    comparison = compare_modes(vector, hybrid)
    text = render_comparison(vector, hybrid, comparison)
    assert "# RAG 混合检索对比评测" in text
    assert "## 纯向量模式" in text and "## 混合模式" in text
    assert "## 两种模式对比（T5 门禁）" in text
    assert f"k={RRF_K}" in text and str(HYBRID_CANDIDATE_DEPTH) in text
    assert "T5 门禁：**通过**" in text
    # 门禁文案用「个百分点」而不是「1%」（0.01 是绝对差：R@5 的 1 个百分点、MRR 的 0.01 绝对值）
    assert "不低 1 个百分点" in text
    assert "下降不超过 1 个百分点" in text
    assert "1pp" not in text
    assert "查询 p50 / p95 ms（开发集）" in text  # 延迟口径写进报告

    data = comparison_to_json(vector, hybrid, comparison)
    json.dumps(data, ensure_ascii=False)  # 必须能序列化成 JSON（--out 用）
    assert data["comparison_gate"]["passed"] is True
    assert data["comparison_gate"]["max_regression"] == HYBRID_MAX_REGRESSION
    assert data["hybrid_config"] == {
        "rrf_k": RRF_K,
        "candidate_depth": HYBRID_CANDIDATE_DEPTH,
        "dense_weight": HYBRID_WEIGHTS[0],
        "bm25_weight": HYBRID_WEIGHTS[1],
    }
    assert data["modes"]["vector"]["mode"] == "vector"
    assert data["modes"]["hybrid"]["mode"] == "hybrid"
    assert data["modes"]["hybrid"]["dev"]["recall"]["@5"] == pytest.approx(1.0)


def test_render_comparison_reports_failures():
    vector = _report("vector", _good_split("dev", 1), _good_split("holdout", 101))
    hybrid = _report("hybrid", _regressed_dev_split(), _good_split("holdout", 101))
    comparison = compare_modes(vector, hybrid)
    text = render_comparison(vector, hybrid, comparison)
    assert "T5 门禁：**未通过**" in text
    assert "## T5 门禁未通过原因" in text
    data = comparison_to_json(vector, hybrid, comparison)
    assert data["comparison_gate"]["passed"] is False
    assert data["comparison_gate"]["failures"]


# ---- 评测 CLI：--mode both 的编排、报告与门禁退出码（不用真实库与模型） ----


def _install_fake_eval(monkeypatch, *, regress_hybrid: bool = False) -> dict:
    """把 CLI 的模型/库/采集都换成 fake，只测编排与报告：模型加载次数、两种模式各跑两批。"""
    import evals.rag.__main__ as eval_module

    state: dict = {"modes": [], "encoder_loads": 0}

    def fake_collect(queries, *, db_url, encoder, rank_depth, mode="vector"):
        state["modes"].append(mode)
        results = []
        for item in queries:
            if item.relevant:
                ranked = list(item.relevant) + ["zzz#filler"] * rank_depth
                if regress_hybrid and mode == "hybrid" and item.split == "dev":
                    ranked = ["zzz#filler"] * rank_depth + list(item.relevant)
                results.append(
                    ScoredQuery(
                        query=item,
                        ranked=tuple(ranked[:rank_depth]),
                        top1=0.9,
                        latency_ms=1.0,
                    )
                )
            else:
                results.append(
                    ScoredQuery(
                        query=item, ranked=("zzz#filler",) * rank_depth, top1=0.1, latency_ms=1.0
                    )
                )
        return results

    def fake_encoder(*args, **kwargs):
        state["encoder_loads"] += 1
        return FakeEncoder()

    monkeypatch.setattr(eval_module, "default_db_url", lambda: "postgresql://kurumi:kurumi@127.0.0.1:1/kurumi")
    monkeypatch.setattr(eval_module, "chunk_count", lambda db_url: len(load_chunks()))
    # 纯帮助文档库（没有新闻行）：help 评测不传 depth/exclude_prefix，fake_collect 的签名保持原样
    monkeypatch.setattr(eval_module, "news_chunk_ids", lambda db_url: set())
    monkeypatch.setattr(eval_module, "SentenceTransformerEncoder", fake_encoder)
    monkeypatch.setattr(eval_module, "collect", fake_collect)
    return state


def test_eval_cli_mode_both_writes_json_report(tmp_path, monkeypatch, capsys):
    state = _install_fake_eval(monkeypatch)
    import evals.rag.__main__ as eval_module

    out = tmp_path / "both.json"
    assert eval_module.main(["--db", "--mode", "both", "--out", str(out)]) == 0
    captured = capsys.readouterr()
    # 模型只加载一次（同一进程依次评两种模式）
    assert state["encoder_loads"] == 1
    assert state["modes"].count("vector") == 2  # 开发集 + 留出集
    assert state["modes"].count("hybrid") == 2
    assert "# RAG 混合检索对比评测" in captured.out
    assert "T5 门禁：**通过**" in captured.out
    assert "门禁通过" in captured.err and "1 个百分点" in captured.err

    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["comparison_gate"]["passed"] is True
    assert set(data["modes"]) == {"vector", "hybrid"}
    assert data["modes"]["vector"]["mode"] == "vector"
    assert data["modes"]["hybrid"]["mode"] == "hybrid"
    assert data["modes"]["hybrid"]["dev"]["recall"]["@5"] == pytest.approx(1.0)


def test_eval_cli_mode_both_writes_markdown_report(tmp_path, monkeypatch):
    _install_fake_eval(monkeypatch)
    import evals.rag.__main__ as eval_module

    out = tmp_path / "both.md"
    assert eval_module.main(["--db", "--mode", "both", "--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "# RAG 混合检索对比评测" in text
    assert "T5 门禁：**通过**" in text


def test_eval_cli_mode_both_exits_nonzero_on_regression(tmp_path, monkeypatch, capsys):
    _install_fake_eval(monkeypatch, regress_hybrid=True)
    import evals.rag.__main__ as eval_module

    assert eval_module.main(["--db", "--mode", "both", "--out", str(tmp_path / "both.json")]) == 1
    err = capsys.readouterr().err
    assert "门禁未通过" in err and "T5 对比" in err


def test_eval_cli_default_mode_is_vector_only(monkeypatch, capsys):
    """不传 --mode：仍是纯向量（T4/D8 口径），不会额外跑混合模式。"""
    state = _install_fake_eval(monkeypatch)
    import evals.rag.__main__ as eval_module

    assert eval_module.main(["--db"]) == 0
    captured = capsys.readouterr()
    assert state["modes"] == ["vector", "vector"]
    assert "# RAG 检索评测（真实向量索引）" in captured.out
    assert "# RAG 混合检索对比评测" not in captured.out
