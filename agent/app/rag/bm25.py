"""BM25 词法检索：中文按字二元组、英文和数字按词（docs/agent/p2-rag-plan.md §5 T5 的「BM25 口径复用」）。

口径只有这一份实现，离线选型脚本 ``evals/retrieval/compare.py`` 与混合检索（``app/rag/hybrid.py``）
都从这里 import，保证「评测里的 BM25」和「线上混合检索里的 BM25」是同一套 token / IDF / 打分：

- token：``tokenize`` 与 ADR 0015 选型脚本原来的 ``_tokens`` 逐字节一致——中文连续段按字取二元组
  （单字保留一个字）、英文和数字连续段（含 ``+``，例如 ``T+1``）整段按一个词、统一小写；
- 打分：``k1=1.5, b=0.75`` 的标准 BM25，``idf = ln(1 + (n - df + 0.5) / (df + 0.5))``；
- 不依赖分词库、不依赖数据库与模型（纯标准库），所以能脱离真实索引单测，也能在离线脚本里直接跑。

``_tokens`` 是 ``tokenize`` 的历史别名：``compare._tokens`` 的现有测试与用法保持可用。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence

# 中文按字二元组，英文和数字（含 +，例如 T+1）按词；不依赖分词库，只当词法基线
_TOKEN_RE = re.compile(r"[一-鿿]+|[A-Za-z0-9+]+")

# BM25 的默认参数：与 ADR 0015 选型脚本一致，改这两个值会让离线基线与混合检索的数字不可比
DEFAULT_K1 = 1.5
DEFAULT_B = 0.75


def tokenize(text: str) -> list[str]:
    """中文按字的二元组，英文和数字按词，统一小写。不依赖分词库，只当词法基线。"""
    out: list[str] = []
    for run in _TOKEN_RE.findall(text.lower()):
        if run[0].isascii():
            out.append(run)
        else:
            out.extend(run[i:i + 2] for i in range(max(len(run) - 1, 1)))
    return out


# 历史名字：evals/retrieval/compare.py 与它的测试按 ``_tokens`` 引用（T5 之前就在用）
_tokens = tokenize


class BM25:
    """BM25 词法基线：给向量模型定一个下限，也是混合检索里的词法一路。

    ``index``/``search`` 的分工和 evals/retrieval/compare.py 原来一致：先对全部文档建索引，
    ``search`` 返回**按 index 顺序**每个文档的分数（不是排序结果），排序由调用方决定。
    """

    name = "bm25"

    def __init__(self, k1: float = DEFAULT_K1, b: float = DEFAULT_B):
        self.k1, self.b = k1, b

    def index(self, docs: Sequence[str]) -> None:
        self._docs = [Counter(tokenize(d)) for d in docs]
        self._lens = [sum(d.values()) for d in self._docs]
        # 空语料（混合检索扫到空表）时不能除零：_avg 置 0，没有 token 的文档也永远走不到除法
        self._avg = sum(self._lens) / len(self._lens) if self._lens else 0.0
        df = Counter(token for d in self._docs for token in d)
        n = len(docs)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str) -> list[float]:
        """返回每个文档的 BM25 分数，顺序和 ``index()`` 时一致（没有任何共现 token 时是 0.0）。"""
        terms = tokenize(query)
        scores = []
        for d, length in zip(self._docs, self._lens, strict=True):
            s = 0.0
            for t in terms:
                tf = d.get(t, 0)
                if tf:
                    s += self._idf[t] * tf * (self.k1 + 1) / (
                        tf + self.k1 * (1 - self.b + self.b * length / self._avg)
                    )
            scores.append(s)
        return scores
