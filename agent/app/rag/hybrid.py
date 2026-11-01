"""混合检索的融合层：BM25 排名 + Reciprocal Rank Fusion（docs/agent/p2-rag-plan.md §5 T5、D8）。

分工：

- ``bm25_rank``：对「块 ID, 文本」语料跑 BM25，返回词法上有命中的前 ``depth`` 个块 ID；
- ``rrf_fuse``：把多路排名融合成一个顺序（RRF 分数 = Σ 1/(k + rank)，rank 从 1 开始）。

约束：

- 纯函数、无 IO、无数据库与模型依赖：融合数学和 BM25 口径都能脱离真实索引单测
  （``agent/tests/test_rag_hybrid.py``）；
- 相关性分数不在这里产生。最终 ``SearchHit.score`` 仍是余弦相似度（BM25 独有候选由
  ``app/rag/search.py`` 补算余弦），RRF 只决定候选顺序，所以 ``min_score`` 的阈值语义与纯向量
  模式完全一致；
- 线上路径（``app/rag/search.py`` 的 ``mode="hybrid"``）与评测（``python -m evals.rag --mode both``）
  都走这一份实现，避免两处各写一套融合规则。
"""

from __future__ import annotations

from collections.abc import Sequence

from app.rag.bm25 import BM25

# RRF 的平滑常数（标准取值 60，Cormack et al. 2009）：k 越大，两路名次差的影响越平缓
RRF_K = 60

# 混合检索时每一路的候选深度：融合前向量 HNSW 取 top-N、BM25 取 top-N，实际取 max(k, 该值)。
# 20 对 75 块的帮助文档约是 1/4 语料：足够让「向量排不进前 20、但 BM25 排第一」的块进入融合，
# 又不会明显增加补算余弦的往返（BM25 独有候选按需一次查回余弦）。评测报告里记录同一个数字。
HYBRID_CANDIDATE_DEPTH = 20


def bm25_rank(query: str, corpus: Sequence[tuple[str, str]], *, depth: int) -> list[str]:
    """BM25 给语料打分，返回分数 > 0 的前 ``depth`` 个块 ID（分数降序，同分按块 ID）。

    ``corpus`` 是 ``[(块 ID, 文本), ...]``，文本用入库时的 ``body``（与向量编码同一段文本）。
    零分候选（问句和块没有任何共有 token）直接丢掉：放进 RRF 只会给无关块凭空加分。
    同分按块 ID 排序而不是依赖语料顺序，保证同一份数据每次跑出的候选顺序一致。
    """
    if depth < 1:
        raise ValueError("depth 必须大于 0")
    if not corpus:
        return []
    ids = [chunk_id for chunk_id, _ in corpus]
    bm25 = BM25()
    bm25.index([text for _, text in corpus])
    scores = bm25.search(query)
    matched = [index for index, score in enumerate(scores) if score > 0]
    matched.sort(key=lambda index: (-scores[index], ids[index]))
    return [ids[index] for index in matched[:depth]]


def rrf_fuse(
    ranked_lists: Sequence[Sequence[str]],
    k: int = RRF_K,
    *,
    limit: int | None = None,
) -> list[tuple[str, float]]:
    """RRF 融合多路排名，返回 ``[(块 ID, RRF 分数), ...]``（分数降序）。

    规则（都有单测）：

    - 分数 = Σ 1/(k + rank)，rank 从 1 开始；同一块在多路出现时分数累加、结果里只出现一次；
    - 同一个列表内重复的块只按第一次出现计，去重后再连续编号名次（正常候选列表不会有重复，防脏数据）；
    - 同分稳定排序：按块在输入里的首次出现顺序（路 1 的第 1 名先于路 2 的第 1 名）；
    - ``limit`` 只截断输出条数，不影响任何块的分数（融合后再截断）。
    """
    if k < 1:
        raise ValueError("RRF 的 k 必须大于 0")
    if limit is not None and limit < 1:
        raise ValueError("limit 必须大于 0")

    scores: dict[str, float] = {}
    first_seen: dict[str, int] = {}
    appearance = 0
    for ranked in ranked_lists:
        # 同一路里重复的块先去重再编号：正常候选列表不会有重复，防的是脏数据；
        # 去重后名次连续编号，避免「重复项占掉一个名次」让后面的块分数变小。
        unique = list(dict.fromkeys(ranked))
        for rank, chunk_id in enumerate(unique, start=1):
            if chunk_id not in first_seen:
                first_seen[chunk_id] = appearance
                appearance += 1
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)

    fused = sorted(scores.items(), key=lambda item: (-item[1], first_seen[item[0]]))
    return fused if limit is None else fused[:limit]
