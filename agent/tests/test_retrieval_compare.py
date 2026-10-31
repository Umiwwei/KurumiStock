import pytest

from evals import retrieval
from evals.retrieval import compare


@pytest.fixture(scope="module")
def chunks():
    return retrieval.load_chunks()


@pytest.fixture(scope="module")
def queries():
    return retrieval.load_queries()


class Oracle(compare.Retriever):
    """直接按标注给满分：检查评测流程本身算得对。"""

    name = "oracle"

    def __init__(self, queries):
        self._relevant = {q.query: set(q.relevant) for q in queries}

    def index(self, docs):
        self._ids = list(retrieval.load_chunks())

    def search(self, query):
        relevant = self._relevant[query]
        # 拒答类给全 0 分，可回答的应命中块给 1，其余 0.5
        return [0.0 if not relevant else 1.0 if c in relevant else 0.5 for c in self._ids]


def test_oracle_scores_perfectly(chunks, queries):
    r = compare.evaluate(Oracle(queries), chunks, queries, "all")
    assert r.queries == len(queries)
    assert r.answerable == sum(bool(q.relevant) for q in queries)
    assert r.recall["@5"] == 1.0 and r.mrr_at_10 == 1.0 and r.multi_hop_full_recall_at_5 == 1.0
    assert r.unanswerable_rejected == 1.0
    assert r.misses_at_5 == []


def test_split_filter(chunks, queries):
    r = compare.evaluate(Oracle(queries), chunks, queries, "holdout")
    assert r.queries == sum(q.split == "holdout" for q in queries)


def test_tokens_use_chinese_bigrams_and_ascii_words():
    assert compare._tokens("限价单 Limit Order T+1") == ["限价", "价单", "limit", "order", "t+1"]
    assert compare._tokens("单") == ["单"]


def test_bm25_ranks_lexical_match_first():
    bm25 = compare.BM25()
    bm25.index(["怎么撤单 挂单列表", "初始资金 100 万", "论坛发帖"])
    scores = bm25.search("撤单")
    assert scores.index(max(scores)) == 0


def test_bm25_baseline_runs_on_repository_set(chunks, queries):
    r = compare.evaluate(compare.BM25(), chunks, queries, "dev")
    assert 0 < r.recall["@5"] <= 1 and 0 < r.mrr_at_10 <= 1
    assert "| bm25 |" in compare.markdown([r])


def test_unknown_model_is_rejected():
    with pytest.raises(SystemExit):
        compare.build("gpt-embedding")
