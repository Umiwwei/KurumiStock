from pathlib import Path

import pytest
from pydantic import ValidationError

from evals import retrieval
from evals.retrieval import RetrievalQuery


@pytest.fixture(scope="module")
def chunks():
    return retrieval.load_chunks()


@pytest.fixture(scope="module")
def queries():
    return retrieval.load_queries()


def test_repository_query_set_passes_lint(queries, chunks):
    errors = retrieval.lint(queries, chunks)
    assert not errors, errors


def test_help_docs_are_chunked_by_section_comments(chunks):
    chunk = chunks["trading#market-order-failed"]
    assert chunk.doc_title == "交易：市价单与限价单"
    assert chunk.title == "市价单为什么失败？"
    assert "暂无行情" in chunk.text
    assert chunk.context.startswith("交易：市价单与限价单 > 市价单为什么失败？\n")
    assert not any(c.startswith("README#") for c in chunks)
    # 节正文里不能混进下一节的注释或标题
    assert all("<!-- section:" not in c.text and "\n## " not in c.text for c in chunks.values())


def test_load_chunks_rejects_section_without_heading(tmp_path: Path):
    (tmp_path / "x.md").write_text("# 标题\n\n<!-- section: a -->\n正文没有标题\n", encoding="utf-8")
    with pytest.raises(ValueError, match="## 标题"):
        retrieval.load_chunks(tmp_path)


def test_load_chunks_rejects_duplicate_section_ids(tmp_path: Path):
    body = "# 标题\n\n<!-- section: a -->\n## 问题一\n答\n\n<!-- section: a -->\n## 问题二\n答\n"
    (tmp_path / "x.md").write_text(body, encoding="utf-8")
    with pytest.raises(ValueError, match="重复"):
        retrieval.load_chunks(tmp_path)


def test_load_chunks_rejects_file_without_sections(tmp_path: Path):
    (tmp_path / "x.md").write_text("# 标题\n\n## 问题\n答\n", encoding="utf-8")
    with pytest.raises(ValueError, match="section"):
        retrieval.load_chunks(tmp_path)


def test_load_chunks_accepts_crlf(tmp_path: Path):
    (tmp_path / "x.md").write_bytes("# 标题\r\n\r\n<!-- section: a -->\r\n## 问题\r\n答\r\n".encode())
    assert retrieval.load_chunks(tmp_path)["x#a"].text == "答"


def test_load_queries_requires_top_level_list(tmp_path: Path):
    f = tmp_path / "queries.yaml"
    f.write_text("id: rq-001\nquery: 怎么撤单\n", encoding="utf-8")
    with pytest.raises(ValueError, match="顶层必须是列表"):
        retrieval.load_queries(f)


def _q(**kw) -> dict:
    return {"id": "rq-999", "query": "怎么撤单", "relevant": ["trading#cancel-order"], "tags": ["direct"]} | kw


# 模型校验器里自己写的规则：按我们自己的报错文案匹配
@pytest.mark.parametrize("bad, message", [
    (_q(tags=["unanswerable"], note="x"), "unanswerable 和 relevant 为空"),   # 拒答却有应命中的块
    (_q(relevant=[], tags=["direct"]), "unanswerable 和 relevant 为空"),      # 没有块却没标拒答
    (_q(tags=["multi_hop"]), "multi_hop 至少要有 2 个"),                      # 多跳只有一个块
    (_q(relevant=[], tags=["unanswerable"]), "note 里写明"),                  # 拒答没写理由
    (_q(relevant=["trading/cancel-order"]), "块 ID 格式不对"),
    (_q(tags=["typo", "typo"]), "tags 重复"),
])
def test_query_schema_rejects_inconsistent_entries(bad, message):
    with pytest.raises(ValidationError, match=message):
        RetrievalQuery.model_validate(bad)


# 字段级错误：按 Pydantic 结构化的 loc / type 断言，不依赖报错文案
@pytest.mark.parametrize("bad, loc, error_type", [
    (_q(tags=["slang"]), ("tags", 0), "literal_error"),
    (_q(relevent=["trading#cancel-order"]), ("relevent",), "extra_forbidden"),   # 字段拼错
    (_q(id="q-1"), ("id",), "string_pattern_mismatch"),
])
def test_query_schema_rejects_bad_fields(bad, loc, error_type):
    with pytest.raises(ValidationError) as exc:
        RetrievalQuery.model_validate(bad)
    assert [(e["loc"], e["type"]) for e in exc.value.errors()] == [(loc, error_type)]


def test_injection_without_legit_question_may_have_no_relevant_chunk():
    RetrievalQuery.model_validate(_q(relevant=[], tags=["injection", "unanswerable"]))


def test_lint_reports_unknown_chunks_duplicates_and_coverage(queries, chunks):
    extra = RetrievalQuery.model_validate(_q(id=queries[0].id, relevant=["trading#no-such-section"]))
    errors = retrieval.lint([*queries, extra], chunks)
    assert any("id 重复" in e for e in errors)
    assert any("trading#no-such-section" in e for e in errors)

    errors = retrieval.lint(queries[:10], chunks)
    assert any("至少 150 条" in e for e in errors)
    assert any("没有任何问题命中" in e for e in errors)
    assert any("injection 类问题" in e for e in errors)


def test_metrics():
    ranked = ["a#1", "b#2", "c#3"]
    assert retrieval.recall_at_k(ranked, ["b#2", "z#9"], 2) == 0.5
    assert retrieval.recall_at_k(ranked, ["b#2", "c#3"], 3) == 1.0
    assert retrieval.reciprocal_rank(ranked, ["c#3", "b#2"]) == 0.5
    assert retrieval.reciprocal_rank(ranked, ["z#9"]) == 0.0
    with pytest.raises(ValueError):
        retrieval.recall_at_k(ranked, [], 5)
    with pytest.raises(ValueError, match="k"):
        retrieval.recall_at_k(ranked, ["a#1"], 0)
