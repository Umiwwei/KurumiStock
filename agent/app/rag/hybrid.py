"""混合检索的融合层：BM25 排名 + Reciprocal Rank Fusion（docs/agent/p2-rag-plan.md §5 T5、D8）。

分工：

- ``bm25_rank``：对「块 ID, 文本」语料跑 BM25，返回词法上有命中的前 ``depth`` 个块 ID；
- ``rrf_fuse``：把多路排名融合成一个顺序（RRF 分数 = Σ weight/(k + rank)，rank 从 1 开始）。

约束：

- 纯函数、无 IO、无数据库与模型依赖：融合数学和 BM25 口径都能脱离真实索引单测
  （``agent/tests/test_rag_hybrid.py``）；
- 相关性分数不在这里产生。最终 ``SearchHit.score`` 仍是余弦相似度（BM25 独有候选由
  ``app/rag/search.py`` 补算余弦），RRF 只决定候选顺序，所以 ``min_score`` 的阈值语义与纯向量
  模式完全一致；
- 线上路径（``app/rag/search.py`` 的 ``mode="hybrid"``）与评测（``python -m evals.rag --mode both``）
  都走这一份实现，避免两处各写一套融合规则。

性能边界（DeepSeek 审阅）：``bm25_rank`` 每次调用都会重新 tokenize 全部语料、建 BM25 索引，
而 ``app/rag/search.py`` 的 hybrid 路径每个请求都会全表扫描 ``rag.chunk`` 后调用它。当前只适合
小语料（帮助文档 75 块）；接入服务前需要缓存（按语料内容 hash 失效）或物化到单独表，
新闻语料（T7）前必须评估。现在 hybrid 未接服务启动流程、``RAG_ENABLED`` 默认关，所以暂不加缓存。
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from app.rag.bm25 import BM25

# RRF 的平滑常数（标准取值 60，Cormack et al. 2009）：k 越大，两路名次差的影响越平缓
RRF_K = 60

# 混合检索时每一路的候选深度：融合前向量 HNSW 取 top-N、BM25 取 top-N，实际取 max(k, 该值)。
# 20 对 75 块的帮助文档约是 1/4 语料，够给向量候选做 BM25 重排，也限制补算余弦的往返。
# 注意：**当前 2:1 权重下这个深度不具备「捞回向量漏召」的能力**——BM25 第 1 名的 RRF 分是
# 1/(60+1) ≈ 0.0164，向量第 20 名是 2/(60+20) = 0.025，所以「BM25 有命中、但不在向量候选深度内」
# 的块融合后排在所有向量候选之后，正常 k（≤20）内不会出现在最终结果里。补算余弦路径只在
# 等权/更高 BM25 权重，或 k 大到向量候选深度超过 ~62（2/(60+depth) < 1/61）时才真正参与输出。
# 评测报告里记录同一个数字。
HYBRID_CANDIDATE_DEPTH = 20

# 两路权重（向量 : BM25）。等权（1:1）在 T5 的 232 条真实索引标注集上会拉低开发集 R@5 / MRR：
# BM25 的中文二元组词法匹配很宽（开发集每条问题平均有 32/75 块打到正分，很多是「怎么」「什么」
# 这类弱重叠），等权时向量排第 6–20 名、BM25 排前几名的块会被抬进 top-5，把该在里面的向量命中挤出去。
# 权重在**开发集**上比较三档后定（k=60、两路候选深度 20，指标来自 python -m evals.rag --mode both）：
#   1:1 → 开发集 R@5 96.2%（-1.2pp）、MRR@10 0.892（-0.021），T5 对比门禁未通过；
#   2:1 → 开发集 R@5 96.5%（-0.9pp）、MRR@10 0.906（-0.008），门禁通过；
#         留出集 R@5 100.0%、MRR@10 0.940，方向一致（留出集只做方向确认）；
#   3:1 → 开发集 R@5 96.8%（-0.6pp）、MRR@10 0.897（-0.016），MRR 仍超 1pp 容差。
# 所以选 2:1：向量为主、BM25 作为补充信号（把与问句有词法重合的向量候选往前挪）。
# 注意：这个权重下「向量候选深度之外的 BM25 命中」排在所有向量候选之后，正常 k 内一般不会出现；
# 补算余弦的路径仍然保留（等权/更高 BM25 权重或阈值过滤时会用到）。
HYBRID_DENSE_WEIGHT = 2.0
HYBRID_BM25_WEIGHT = 1.0
# 顺序与 app/rag/search.py 传进来的排名列表一致：(向量, BM25)
HYBRID_WEIGHTS: tuple[float, float] = (HYBRID_DENSE_WEIGHT, HYBRID_BM25_WEIGHT)


def bm25_rank(query: str, corpus: Sequence[tuple[str, str]], *, depth: int) -> list[str]:
    """BM25 给语料打分，返回分数 > 0 的前 ``depth`` 个块 ID（分数降序，同分按块 ID）。

    ``corpus`` 是 ``[(块 ID, 文本), ...]``，文本用入库时的 ``body``（与向量编码同一段文本）。
    零分候选（问句和块没有任何共有 token）直接丢掉：放进 RRF 只会给无关块凭空加分，而零分候选
    内部的顺序本来也没有信息量。同分按块 ID 排序而不是依赖语料顺序，保证同一份数据每次跑出的
    候选顺序一致。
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


def _validate_weights(weights: Sequence[float], lists: int) -> list[float]:
    values = [float(weight) for weight in weights]
    if len(values) != lists:
        raise ValueError(f"weights 个数（{len(values)}）必须和排名路数（{lists}）一致")
    for value in values:
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"每路权重必须是大于 0 的有限数：{value!r}")
    return values


def rrf_fuse(
    ranked_lists: Sequence[Sequence[str]],
    k: int = RRF_K,
    *,
    weights: Sequence[float] | None = None,
    limit: int | None = None,
) -> list[tuple[str, float]]:
    """RRF 融合多路排名，返回 ``[(块 ID, RRF 分数), ...]``（分数降序）。

    规则（都有单测）：

    - 分数 = Σ weight/(k + rank)，rank 从 1 开始；同一块在多路出现时分数累加、结果里只出现一次；
    - ``weights`` 按路给权重（默认每路 1.0，即标准等权 RRF）；权重只放大名次分，不改变「同一路
      内名次越靠前分越高」的性质；
    - 同一个列表内重复的块只按第一次出现计，去重后再连续编号名次（正常候选列表不会有重复，防脏数据）；
    - 同分稳定排序：按块在输入里的首次出现顺序（路 1 的第 1 名先于路 2 的第 1 名）；
    - ``limit`` 只截断输出条数，不影响任何块的分数（融合后再截断）。
    """
    if k < 1:
        raise ValueError("RRF 的 k 必须大于 0")
    if limit is not None and limit < 1:
        raise ValueError("limit 必须大于 0")
    if weights is None:
        active_weights = [1.0] * len(ranked_lists)
    else:
        active_weights = _validate_weights(weights, len(ranked_lists))

    scores: dict[str, float] = {}
    first_seen: dict[str, int] = {}
    appearance = 0
    for weight, ranked in zip(active_weights, ranked_lists, strict=True):
        # 同一路里重复的块先去重再编号：正常候选列表不会有重复，防的是脏数据；
        # 去重后名次连续编号，避免「重复项占掉一个名次」让后面的块分数变小。
        unique = list(dict.fromkeys(ranked))
        for rank, chunk_id in enumerate(unique, start=1):
            if chunk_id not in first_seen:
                first_seen[chunk_id] = appearance
                appearance += 1
            scores[chunk_id] = scores.get(chunk_id, 0.0) + weight / (k + rank)

    fused = sorted(scores.items(), key=lambda item: (-item[1], first_seen[item[0]]))
    return fused if limit is None else fused[:limit]
