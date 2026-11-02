"""新闻检索评测的语料与标注集（P2 T7，plan §4.4、§5 T7、D4/D8）。

和帮助文档标注集（``evals/retrieval``）分开存放，理由：新闻语料是外部 RSS 数据（标题 + 摘要），
块结构、阈值、门禁口径都与帮助文档不同；两份 qrels 混在一起会让「新闻指标」和「帮助文档指标」
互相污染。两边的指标口径相同（R@1/3/5、MRR@10、拒答拦截，见 ``evals/rag/__init__.py``）。

- ``corpus.yaml``：24 条中文财经新闻 fixture（**评测 fixture，不是真实新闻**），字段见 ``NewsItem``；
- ``real/``：真实 RSS 快照（BBC Business + Hacker News 66 条）与 93 条标注，线上新闻阈值按它标定；
- ``queries.yaml``：≥50 条标注查询，``id`` 形如 ``nq-001``，``relevant`` 用 ``news:<corpus id>``；
  覆盖直问/同义改写/口语/时间相关/中英混用/拒答（拒答要写 ``note`` 说明为什么语料里没有答案），
  dev/holdout 按 10%–30% 留出，多跳可选；
- ``BASELINE_NEWS_CHUNKS``：语料条数基线。新闻入库只入库标题非空且有摘要的条目，语料条数变化时
  库内 ``source like 'news:%'`` 行数会跟着变，新闻拒答阈值需要重新标定（与帮助文档的 75 块同一口径）。

lint 与 ``evals/retrieval.lint`` 同风格：返回错误列表，空列表表示通过；``tests/test_rag_news.py``
与 ``python -m evals.rag --db --corpus news`` 都会用它兜住标注集质量。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.rag.news import NEWS_SOURCE_PREFIX, NewsItem, is_ingestable

NEWS_DIR = Path(__file__).resolve().parent
CORPUS_FILE = NEWS_DIR / "corpus.yaml"
QUERIES_FILE = NEWS_DIR / "queries.yaml"

# 语料条数基线：corpus.yaml 里 24 条（tests/test_rag_news.py 会断言两者一致）
BASELINE_NEWS_CHUNKS = 24

# 真实 RSS 快照（P2 上线收口）：real/corpus.yaml 是 BBC Business + Hacker News 的 66 条快照，real/queries.yaml
# 是对应的 93 条标注（中文问英文新闻为主，量跨语言检索；拒答含 8 条近似负例 hard_negative）；
# 新闻拒答阈值 RAG_MIN_SCORE_NEWS 按这份标定
REAL_DIR = NEWS_DIR / "real"
REAL_CORPUS_FILE = REAL_DIR / "corpus.yaml"
REAL_QUERIES_FILE = REAL_DIR / "queries.yaml"
BASELINE_REAL_NEWS_CHUNKS = 66

NewsSet = Literal["fixture", "real"]


@dataclass(frozen=True)
class NewsSetSpec:
    """一份新闻评测语料（python -m evals.rag --corpus news --news-set ...）：文件、条数基线、报告里的说明。"""

    corpus_file: Path
    queries_file: Path
    baseline_chunks: int
    label: str  # 报告「新闻语料」行里接在条数后面的说明（快照刷新时连同抓取日期一起改这里）


NEWS_SETS: dict[NewsSet, NewsSetSpec] = {
    "fixture": NewsSetSpec(
        CORPUS_FILE, QUERIES_FILE, BASELINE_NEWS_CHUNKS, " fixture 新闻（评测 fixture，不是真实新闻）"
    ),
    "real": NewsSetSpec(
        REAL_CORPUS_FILE,
        REAL_QUERIES_FILE,
        BASELINE_REAL_NEWS_CHUNKS,
        "真实 RSS 快照（BBC Business + Hacker News，2026-11-02 抓取）",
    ),
}
# 标注集下限（plan §4.4：新闻 qrels ≥50 条）
MIN_NEWS_QUERIES = 50
# 留出集比例（与 evals/retrieval 的 10%–30% 同口径）
NEWS_HOLDOUT_RATIO = (0.10, 0.30)
# 每类问题至少几条（拒答类要够算拦截率；其余六类保证标注覆盖，multi_hop 可选不设下限）
MIN_NEWS_PER_TAG: dict[str, int] = {
    "direct": 5,
    "paraphrase": 5,
    "colloquial": 3,
    "time_related": 3,
    "mixed_lang": 3,
    "unanswerable": 5,
}
# 块的 id/source 形如 news:<rss_articles.article_id>（也接受语料里的数字 id）
NEWS_CHUNK_ID_RE = r"^news:\d+$"

NewsTag = Literal[
    "direct", "paraphrase", "colloquial", "time_related", "mixed_lang", "multi_hop", "unanswerable", "hard_negative"
]


class NewsQuery(BaseModel):
    """一条新闻评测问题：问题 → 应命中的新闻块（``news:<id>``）；``relevant`` 为空表示应拒答。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^nq-\d{3}$")
    query: str = Field(min_length=2)
    relevant: list[str] = []
    tags: list[NewsTag] = Field(min_length=1)
    split: Literal["dev", "holdout"] = "dev"
    note: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> NewsQuery:
        import re

        if len(set(self.tags)) != len(self.tags):
            raise ValueError("tags 重复")
        if len(set(self.relevant)) != len(self.relevant):
            raise ValueError("relevant 重复")
        for cid in self.relevant:
            if not re.match(NEWS_CHUNK_ID_RE, cid):
                raise ValueError(f"新闻块 ID 格式不对（应为 news:<id>）: {cid}")
        if ("unanswerable" in self.tags) != (not self.relevant):
            raise ValueError("unanswerable 和 relevant 为空必须同时成立")
        if "multi_hop" in self.tags and len(self.relevant) < 2:
            raise ValueError("multi_hop 至少要有 2 条应命中的新闻")
        if "unanswerable" in self.tags and not self.note:
            raise ValueError("unanswerable 要在 note 里写明为什么新闻语料里没有答案")
        if "hard_negative" in self.tags and "unanswerable" not in self.tags:
            raise ValueError("hard_negative（近似负例）必须同时是 unanswerable")
        return self


def load_corpus(path: Path = CORPUS_FILE) -> list[NewsItem]:
    """读新闻语料 fixture；条目按 ``app/rag/news.py`` 的 NewsItem 校验（字段多/少都报错）。"""
    docs = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(docs, list):
        raise ValueError(f"{path.name} 顶层必须是列表")
    items: list[NewsItem] = []
    seen: set[int] = set()
    for i, doc in enumerate(docs):
        try:
            item = NewsItem.model_validate(doc)
        except ValueError as e:
            raise ValueError(f"{path.name} 第 {i + 1} 条不合法: {e}") from e
        if item.id in seen:
            raise ValueError(f"{path.name} 第 {i + 1} 条 id 重复: {item.id}")
        seen.add(item.id)
        items.append(item)
    return items


def load_queries(path: Path = QUERIES_FILE) -> list[NewsQuery]:
    docs = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(docs, list):
        raise ValueError(f"{path.name} 顶层必须是列表")
    out: list[NewsQuery] = []
    for i, doc in enumerate(docs):
        try:
            out.append(NewsQuery.model_validate(doc))
        except ValueError as e:
            raise ValueError(f"{path.name} 第 {i + 1} 条不合法: {e}") from e
    return out


def corpus_chunk_ids(corpus: list[NewsItem]) -> set[str]:
    """语料里的新闻块 ID 集合（``news:<id>``）。"""
    return {f"{NEWS_SOURCE_PREFIX}{item.id}" for item in corpus}


def lint(queries: list[NewsQuery], corpus: list[NewsItem]) -> list[str]:
    """新闻标注集 lint：≥50 条、覆盖全部语料、id/query 不重复、holdout 比例、拒答一致。"""
    errors: list[str] = []
    expected = corpus_chunk_ids(corpus)

    dup = [k for k, n in Counter(q.id for q in queries).items() if n > 1]
    if dup:
        errors.append(f"id 重复: {dup}")
    dup = [k for k, n in Counter(q.query for q in queries).items() if n > 1]
    if dup:
        errors.append(f"问题重复: {dup}")
    for q in queries:
        missing = [c for c in q.relevant if c not in expected]
        if missing:
            errors.append(f"{q.id}: 新闻语料里没有这些块: {missing}")

    if len(queries) < MIN_NEWS_QUERIES:
        errors.append(f"新闻标注集只有 {len(queries)} 条，至少 {MIN_NEWS_QUERIES} 条")

    tags = Counter(tag for q in queries for tag in q.tags)
    for tag, minimum in MIN_NEWS_PER_TAG.items():
        if tags[tag] < minimum:
            errors.append(f"{tag} 类问题只有 {tags[tag]} 条，至少 {minimum} 条")

    covered = {c for q in queries for c in q.relevant}
    uncovered = sorted(expected - covered)
    if uncovered:
        errors.append(f"这些新闻块没有任何问题命中: {uncovered}")

    skipped = [item.id for item in corpus if not is_ingestable(item)]
    if skipped:
        errors.append(
            f"这些语料条目缺标题或摘要、不会入库，评测会覆盖不到: {skipped}"
            "（fixture 语料必须全部可入库）"
        )

    if queries:
        ratio = sum(q.split == "holdout" for q in queries) / len(queries)
        if not NEWS_HOLDOUT_RATIO[0] <= ratio <= NEWS_HOLDOUT_RATIO[1]:
            errors.append(
                f"留出集比例 {ratio:.0%} 不在 {NEWS_HOLDOUT_RATIO[0]:.0%}–{NEWS_HOLDOUT_RATIO[1]:.0%}"
            )

    # unanswerable ⇔ relevant 为空、multi_hop 至少 2 条已经由 NewsQuery 模型校验；这里再兜一次
    for q in queries:
        if ("unanswerable" in q.tags) != (not q.relevant):
            errors.append(f"{q.id}: unanswerable 和 relevant 为空必须同时成立")
        if "multi_hop" in q.tags and len(q.relevant) < 2:
            errors.append(f"{q.id}: multi_hop 至少要有 2 条应命中的新闻")
        if "unanswerable" in q.tags and not q.note:
            errors.append(f"{q.id}: unanswerable 要在 note 里写明为什么新闻语料里没有答案")
    return errors
