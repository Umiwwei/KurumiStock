"""检索接口（app/rag/search.py）与真实索引评测指标（evals/rag/）。

不依赖模型下载：检索路径全部用确定性 FakeEncoder；真实模型只在验收时手动跑一次（见 p2-rag-plan §5 T4）。
数据库用例需要真实 PostgreSQL + pgvector：没有 EVAL_DB_URL 时跳过（沿用 conftest 的 eval_db 口径）。
为了不在 EVAL_DB_URL 指向的共享库里留数据，数据库用例在同一个实例里建临时库，用例之间清空 rag.chunk，
模块结束时删库（与 test_rag_ingest.py 同一套写法）。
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
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.config import MAX_TOP_K
from app.rag.ingest import ingest
from app.rag.migrate import migrate
from app.rag.search import SearchError, SearchHit, main, query_text, search
from evals.rag import (
    BASELINE_HELP_CHUNKS,
    DISABLE_MIN_SCORE,
    RANK_DEPTH,
    ScoredQuery,
    SplitMetrics,
    build_report,
    calibrate_threshold,
    direction_consistency,
    evaluate_split,
    gate_failures,
    percentile,
    rejection_stats,
    render_markdown,
    report_to_json,
)
from evals.retrieval import RetrievalQuery, load_chunks, load_queries

# 清掉外部 RAG_* 环境变量，避免开发者 shell 的配置干扰测试（与 test_rag_config.py 同一套）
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
    """确定性假编码器：同一文本永远得到同一个归一化向量（与 test_rag_ingest.py 同口径）。"""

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


def _scored(query: RetrievalQuery, ranked: Sequence[str], top1: float, latency_ms: float = 1.0) -> ScoredQuery:
    return ScoredQuery(query=query, ranked=tuple(ranked), top1=top1, latency_ms=latency_ms)


# ---- 数据库夹具：临时库 + 用例间清空 ----


@pytest.fixture(scope="module")
def rag_db_url(eval_db) -> Iterator[str]:
    """在 EVAL_DB_URL 的实例里建一个临时库并应用 RAG 迁移，模块结束删库。"""
    name = f"kurumi_rag_search_{uuid.uuid4().hex[:10]}"
    try:
        with psycopg.connect(eval_db.admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
    except psycopg.errors.InsufficientPrivilege:
        pytest.skip("EVAL_DB_URL 的账号没有 CREATEDB 权限，跳过检索的数据库用例")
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


def _ingest_help_docs(url: str) -> dict:
    """把帮助文档全部块用 FakeEncoder 入库，返回块字典（与真实入库同一路径；块数按 len(chunks) 推导）。"""
    chunks = load_chunks()
    stats = ingest(url, encoder=FakeEncoder(), batch_size=16)
    assert stats.encoded == len(chunks)
    return chunks


# ---- 检索接口：不需要数据库的用例 ----


def test_search_without_db_url_raises_clear_error(monkeypatch):
    """缺 RAG_DB_URL 时抛带操作指引的 SearchError，不加载模型、不连库。"""
    with pytest.raises(SearchError, match="RAG_DB_URL") as excinfo:
        search("怎么下市价单", encoder=FakeEncoder())
    message = str(excinfo.value)
    assert "python -m app.rag.migrate" in message and "python -m app.rag.ingest" in message


def test_search_rejects_invalid_k_and_min_score():
    with pytest.raises(ValueError, match="k 必须大于 0"):
        search("问题", k=0, encoder=FakeEncoder())
    with pytest.raises(ValueError, match="k 最多"):
        search("问题", k=MAX_TOP_K + 1, encoder=FakeEncoder())
    with pytest.raises(ValueError, match="min_score"):
        search("问题", min_score=2.0, encoder=FakeEncoder())


def test_search_connect_has_bounded_timeout(monkeypatch):
    """检索路径建连必须带超时，库不可用时不无限挂起（DeepSeek 审阅）。"""
    import app.rag.search as search_module

    captured: dict = {}

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, *args, **kwargs):
            class FakeResult:
                def fetchone(self):
                    return (None,)  # 没有 rag.chunk -> _check_schema 报可读错误

            return FakeResult()

    def fake_connect(url, **kwargs):
        captured.update(kwargs)
        return FakeConnection()

    monkeypatch.setenv("RAG_DB_URL", "postgresql://kurumi:kurumi@127.0.0.1:1/kurumi")
    monkeypatch.setattr(search_module.psycopg, "connect", fake_connect)
    monkeypatch.setattr(search_module, "register_vector", lambda conn: None)
    with pytest.raises(SearchError, match="rag.chunk 不存在"):
        search("问题", encoder=FakeEncoder())
    assert captured["connect_timeout"] == search_module.CONNECT_TIMEOUT_S


def test_search_rejects_invalid_corpus():
    with pytest.raises(ValueError, match="corpus"):
        search("问题", encoder=FakeEncoder(), corpus="forum")


def test_search_rejects_empty_query():
    with pytest.raises(SearchError, match="不能为空"):
        search("   ", encoder=FakeEncoder())


def test_search_hit_is_frozen_dataclass():
    hit = SearchHit(id="trading#market-order", title="交易与订单 > 市价单", body="正文", score=0.5)
    assert (hit.id, hit.title, hit.body, hit.score) == ("trading#market-order", "交易与订单 > 市价单", "正文", 0.5)
    with pytest.raises(AttributeError):
        hit.score = 0.6


SECRET_DSN = "postgresql://kurumi:super-secret-password@127.0.0.1:1/kurumi"


def test_search_wraps_db_error_without_leaking_password(monkeypatch):
    """库层异常收敛成 SearchError；消息里不能出现 RAG_DB_URL 的密码（DeepSeek 审阅，安全）。"""
    monkeypatch.setenv("RAG_DB_URL", SECRET_DSN)
    with pytest.raises(SearchError, match="检索失败") as excinfo:
        search("问题", encoder=FakeEncoder())
    message = str(excinfo.value)
    assert "super-secret-password" not in message
    assert "postgresql://kurumi:" not in message


def test_cli_db_error_exits_nonzero_without_leaking_dsn(monkeypatch, capsys):
    """指向不存在端口的库：退出非 0、stderr 可读且不含密码/完整连接串、没有 traceback。"""
    import app.rag.search as search_module

    monkeypatch.setenv("RAG_DB_URL", SECRET_DSN)
    monkeypatch.setattr(search_module, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())
    assert search_module.main(["问题"]) != 0
    err = capsys.readouterr().err
    assert "检索失败" in err
    assert "super-secret-password" not in err
    assert "postgresql://kurumi:" not in err
    assert "Traceback" not in err


def test_cli_without_db_url_exits_nonzero(monkeypatch, capsys):
    monkeypatch.delenv("RAG_DB_URL", raising=False)
    assert main(["怎么下市价单"]) == 2
    err = capsys.readouterr().err
    assert "错误" in err and "RAG_DB_URL" in err
    assert "Traceback" not in err


def test_cli_invalid_k_exits_before_loading_model(monkeypatch, capsys):
    monkeypatch.setenv("RAG_DB_URL", "postgresql://kurumi:kurumi@127.0.0.1:1/kurumi")
    assert main(["问题", "--k", "0"]) == 2
    err = capsys.readouterr().err
    assert "错误" in err and "k" in err
    assert "加载向量模型" not in err


def test_cli_encoder_oserror_exits_nonzero(monkeypatch, capsys):
    """模型目录不可读等 OSError：可读错误 + 退出码 1，不打印 traceback（DeepSeek 审阅）。"""
    import app.rag.search as search_module

    def broken_encoder(*args, **kwargs):
        raise OSError("模型目录不可读")

    monkeypatch.setenv("RAG_DB_URL", "postgresql://kurumi:kurumi@127.0.0.1:1/kurumi")
    monkeypatch.setattr(search_module, "SentenceTransformerEncoder", broken_encoder)
    assert search_module.main(["问题"]) == 1
    err = capsys.readouterr().err
    assert "加载向量模型失败" in err and "Traceback" not in err


def test_eval_cli_invalid_rag_config_exits_2(monkeypatch, capsys):
    """RagSettings 校验失败（ValidationError）：可读错误 + 退出码 2，不加载模型（DeepSeek 审阅）。"""
    import evals.rag.__main__ as eval_module

    monkeypatch.setenv("RAG_TOP_K", "0")
    monkeypatch.setattr(eval_module, "default_db_url", lambda: "postgresql://kurumi:kurumi@127.0.0.1:1/kurumi")
    assert eval_module.main(["--db"]) == 2
    err = capsys.readouterr().err
    assert "RAG 配置无效" in err and "RAG_TOP_K" in err
    assert "Traceback" not in err


def test_eval_cli_requires_mrr_depth():
    """MRR@10 只保留前 10 名：--k < RANK_DEPTH 直接 parser.error（DeepSeek 审阅）。"""
    from evals.rag.__main__ import main as eval_main

    with pytest.raises(SystemExit) as excinfo:
        eval_main(["--db", "--k", str(RANK_DEPTH - 1)])
    assert excinfo.value.code == 2


def test_query_instruction_matches_compare_prompt():
    """检索指令与 ADR 0015 选型脚本 compare.py 的 query_prompt 逐字节一致（DeepSeek 审阅）。"""
    from app.rag import search as search_module
    from evals.retrieval.compare import MODELS

    assert search_module.QUERY_INSTRUCTION == MODELS["qwen3-0.6b"].query_prompt


def test_write_report_raises_oserror(tmp_path):
    """--out 写盘失败抛 OSError，由 CLI 转退出码 1（DeepSeek 审阅）。"""
    from evals.rag.__main__ import write_report

    dev_scored = [
        _scored(_query("rq-001", "问题一", ["a#one"]), ["a#one"], 0.9),
    ]
    holdout_scored = [
        _scored(_query("rq-101", "留出一", ["a#one"], split="holdout"), ["a#one"], 0.8),
    ]
    report = build_report(
        chunks=BASELINE_HELP_CHUNKS,
        chunks_in_db=BASELINE_HELP_CHUNKS,
        model="fake-encoder",
        dim=1024,
        model_load_s=None,
        dev_scored=dev_scored,
        holdout_scored=holdout_scored,
        eval_s=0.1,
    )
    with pytest.raises(OSError):
        write_report(tmp_path / "不存在目录" / "report.md", report)


def test_help_chunks_baseline_snapshot():
    """块数是拒答阈值的前提：帮助文档块数变化时必须重跑评测重新标定（DeepSeek 审阅）。"""
    chunks = load_chunks()
    assert len(chunks) == BASELINE_HELP_CHUNKS, (
        f"帮助文档块数变了（{len(chunks)} != 基线 {BASELINE_HELP_CHUNKS}），请重跑 "
        "python -m evals.rag --db 重新标定阈值并回填 RAG_MIN_SCORE_HELP"
    )


# ---- 评测指标：构造小数据集（不需要数据库） ----


def test_percentile_and_threshold_calibration():
    scores = [index / 100 for index in range(1, 21)]  # 0.01 … 0.20
    threshold = calibrate_threshold(scores)
    assert threshold == percentile(scores, 0.05)
    # 最近秩分位（与 compare.py 同口径）：阈值取 5% 分位附近，约 95% 的可回答问题 top1 高于它
    assert threshold == sorted(scores)[round(0.05 * (len(scores) - 1))]
    assert sum(score > threshold for score in scores) / len(scores) >= 0.90
    assert percentile([1.0], 0.95) == 1.0
    with pytest.raises(ValueError, match="空列表"):
        percentile([], 0.5)
    with pytest.raises(ValueError, match="分位点"):
        percentile([1.0], 1.5)
    with pytest.raises(ValueError, match="没有可回答问题"):
        calibrate_threshold([])


def test_evaluate_split_computes_recall_mrr_and_multi_hop():
    scored = [
        _scored(_query("rq-001", "直接问法", ["a#one"]), ["a#one", "b#two", "c#three"], 0.9),
        _scored(_query("rq-002", "换个问法", ["b#two"]), ["x#other", "b#two", "y#why"], 0.8),
        _scored(_query("rq-003", "多块相关", ["a#one", "c#three"]), ["a#one", "z#zed", "c#three"], 0.7),
        _scored(
            _query("rq-004", "多跳问题", ["a#one", "c#three"], tags=("direct", "multi_hop")),
            ["a#one", "z#zed", "c#three", "y#why", "w#ww"],
            0.6,
        ),
        _scored(_query("rq-005", "应该漏掉", ["d#four"]), ["x#other", "y#why", "z#zed", "w#ww", "v#vv"], 0.5),
    ]
    metrics = evaluate_split("开发集", scored)
    assert (metrics.queries, metrics.answerable, metrics.unanswerable) == (5, 5, 0)
    assert metrics.recall["@1"] == pytest.approx(0.4)
    assert metrics.recall["@3"] == pytest.approx(0.8)
    assert metrics.recall["@5"] == pytest.approx(0.8)
    assert metrics.mrr_at_10 == pytest.approx(0.7)
    assert metrics.multi_hop_full_at_5 == pytest.approx(1.0)
    # rq-004 同时带 direct 和 multi_hop：direct 5 条里 4 条命中，multi_hop 只有 1 条且命中
    assert metrics.by_tag_recall_at_5["direct"] == pytest.approx(0.8)
    assert metrics.by_tag_recall_at_5["multi_hop"] == pytest.approx(1.0)
    assert metrics.by_tag_counts == {"direct": 5, "multi_hop": 1}
    # 拒答阈值 = 可回答问题 top1 分数的 5% 分位；这组是 [0.5…0.9]，分位落在 0.5
    assert metrics.threshold == pytest.approx(0.5)
    assert metrics.rejection_rate is None
    assert metrics.misses_at_5 == ("rq-005",)
    assert metrics.latency_p50_ms > 0 and metrics.latency_p95_ms >= metrics.latency_p50_ms


def test_rejection_stats_and_holdout_uses_dev_threshold():
    threshold = 0.5
    rejected, rate = rejection_stats([0.4, 0.55, 0.3, 0.6], threshold)
    assert (rejected, rate) == (2, 0.5)
    with pytest.raises(ValueError, match="没有拒答类问题"):
        rejection_stats([], threshold)

    answerable = [_scored(_query("rq-101", "可回答问题", ["a#one"], split="holdout"), ["a#one"], 0.9)]
    unanswerable = [
        _scored(
            _query("rq-102", "没有答案一", tags=("unanswerable",), split="holdout", note="文档里没有"),
            ["x#other"],
            0.95,
        ),
        _scored(
            _query("rq-103", "没有答案二", tags=("unanswerable",), split="holdout", note="文档里没有"),
            ["x#other"],
            0.4,
        ),
    ]
    sample_in = evaluate_split("留出集", answerable + unanswerable)
    assert sample_in.threshold == pytest.approx(0.9)  # 无阈值参数时用本集合自身标定（样本内）
    assert sample_in.rejection_rate == pytest.approx(0.5)  # 只有 0.4 被拦下

    sample_out = evaluate_split("留出集", answerable + unanswerable, threshold=0.99)
    assert sample_out.threshold == pytest.approx(0.99)  # 显式阈值优先（开发集标定，样本外）
    assert sample_out.rejected == 2
    assert sample_out.rejection_rate == pytest.approx(1.0)


def test_gate_failures():
    answerable = [
        _scored(_query(f"rq-{index:03d}", f"可回答问题 {index}", ["a#one"]), ["a#one"], score)
        for index, score in enumerate([0.9, 0.8, 0.7, 0.6, 0.5], start=1)
    ]
    unanswerable = [
        _scored(
            _query(f"rq-{index:03d}", f"拒答问题 {index}", tags=("unanswerable",), note="文档里没有"),
            ["x#other"],
            score,
        )
        for index, score in enumerate([0.1, 0.2, 0.3, 0.4, 0.45], start=10)
    ]
    passing = evaluate_split("开发集", answerable + unanswerable)
    # 阈值 0.5，5 条拒答全部低于阈值；R@5 = 1.0、MRR = 1.0
    assert passing.rejection_rate == pytest.approx(1.0)
    assert gate_failures(passing) == []

    failing = evaluate_split(
        "开发集",
        [
            _scored(_query(f"rq-{index:03d}", f"排序错了 {index}", ["a#one"]), ["x#other", "y#why"], 0.2)
            for index in range(1, 6)
        ]
        + [
            _scored(
                _query(f"rq-{index:03d}", f"拒答问题 {index}", tags=("unanswerable",), note="文档里没有"),
                ["x#other"],
                0.9,
            )
            for index in range(10, 15)
        ],
    )
    failures = gate_failures(failing)
    assert len(failures) == 3
    assert any("R@5" in failure for failure in failures)
    assert any("MRR" in failure for failure in failures)
    assert any("拒答拦截" in failure for failure in failures)


def test_direction_consistency():
    def _rank1_queries(prefix: int, split: str) -> list[ScoredQuery]:
        return [
            _scored(
                _query(f"rq-{prefix + index:03d}", f"问题 {prefix + index}", ["a#one"], split=split),
                ["a#one", "b#two"],
                0.9,
            )
            for index in range(5)
        ]

    dev = evaluate_split("开发集", _rank1_queries(1, "dev"))
    holdout = evaluate_split("留出集", _rank1_queries(101, "holdout"), threshold=dev.threshold)
    consistent, notes = direction_consistency(dev, holdout)
    assert consistent is True
    assert any("R@5 方向一致" in note for note in notes)
    assert any("拒答拦截" in note and "没有拒答类问题" in note for note in notes)

    holdout_miss = _rank1_queries(101, "holdout")
    holdout_miss[0] = _scored(
        _query("rq-101", "问题 101", ["a#one"], split="holdout"), ["x#other", "y#why"], 0.5
    )
    holdout_metrics = evaluate_split("留出集", holdout_miss, threshold=dev.threshold)
    consistent, notes = direction_consistency(dev, holdout_metrics)
    assert consistent is False
    assert any("R@5 不一致" in note for note in notes)


def test_build_report_and_render():
    dev_scored = [
        _scored(_query(f"rq-{index:03d}", f"问题 {index}", ["a#one"]), ["a#one"], score)
        for index, score in enumerate([0.9, 0.8, 0.7, 0.6, 0.5], start=1)
    ] + [
        _scored(
            _query("rq-009", "拒答问题", tags=("unanswerable",), note="文档里没有"), ["x#other"], 0.1
        )
    ]
    holdout_scored = [
        _scored(_query(f"rq-{index:03d}", f"留出问题 {index}", ["a#one"], split="holdout"), ["a#one"], 0.8)
        for index in range(101, 106)
    ]
    report = build_report(
        chunks=BASELINE_HELP_CHUNKS,
        chunks_in_db=BASELINE_HELP_CHUNKS,
        model="fake-encoder",
        dim=1024,
        model_load_s=None,
        dev_scored=dev_scored,
        holdout_scored=holdout_scored,
        eval_s=1.5,
        config_min_score=0.5,
    )
    assert report.holdout.threshold == report.dev.threshold  # 留出集用开发集阈值（样本外）
    assert report.gate_failures == ()
    text = render_markdown(report)
    assert "# RAG 检索评测" in text
    assert "门禁：通过" in text
    assert "拒答阈值" in text and f"{report.dev.threshold:.4f}" in text
    assert "建议回填 `RAG_MIN_SCORE_HELP=" in text
    assert "与本次标定一致" in text  # config_min_score=0.5 等于标定阈值
    data = report_to_json(report)
    assert data["dev"]["recall"]["@5"] == pytest.approx(1.0)
    assert data["gate"]["passed"] is True
    assert data["direction"]["consistent"] is True
    json.dumps(data, ensure_ascii=False)  # 必须能序列化成 JSON（--out 用）


# ---- 检索接口：需要 PostgreSQL + pgvector 的用例（临时库） ----


def test_search_orders_by_cosine_similarity(rag_db_url, clean_chunks):
    chunks = _ingest_help_docs(rag_db_url)
    encoder = FakeEncoder()
    question = "市价单和限价单有什么区别，按什么价格成交"
    hits = search(question, k=5, min_score=DISABLE_MIN_SCORE, encoder=encoder, db_url=rag_db_url)
    assert len(hits) == 5

    query_vector = encoder._vector(query_text(question))

    def cosine(chunk_id: str) -> float:
        return sum(
            left * right
            for left, right in zip(query_vector, encoder._vector(chunks[chunk_id].context), strict=True)
        )

    expected = sorted(chunks, key=cosine, reverse=True)[:5]
    assert [hit.id for hit in hits] == expected
    assert hits[0].score == pytest.approx(cosine(expected[0]))
    assert hits[0].body == chunks[expected[0]].context
    assert hits[0].title == f"{chunks[expected[0]].doc_title} > {chunks[expected[0]].title}"
    assert all(hits[index].score >= hits[index + 1].score for index in range(len(hits) - 1))


def test_search_respects_k(rag_db_url, clean_chunks, monkeypatch):
    _ingest_help_docs(rag_db_url)
    encoder = FakeEncoder()
    question = "怎么充值"
    assert len(search(question, k=3, min_score=DISABLE_MIN_SCORE, encoder=encoder, db_url=rag_db_url)) == 3
    assert len(search(question, k=1, min_score=DISABLE_MIN_SCORE, encoder=encoder, db_url=rag_db_url)) == 1
    # 不传 k 时取 RagSettings.rag_top_k（RAG_TOP_K）
    monkeypatch.setenv("RAG_TOP_K", "2")
    assert len(search(question, min_score=DISABLE_MIN_SCORE, encoder=encoder, db_url=rag_db_url)) == 2


def test_search_min_score_filters(rag_db_url, clean_chunks, monkeypatch):
    _ingest_help_docs(rag_db_url)
    encoder = FakeEncoder()
    question = "管理员和普通用户有什么区别"
    hits = search(question, k=5, min_score=DISABLE_MIN_SCORE, encoder=encoder, db_url=rag_db_url)
    assert len(hits) == 5
    middle = (hits[0].score + hits[1].score) / 2
    filtered = search(question, k=5, min_score=middle, encoder=encoder, db_url=rag_db_url)
    assert [hit.id for hit in filtered] == [hits[0].id]
    # 阈值高到超过所有分数时返回空列表（触发拒答）
    assert search(question, k=5, min_score=1.0, encoder=encoder, db_url=rag_db_url) == []
    # 默认阈值取 RAG_MIN_SCORE_HELP
    monkeypatch.setenv("RAG_MIN_SCORE_HELP", "1.0")
    assert search(question, k=5, encoder=encoder, db_url=rag_db_url) == []


def test_search_corpus_selects_default_threshold(rag_db_url, clean_chunks, monkeypatch):
    """corpus=help/news 分别取 RAG_MIN_SCORE_HELP / RAG_MIN_SCORE_NEWS 作默认阈值（DeepSeek 审阅）。"""
    _ingest_help_docs(rag_db_url)
    encoder = FakeEncoder()
    question = "怎么充值"
    # 帮助文档阈值调到 1.0 -> 全部被拒；新闻阈值 -1 -> 不拒答，返回命中
    monkeypatch.setenv("RAG_MIN_SCORE_HELP", "1.0")
    monkeypatch.setenv("RAG_MIN_SCORE_NEWS", "-1")
    assert search(question, k=3, encoder=encoder, db_url=rag_db_url) == []
    assert search(question, k=3, encoder=encoder, db_url=rag_db_url, corpus="help") == []
    news_hits = search(question, k=3, encoder=encoder, db_url=rag_db_url, corpus="news")
    assert len(news_hits) == 3


def test_search_empty_table_returns_empty(rag_db_url, clean_chunks):
    hits = search("怎么下市价单", min_score=DISABLE_MIN_SCORE, encoder=FakeEncoder(), db_url=rag_db_url)
    assert hits == []


def test_search_cli_prints_hits(rag_db_url, clean_chunks, monkeypatch, capsys):
    import app.rag.search as search_module

    _ingest_help_docs(rag_db_url)
    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    monkeypatch.setattr(search_module, "SentenceTransformerEncoder", lambda *args, **kwargs: FakeEncoder())
    # 显式关掉阈值：FakeEncoder 的随机向量余弦远低于标定出的真实阈值
    assert search_module.main(["怎么充值", "--k", "2", "--min-score", "-1"]) == 0
    captured = capsys.readouterr()
    lines = captured.out.strip().splitlines()
    assert len(lines) == 2
    for line in lines:
        chunk_id, title, score = line.split("\t")
        assert "#" in chunk_id and title and float(score) <= 1.0
    assert "命中 2 条" in captured.err


# ---- 评测套件：真实索引上的一条龙（fake encoder） ----


def test_collect_and_report_on_real_index(rag_db_url, clean_chunks):
    from evals.rag.__main__ import collect

    _ingest_help_docs(rag_db_url)
    queries = load_queries()
    dev_queries = [item for item in queries if item.split == "dev" and item.relevant][:2]
    holdout_queries = [item for item in queries if item.split == "holdout" and item.relevant][:2]
    encoder = FakeEncoder()
    dev_scored = collect(dev_queries, db_url=rag_db_url, encoder=encoder, rank_depth=RANK_DEPTH)
    holdout_scored = collect(holdout_queries, db_url=rag_db_url, encoder=encoder, rank_depth=RANK_DEPTH)
    assert len(dev_scored) == 2 and len(dev_scored[0].ranked) == RANK_DEPTH
    assert all(item.latency_ms >= 0 for item in dev_scored + holdout_scored)

    report = build_report(
        chunks=len(load_chunks()),
        chunks_in_db=len(load_chunks()),
        model="fake-encoder",
        dim=1024,
        model_load_s=None,
        dev_scored=dev_scored,
        holdout_scored=holdout_scored,
        eval_s=0.1,
        config_min_score=0.535,
    )
    assert isinstance(report.dev, SplitMetrics)
    assert report.holdout.threshold == report.dev.threshold
    json.dumps(report_to_json(report), ensure_ascii=False)


def test_search_source_prefix_isolates_corpus_in_vector_and_hybrid(rag_db_url, clean_chunks):
    """source_prefix 在 SQL 侧过滤语料（T7 评测用）：向量与混合模式都只检索指定 source。"""
    from pgvector import Vector
    from pgvector.psycopg import register_vector

    _ingest_help_docs(rag_db_url)
    encoder = FakeEncoder()
    question = "怎么下市价单"
    # 插入一条与查询向量完全相同的新闻行（余弦 1.0）：不过滤时必然排第一
    vector = encoder.encode([query_text(question)])[0]
    with psycopg.connect(rag_db_url) as conn:
        register_vector(conn)
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values (%s, %s, %s, %s, %s)",
            ("news:1", "news:1", "新闻标题", "白酒 新闻 正文", Vector(vector)),
        )

    # 默认不隔离：新闻块可见（服务默认行为不变）
    assert search(question, k=1, min_score=-1, encoder=encoder, db_url=rag_db_url)[0].id == "news:1"

    # 帮助文档语料：向量与混合模式都看不到新闻块
    for mode in ("vector", "hybrid"):
        hits = search(
            question, k=10, min_score=-1, encoder=encoder, db_url=rag_db_url,
            mode=mode, source_prefix="docs/help/",
        )
        assert hits and all(not hit.id.startswith("news:") for hit in hits)

    # 新闻语料：混合模式下 BM25 语料也只含新闻行，不会把帮助文档块排进来
    news_hits = search(
        question, k=10, min_score=-1, encoder=encoder, db_url=rag_db_url,
        mode="hybrid", source_prefix="news:",
    )
    assert [hit.id for hit in news_hits] == ["news:1"]

    # 空 source_prefix 是参数错误（不能悄悄当成「全量」）
    with pytest.raises(ValueError, match="source_prefix"):
        search(question, encoder=encoder, db_url=rag_db_url, source_prefix="  ")


def test_chunk_count_only_counts_help_rows(rag_db_url, clean_chunks):
    """库内行数对照只统计 docs/help：新闻等其他语料行不算帮助文档覆盖度（DeepSeek 审阅）。"""
    from evals.rag.__main__ import chunk_count

    chunks = _ingest_help_docs(rag_db_url)
    zero_vector = "[" + ",".join(["0"] * 1024) + "]"
    with psycopg.connect(rag_db_url) as conn:
        conn.execute(
            "insert into rag.chunk (id, source, title, body, embedding) values "
            "(%s, %s, %s, %s, %s::vector)",
            ("news:probe", "news:probe", "新闻 > 探针", "新闻正文", zero_vector),
        )
    assert chunk_count(rag_db_url) == len(chunks)


def test_eval_cli_fails_when_db_row_count_mismatches(rag_db_url, clean_chunks, monkeypatch, capsys):
    """库内 docs/help 行数 != 帮助文档块数：评测直接门禁失败（exit 1），不再只警告后继续跑。"""
    from evals.rag.__main__ import main as eval_main

    monkeypatch.setenv("RAG_DB_URL", rag_db_url)
    assert eval_main(["--db"]) == 1
    err = capsys.readouterr().err
    assert "不一致" in err and "python -m app.rag.ingest" in err
