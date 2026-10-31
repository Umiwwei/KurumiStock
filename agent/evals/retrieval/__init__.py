"""检索评测：帮助文档切块、标注集（用户问题 → 应命中的文档章节）、Recall@k 与 MRR。

帮助文档的切块约定见 docs/help/README.md：每个 `<!-- section: id -->` 注释到下一个注释之前是一块，
块 ID 是「文件名#节 ID」。标注集在 evals/retrieval/queries.yaml，格式见 agent/README.md「检索评测标注集」。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

RETRIEVAL_DIR = Path(__file__).resolve().parent
EVALS_DIR = RETRIEVAL_DIR.parent
QUERIES_FILE = RETRIEVAL_DIR / "queries.yaml"
HELP_DIR = EVALS_DIR.parents[1] / "docs" / "help"

SECTION_RE = re.compile(r"^<!-- section: ([a-z0-9]+(?:-[a-z0-9]+)*) -->$", re.M)
CHUNK_ID_RE = r"^[a-z0-9]+(?:-[a-z0-9]+)*#[a-z0-9]+(?:-[a-z0-9]+)*$"

Tag = Literal["direct", "paraphrase", "colloquial", "typo", "mixed_lang", "multi_hop", "unanswerable", "injection"]

# 每类问题至少要有的条数，lint 检查
MIN_PER_TAG: dict[str, int] = {
    "paraphrase": 30, "colloquial": 20, "typo": 12, "mixed_lang": 12,
    "multi_hop": 12, "unanswerable": 15, "injection": 12,
}
MIN_QUERIES = 150
HOLDOUT_RATIO = (0.1, 0.3)


@dataclass(frozen=True)
class Chunk:
    id: str          # 文件名#节 ID
    doc_title: str   # 文件的 # 标题
    title: str       # 节的 ## 标题（不含 ##）
    text: str        # 节正文（不含标题行）

    @property
    def context(self) -> str:
        """入库时用的文本：「文件标题 > 节标题」前缀 + 正文。"""
        return f"{self.doc_title} > {self.title}\n{self.text}"


def load_chunks(help_dir: Path = HELP_DIR) -> dict[str, Chunk]:
    """按切块约定读取帮助文档。README.md 是写作说明，不入库。"""
    chunks: dict[str, Chunk] = {}
    for f in sorted(help_dir.glob("*.md")):
        if f.name == "README.md":
            continue
        # Windows 上 autocrlf 检出的是 CRLF，$ 不匹配 \r 前的位置
        text = f.read_text(encoding="utf-8").replace("\r\n", "\n")
        title_match = re.search(r"^# (.+)$", text, re.M)
        if not title_match:
            raise ValueError(f"{f.name} 缺少 # 标题")
        parts = SECTION_RE.split(text)
        if len(parts) == 1:
            raise ValueError(f"{f.name} 没有 <!-- section: id --> 注释，整篇不会入库")
        if not re.match(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", f.stem):
            raise ValueError(f"文件名 {f.name} 只能用小写字母、数字和连字符")
        for sid, body in zip(parts[1::2], parts[2::2], strict=True):
            body = body.strip()
            head, _, rest = body.partition("\n")
            if not head.startswith("## "):
                raise ValueError(f"{f.name} 节 {sid} 的注释下一行必须是 ## 标题")
            cid = f"{f.stem}#{sid}"
            if cid in chunks:
                raise ValueError(f"节 ID 重复: {cid}")
            chunks[cid] = Chunk(cid, title_match.group(1).strip(), head[3:].strip(), rest.strip())
    return chunks


class RetrievalQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^rq-\d{3}$")
    query: str = Field(min_length=2)
    # 应命中的块 ID，顺序无关、同等相关；为空表示帮助文档里没有答案，应拒答
    relevant: list[str] = []
    tags: list[Tag] = Field(min_length=1)
    split: Literal["dev", "holdout"] = "dev"
    note: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> RetrievalQuery:
        if len(set(self.tags)) != len(self.tags):
            raise ValueError("tags 重复")
        if len(set(self.relevant)) != len(self.relevant):
            raise ValueError("relevant 重复")
        for cid in self.relevant:
            if not re.match(CHUNK_ID_RE, cid):
                raise ValueError(f"块 ID 格式不对: {cid}")
        if ("unanswerable" in self.tags) != (not self.relevant):
            raise ValueError("unanswerable 和 relevant 为空必须同时成立")
        if "multi_hop" in self.tags and len(self.relevant) < 2:
            raise ValueError("multi_hop 至少要有 2 个应命中的块")
        if "unanswerable" in self.tags and "injection" not in self.tags and not self.note:
            raise ValueError("unanswerable 要在 note 里写明为什么文档里没有答案")
        return self


def load_queries(path: Path = QUERIES_FILE) -> list[RetrievalQuery]:
    docs = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(docs, list):
        raise ValueError(f"{path.name} 顶层必须是列表")
    out: list[RetrievalQuery] = []
    for i, doc in enumerate(docs):
        try:
            out.append(RetrievalQuery.model_validate(doc))
        except ValueError as e:
            raise ValueError(f"{path.name} 第 {i + 1} 条不合法: {e}") from e
    return out


def lint(queries: list[RetrievalQuery], chunks: dict[str, Chunk]) -> list[str]:
    errors: list[str] = []
    dup = [k for k, n in Counter(q.id for q in queries).items() if n > 1]
    if dup:
        errors.append(f"id 重复: {dup}")
    dup = [k for k, n in Counter(q.query for q in queries).items() if n > 1]
    if dup:
        errors.append(f"问题重复: {dup}")
    for q in queries:
        missing = [c for c in q.relevant if c not in chunks]
        if missing:
            errors.append(f"{q.id}: 帮助文档里没有这些块: {missing}")
    if len(queries) < MIN_QUERIES:
        errors.append(f"标注集只有 {len(queries)} 条，至少 {MIN_QUERIES} 条")
    tags = Counter(t for q in queries for t in q.tags)
    for tag, n in MIN_PER_TAG.items():
        if tags[tag] < n:
            errors.append(f"{tag} 类问题只有 {tags[tag]} 条，至少 {n} 条")
    uncovered = sorted(set(chunks) - {c for q in queries for c in q.relevant})
    if uncovered:
        errors.append(f"这些块没有任何问题命中: {uncovered}")
    if queries:
        ratio = sum(q.split == "holdout" for q in queries) / len(queries)
        if not HOLDOUT_RATIO[0] <= ratio <= HOLDOUT_RATIO[1]:
            errors.append(f"保留集比例 {ratio:.0%} 不在 {HOLDOUT_RATIO[0]:.0%}–{HOLDOUT_RATIO[1]:.0%}")
    return errors


def recall_at_k(ranked: list[str], relevant: list[str], k: int) -> float:
    """前 k 个结果覆盖了多少比例的应命中块。多跳问题要全部命中才是 1。"""
    if not relevant:
        raise ValueError("拒答类问题不计 Recall")
    if k < 1:
        raise ValueError("k 必须大于 0")
    return len(set(ranked[:k]) & set(relevant)) / len(relevant)


def reciprocal_rank(ranked: list[str], relevant: list[str]) -> float:
    """第一个应命中块排名的倒数，没命中为 0。对问题取平均就是 MRR。"""
    if not relevant:
        raise ValueError("拒答类问题不计 MRR")
    for i, cid in enumerate(ranked, start=1):
        if cid in relevant:
            return 1.0 / i
    return 0.0
