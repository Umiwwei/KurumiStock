"""真实索引检索指标、拒答阈值标定与纯向量/混合检索对比（docs/agent/p2-rag-plan.md §4.2、§5 T4/T5、D4/D8）。

和 ``evals/retrieval/compare.py`` 的区别：compare.py 是离线选型脚本（把块编码进内存、不接库），
这里评的是**真实向量索引**——每条查询都走 ``app.rag.search.search()``（编码 + pgvector 余弦 top-k），
所以数字就是线上检索路径的数字，用于 D8 门禁。

口径（与 ADR 0015 / compare.py 一致，便于直接对比）：

- 排名指标：Recall@1/3/5、MRR@10（只保留前 10 名，所以 ``reciprocal_rank`` 的平均是 MRR@10）、
  多跳问题前 5 名全中的比例、按问题类型的 Recall@5；
- 拒答阈值：可回答问题 top1 分数的 **5% 分位**（95% 的可回答问题 top1 高于它），
  拒答拦截率 = 拒答类问题中 top1 低于阈值的比例；开发集标定，留出集用开发集阈值算样本外；
- 延迟：单条查询从「编码问题」到「拿到 top-k」的墙钟 p50/p95（毫秒），包含新建数据库连接；
- 门禁（D8）：开发集 R@5 ≥ 96.0%、MRR@10 ≥ 0.90、拒答拦截 ≥ 80%；留出集只确认方向一致；
- 混合检索对比门禁（T5）：``mode="hybrid"``（BM25 + 向量 RRF，``app/rag/hybrid.py``）的开发集
  R@5、MRR@10 相对纯向量最多低 1 个百分点（``HYBRID_MAX_REGRESSION``），且两模式留出集方向一致。
  纯向量模式的 D8 绝对门禁保持原样，混合模式的 D8 表只作参考。

本模块只放纯计算（构造数据即可单测，不依赖模型与数据库）；连真实索引的 CLI 在 ``__main__.py``。
``app.rag.hybrid`` 只依赖标准库，这里 import 它的常量是为了在报告/JSON 里记录 RRF 与候选深度。
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Any, Literal

from app.rag.hybrid import HYBRID_CANDIDATE_DEPTH, HYBRID_WEIGHTS, RRF_K
from evals.rag.news import BASELINE_NEWS_CHUNKS, NEWS_SETS, NewsSet
from evals.retrieval import RetrievalQuery, recall_at_k, reciprocal_rank

# 排名指标取这几档；评测时查询深度（RANK_DEPTH）要 >= max(KS) 且 >= 10（MRR@10）
KS = (1, 3, 5)
RANK_DEPTH = 10
# 帮助文档基线块数（docs/help 当前 78 块）。ADR 0015 的标定与门禁基于 75 块；P3 T4 加了 3 节长期记忆，
# 重新标定的阈值仍是 0.5287（和 75 块时相同），配置默认值不变。块数变化时拒答阈值
# 需要重新标定：报告、评测 CLI 与测试都用这个常量对照（不再散落硬编码块数）。
BASELINE_HELP_CHUNKS = 78
# 拒答阈值保留 95% 的可回答问题 → 取 top1 分数的 5% 分位（D4 / ADR 0015）
KEEP_ANSWERABLE = 0.95
# 评测要原始排名：显式关掉阈值过滤（余弦相似度下限就是 -1）
DISABLE_MIN_SCORE = -1.0
# D8 门禁（开发集）
GATE_RECALL_AT_5 = 0.96
GATE_MRR = 0.90
GATE_REJECT = 0.80
# 留出集与开发集相差在 2 个百分点以内算方向一致（ADR 0015 里「方向一致」不看幅度、只看方向）
DIRECTION_TOLERANCE = 0.02
# T5 对比门禁：混合模式开发集 R@5 / MRR@10 相对纯向量最多允许低 0.01。这是**绝对差**：
# R@5 上 0.01 = 1 个百分点，MRR@10 上 0.01 就是绝对差 0.01（不是相对 1%）；文案统一写「1 个百分点」。
HYBRID_MAX_REGRESSION = 0.01

# 检索模式（与 app/rag/search.py 的 mode 参数一致）：vector=纯向量（T4/D8 口径），hybrid=BM25+向量 RRF
RetrievalMode = Literal["vector", "hybrid"]
MODE_LABELS: dict[str, str] = {"vector": "纯向量", "hybrid": "混合（BM25 + 向量 RRF）"}

# 语料（T7 新增新闻）：帮助文档（docs/help，默认）与新闻（evals/rag/news/ 的 fixture）。
# 两份语料分开标定拒答阈值、分开评（plan §4.4），报告里的标签/配置字段按语料切换。
Corpus = Literal["help", "news"]
CORPUS_LABELS: dict[str, str] = {"help": "帮助文档", "news": "新闻"}
# 语料 → RagSettings 的拒答阈值字段名（报告里打印标定值/建议回填时用）
CORPUS_MIN_SCORE_FIELD: dict[str, str] = {
    "help": "rag_min_score_help",
    "news": "rag_min_score_news",
}
# 语料 → 对应的环境变量名（报告里的「建议回填 RAG_MIN_SCORE_*」）
CORPUS_MIN_SCORE_ENV: dict[str, str] = {
    "help": "RAG_MIN_SCORE_HELP",
    "news": "RAG_MIN_SCORE_NEWS",
}


@dataclass(frozen=True)
class ScoredQuery:
    """一条查询的真实索引结果：前 k 名的块 ID、top1 分数、单条延迟。

    ``top1`` 是**本次返回结果里最高的余弦分数**（不是 ``hits[0].score``：hybrid 模式按 RRF 排序，
    第一条不一定是余弦最高的块），用于开发集标定拒答阈值与计算拒答拦截。
    """

    query: RetrievalQuery
    ranked: tuple[str, ...]
    top1: float
    latency_ms: float


@dataclass(frozen=True)
class SplitMetrics:
    """一个集合（开发集/留出集）的全部指标。"""

    split: str
    queries: int
    answerable: int
    unanswerable: int
    recall: dict[str, float]
    mrr_at_10: float
    multi_hop_full_at_5: float | None
    by_tag_recall_at_5: dict[str, float]
    by_tag_counts: dict[str, int]
    threshold: float | None
    rejected: int
    rejection_rate: float | None
    latency_p50_ms: float
    latency_p95_ms: float
    misses_at_5: tuple[str, ...]
    # 近似负例（tags 含 hard_negative）：语料里有相关内容、但问到的细节没有。检索层的余弦阈值本来就拦不住
    # （它们检索到的正是那篇相关资料），由模型在回答时说明「资料里没有」，所以不计入 unanswerable / 拒答门禁，
    # 只单独报告被阈值拦下的条数作参考（维护者 2026-11-02 定的口径）
    hard_negatives: int = 0
    hard_negative_rejected: int = 0


HARD_NEGATIVE_TAG = "hard_negative"


@dataclass(frozen=True)
class Report:
    """一次真实索引评测的完整报告（markdown 与 JSON 都从它生成）。"""

    chunks: int
    chunks_in_db: int
    model: str
    dim: int
    model_load_s: float | None
    dev: SplitMetrics
    holdout: SplitMetrics
    direction_consistent: bool
    direction_notes: tuple[str, ...]
    gate_failures: tuple[str, ...]
    eval_s: float
    # 当前配置里该语料阈值的生效值（help → RAG_MIN_SCORE_HELP，news → RAG_MIN_SCORE_NEWS）
    config_min_score: float | None = None
    mode: str = "vector"  # 检索模式：vector=纯向量（T4/D8 口径），hybrid=BM25+向量 RRF（T5）
    corpus: str = "help"  # 语料：help=帮助文档（默认）；news=新闻（T7）
    news_set: NewsSet = "fixture"  # corpus=news 时：fixture=24 条评测 fixture；real=真实 RSS 快照（上线收口）


@dataclass(frozen=True)
class ModeComparison:
    """T5 对比门禁：混合模式相对纯向量的开发集指标变化 + 两模式留出集方向。"""

    dev_recall_at_5_delta: float  # 混合 − 纯向量（正数表示混合更好）
    dev_mrr_at_10_delta: float
    vector_direction_consistent: bool
    hybrid_direction_consistent: bool
    failures: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.failures


def percentile(values: list[float], p: float) -> float:
    """最近秩百分位，与 evals/retrieval/compare.py 的 ``_percentile`` 同一口径。"""
    if not values:
        raise ValueError("空列表没有分位数")
    if not 0.0 <= p <= 1.0:
        raise ValueError(f"分位点必须在 [0, 1]：{p}")
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(p * (len(ordered) - 1)))]


def calibrate_threshold(top1_scores: list[float]) -> float:
    """拒答阈值：可回答问题 top1 分数的 5% 分位（95% 的可回答问题不被误拒，D4）。"""
    if not top1_scores:
        raise ValueError("没有可回答问题的 top1 分数，无法标定拒答阈值")
    return percentile(top1_scores, 1 - KEEP_ANSWERABLE)


def rejection_stats(unanswerable_top1: list[float], threshold: float) -> tuple[int, float]:
    """拒答拦截：(被拦下的条数, 比例)，top1 严格低于阈值算拦下（D4）。"""
    if not unanswerable_top1:
        raise ValueError("没有拒答类问题，无法评估拒答拦截")
    rejected = sum(score < threshold for score in unanswerable_top1)
    return rejected, rejected / len(unanswerable_top1)


def evaluate_split(
    split: str, scored: list[ScoredQuery], *, threshold: float | None = None
) -> SplitMetrics:
    """算一个集合的排名/拒答/延迟指标。

    ``threshold`` 为 None 时用本集合可回答问题 top1 的 5% 分位标定（开发集，样本内）；
    评估留出集时传开发集标定出的阈值，得到样本外拒答效果（D4）。
    """
    if not scored:
        raise ValueError(f"{split} 集合没有查询结果")
    answerable = [item for item in scored if item.query.relevant]
    hard_negatives = [
        item for item in scored if not item.query.relevant and HARD_NEGATIVE_TAG in item.query.tags
    ]
    unanswerable = [
        item for item in scored if not item.query.relevant and HARD_NEGATIVE_TAG not in item.query.tags
    ]
    if not answerable:
        raise ValueError(f"{split} 集合没有可回答问题，无法计算 Recall / MRR")

    recall = {
        f"@{k}": statistics.fmean(
            recall_at_k(list(item.ranked), item.query.relevant, k) for item in answerable
        )
        for k in KS
    }
    mrr_at_10 = statistics.fmean(
        reciprocal_rank(list(item.ranked), item.query.relevant) for item in answerable
    )
    multi_hop = [item for item in answerable if "multi_hop" in item.query.tags]
    multi_hop_full = (
        statistics.fmean(
            recall_at_k(list(item.ranked), item.query.relevant, KS[-1]) == 1.0 for item in multi_hop
        )
        if multi_hop
        else None
    )
    tags = sorted({tag for item in answerable for tag in item.query.tags})
    by_tag = {
        tag: statistics.fmean(
            recall_at_k(list(item.ranked), item.query.relevant, KS[-1])
            for item in answerable
            if tag in item.query.tags
        )
        for tag in tags
    }
    by_tag_counts = {tag: sum(tag in item.query.tags for item in answerable) for tag in tags}

    chosen = threshold if threshold is not None else calibrate_threshold([item.top1 for item in answerable])
    rejected = 0
    rejection_rate: float | None = None
    if unanswerable:
        rejected, rejection_rate = rejection_stats([item.top1 for item in unanswerable], chosen)

    latencies = [item.latency_ms for item in scored]
    return SplitMetrics(
        split=split,
        queries=len(scored),
        answerable=len(answerable),
        unanswerable=len(unanswerable),
        recall=recall,
        mrr_at_10=mrr_at_10,
        multi_hop_full_at_5=multi_hop_full,
        by_tag_recall_at_5=by_tag,
        by_tag_counts=by_tag_counts,
        threshold=chosen,
        rejected=rejected,
        rejection_rate=rejection_rate,
        latency_p50_ms=percentile(latencies, 0.5),
        latency_p95_ms=percentile(latencies, 0.95),
        misses_at_5=tuple(
            item.query.id
            for item in answerable
            if not set(item.ranked[: KS[-1]]) & set(item.query.relevant)
        ),
        hard_negatives=len(hard_negatives),
        hard_negative_rejected=sum(item.top1 < chosen for item in hard_negatives),
    )


def gate_failures(dev: SplitMetrics) -> list[str]:
    """D8 门禁：只看开发集；留出集用于方向验证，不直接卡门禁。"""
    failures: list[str] = []
    recall_at_5 = dev.recall[f"@{KS[-1]}"]
    if recall_at_5 < GATE_RECALL_AT_5:
        failures.append(f"开发集 R@5 {recall_at_5:.1%} < 门禁 {GATE_RECALL_AT_5:.1%}")
    if dev.mrr_at_10 < GATE_MRR:
        failures.append(f"开发集 MRR@10 {dev.mrr_at_10:.3f} < 门禁 {GATE_MRR:.2f}")
    if dev.rejection_rate is None:
        failures.append("开发集没有拒答类问题，无法评估拒答拦截")
    elif dev.rejection_rate < GATE_REJECT:
        failures.append(f"开发集拒答拦截 {dev.rejection_rate:.1%} < 门禁 {GATE_REJECT:.1%}")
    return failures


def direction_consistency(dev: SplitMetrics, holdout: SplitMetrics) -> tuple[bool, tuple[str, ...]]:
    """留出集方向是否与开发集一致：R@5 / MRR@10 掉不超过 2 个百分点。

    拒答拦截在留出集上只有 3 条拒答样本（ADR 0015 已说明），只报告数字、不参与方向判定。
    """
    consistent = True
    notes: list[str] = []
    checks = (
        ("R@5", dev.recall[f"@{KS[-1]}"], holdout.recall[f"@{KS[-1]}"], True),
        ("MRR@10", dev.mrr_at_10, holdout.mrr_at_10, False),
    )
    for label, dev_value, holdout_value, is_percent in checks:
        delta = dev_value - holdout_value
        if delta > DIRECTION_TOLERANCE:
            consistent = False
            notes.append(
                f"{label} 不一致：留出集 {_fmt(holdout_value, is_percent)} 比开发集 "
                f"{_fmt(dev_value, is_percent)} 低 {_fmt(delta, is_percent)}（超过 {DIRECTION_TOLERANCE:.0%}）"
            )
        else:
            notes.append(
                f"{label} 方向一致：留出集 {_fmt(holdout_value, is_percent)}，开发集 {_fmt(dev_value, is_percent)}"
            )
    if holdout.rejection_rate is None:
        notes.append("拒答拦截：留出集没有拒答类问题，无法做样本外验证")
    else:
        notes.append(
            f"拒答拦截（样本外）：留出集 {holdout.rejection_rate:.1%}（{holdout.rejected}/{holdout.unanswerable}），"
            f"开发集 {dev.rejection_rate:.1%}；留出集拒答样本只有 {holdout.unanswerable} 条，只作方向参考"
            if dev.rejection_rate is not None
            else f"拒答拦截（样本外）：留出集 {holdout.rejection_rate:.1%}"
        )
    return consistent, tuple(notes)


def compare_modes(vector: Report, hybrid: Report) -> ModeComparison:
    """T5 对比门禁：混合模式不劣于纯向量 1 个百分点，且两模式留出集方向一致。

    - 开发集 R@5、MRR@10：``混合 - 纯向量 >= -HYBRID_MAX_REGRESSION``（0.01 容差；R@5 是 1 个
      百分点、MRR@10 是 0.01 绝对差），任何一项低超过 1 个百分点就失败；
    - 留出集方向：两模式都要求 ``direction_consistency`` 判定一致（沿用现有口径，留出集比开发集
      掉不超过 2 个百分点）；
    - 纯向量模式的 D8 绝对门禁不在这里重复卡（由 ``gate_failures(vector.dev)`` 单独负责，CLI 合并两者）。
    """
    if vector.mode != "vector" or hybrid.mode != "hybrid":
        raise ValueError(
            f"compare_modes 需要 (纯向量报告, 混合报告)，收到 ({vector.mode!r}, {hybrid.mode!r})"
        )
    r5_delta = hybrid.dev.recall[f"@{KS[-1]}"] - vector.dev.recall[f"@{KS[-1]}"]
    mrr_delta = hybrid.dev.mrr_at_10 - vector.dev.mrr_at_10
    failures: list[str] = []
    if r5_delta < -HYBRID_MAX_REGRESSION:
        failures.append(
            f"混合模式开发集 R@5 {_pct(hybrid.dev.recall[f'@{KS[-1]}'])} 比纯向量 "
            f"{_pct(vector.dev.recall[f'@{KS[-1]}'])} 低 {abs(r5_delta):.1%}"
            f"（门禁：不低 {_percentage_points(HYBRID_MAX_REGRESSION)} 以上）"
        )
    if mrr_delta < -HYBRID_MAX_REGRESSION:
        failures.append(
            f"混合模式开发集 MRR@10 {hybrid.dev.mrr_at_10:.3f} 比纯向量 "
            f"{vector.dev.mrr_at_10:.3f} 低 {abs(mrr_delta):.3f}"
            f"（门禁：不低 {_percentage_points(HYBRID_MAX_REGRESSION)} 以上）"
        )
    if not vector.direction_consistent:
        failures.append("纯向量模式留出集方向不一致（见纯向量报告的方向说明）")
    if not hybrid.direction_consistent:
        failures.append("混合模式留出集方向不一致（见混合报告的方向说明）")
    return ModeComparison(
        dev_recall_at_5_delta=r5_delta,
        dev_mrr_at_10_delta=mrr_delta,
        vector_direction_consistent=vector.direction_consistent,
        hybrid_direction_consistent=hybrid.direction_consistent,
        failures=tuple(failures),
    )


def _percentage_points(value: float) -> str:
    """把比例差写成中文「N 个百分点」。

    门禁容差 ``HYBRID_MAX_REGRESSION=0.01`` 是绝对差：对 R@5 是 1 个百分点、对 MRR@10 是 0.01
    绝对值。中文语境下写成「1%」容易被理解成相对百分比，所以统一按「个百分点」表述。
    """
    return f"{value * 100:g} 个百分点"


def _fmt(value: float, is_percent: bool) -> str:
    return f"{value:.1%}" if is_percent else f"{value:.3f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def _split_row(metrics: SplitMetrics, label: str) -> str:
    rejection = (
        "—"
        if metrics.rejection_rate is None
        else f"{metrics.rejection_rate:.1%}（{metrics.rejected}/{metrics.unanswerable}）"
    )
    return (
        f"| {label} | {metrics.queries} | {metrics.answerable} | {metrics.unanswerable} "
        f"| {_pct(metrics.recall['@1'])} | {_pct(metrics.recall['@3'])} | {_pct(metrics.recall['@5'])} "
        f"| {metrics.mrr_at_10:.3f} | {_pct(metrics.multi_hop_full_at_5)} | {rejection} "
        f"| {metrics.latency_p50_ms:.1f} / {metrics.latency_p95_ms:.1f} |"
    )


def metrics_table(dev: SplitMetrics, holdout: SplitMetrics) -> str:
    head = (
        "| 集合 | 问题 | 可回答 | 拒答 | R@1 | R@3 | R@5 | MRR@10 | 多跳全中@5 | 拒答拦截 "
        "| 查询 p50 / p95 ms |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|"
    )
    table = "\n".join([head, _split_row(dev, "开发集"), _split_row(holdout, "留出集")])
    if not (dev.hard_negatives or holdout.hard_negatives):
        return table
    return (
        f"{table}\n\n"
        f"近似负例（`{HARD_NEGATIVE_TAG}`，不计入上表的拒答与 D8 门禁）：开发集 {dev.hard_negative_rejected}/"
        f"{dev.hard_negatives} 条被阈值拦下，留出集 {holdout.hard_negative_rejected}/{holdout.hard_negatives} 条。"
        "这类问题检索到的正是相关资料，余弦阈值拦不住，靠模型在回答时说明资料里没有。"
    )


def by_tag_table(metrics: SplitMetrics, label: str) -> str:
    head = f"| {label} 问题类型 | 条数 | R@5 |\n|---|---|---|"
    rows = [
        f"| {tag} | {metrics.by_tag_counts.get(tag, 0)} | {_pct(score)} |"
        for tag, score in sorted(metrics.by_tag_recall_at_5.items())
    ]
    return "\n".join([head, *rows])


def gate_table(report: Report) -> str:
    dev = report.dev
    ok = not report.gate_failures
    rows = [
        f"| R@5 | ≥ {GATE_RECALL_AT_5:.1%} | {_pct(dev.recall['@5'])} | "
        f"{'✓' if dev.recall['@5'] >= GATE_RECALL_AT_5 else '✗'} |",
        f"| MRR@10 | ≥ {GATE_MRR:.2f} | {dev.mrr_at_10:.3f} | "
        f"{'✓' if dev.mrr_at_10 >= GATE_MRR else '✗'} |",
        f"| 拒答拦截 | ≥ {GATE_REJECT:.1%} | {_pct(dev.rejection_rate)} | "
        f"{'✓' if dev.rejection_rate is not None and dev.rejection_rate >= GATE_REJECT else '✗'} |",
    ]
    head = "| 开发集指标 | 门禁 | 实测 | 结果 |\n|---|---|---|---|"
    verdict = "门禁：通过" if ok else "门禁：未通过"
    return "\n".join([head, *rows, "", verdict])


def _threshold_recommendation(report: Report) -> str:
    """报告里打印建议回填的 RAG_MIN_SCORE_HELP（新闻则是 RAG_MIN_SCORE_NEWS），并对照当前配置默认值。"""
    threshold = report.dev.threshold
    env_var = CORPUS_MIN_SCORE_ENV.get(report.corpus, "RAG_MIN_SCORE_HELP")
    line = f"- 建议回填 `{env_var}={threshold:.4f}`"
    default = report.config_min_score
    if default is None:
        return line + "；当前配置默认值未知"
    delta = threshold - default
    if abs(delta) < 1e-9:
        return line + f"；当前配置默认值 {default:.4f}，与本次标定一致"
    return line + f"；当前配置默认值 {default:.4f}，与本次标定相差 {delta:+.4f}"


def _help_chunks_line(report: Report) -> str:
    """帮助文档块数行：库内只数 docs/help 行，块数偏离基线时提示需要重新标定阈值。"""
    baseline = "" if report.chunks == BASELINE_HELP_CHUNKS else (
        f"（偏离基线 {BASELINE_HELP_CHUNKS} 块：拒答阈值需要重新标定）"
    )
    return (
        f"- 帮助文档：{report.chunks} 块{baseline}；"
        f"库内 `rag.chunk`（source like 'docs/help/%'）{report.chunks_in_db} 行"
    )


def _news_chunks_line(report: Report) -> str:
    """新闻语料行（T7）：库内只数 source like 'news:%' 行，条数偏离 fixture 基线时提示重新标定阈值。"""
    spec = NEWS_SETS[report.news_set]
    baseline = "" if report.chunks == spec.baseline_chunks else (
        f"（偏离基线 {spec.baseline_chunks} 条：新闻拒答阈值需要重新标定）"
    )
    return (
        f"- 新闻语料：{report.chunks} 条{spec.label}{baseline}；"
        f"库内 `rag.chunk`（source like 'news:%'）{report.chunks_in_db} 行"
    )


def _corpus_chunks_line(report: Report) -> str:
    """按语料选语料行：help 保持原帮助文档行，news 用新闻语料行（帮助文档报告输出不变）。"""
    return _news_chunks_line(report) if report.corpus == "news" else _help_chunks_line(report)


def render_markdown(report: Report) -> str:
    """整份评测报告（直接写到 --out 的 .md / 打印到 stdout）。"""
    threshold = report.dev.threshold
    mode_label = MODE_LABELS.get(report.mode, report.mode)
    is_news = report.corpus == "news"
    if is_news:
        title = (
            "# RAG 检索评测（真实向量索引，新闻语料）"
            if report.mode == "vector"
            else f"# RAG 检索评测（真实索引，新闻语料，{mode_label}）"
        )
    else:
        title = (
            "# RAG 检索评测（真实向量索引）"
            if report.mode == "vector"
            else f"# RAG 检索评测（真实索引，{mode_label}）"
        )
    threshold_field = CORPUS_MIN_SCORE_FIELD.get(report.corpus, "rag_min_score_help")
    encoding_line = (
        "- 查询编码：沿用线上检索路径 `app.rag.search` 的查询指令前缀（该指令按帮助文档场景撰写，"
        "新闻语料暂未加新闻专用指令）；新闻标题 + 摘要编码不带指令"
        if is_news
        else "- 查询编码：Qwen3-Embedding 官方检索指令前缀（与 ADR 0015 的 `evals/retrieval/compare.py` 的 "
        "`query_prompt` 同一句，sentence-transformers 按 `prompt + text` 拼接）；文档编码不带指令"
    )
    lines = [
        title,
        "",
        f"- 模型：`{report.model}`（{report.dim} 维，float32，CPU）；加载 "
        f"{'—' if report.model_load_s is None else f'{report.model_load_s:.1f} s'}",
        f"- 检索模式：**{mode_label}**（`mode={report.mode}`）",
        *(
            [
                f"- 混合检索：BM25（中文字二元组 + 英文按词，k1=1.5、b=0.75）+ 向量余弦 RRF（k={RRF_K}，"
                f"权重 {HYBRID_WEIGHTS[0]:g}:{HYBRID_WEIGHTS[1]:g} 向量:BM25），两路候选深度 "
                f"max(k, {HYBRID_CANDIDATE_DEPTH})；`SearchHit.score` 仍是余弦相似度"
            ]
            if report.mode == "hybrid"
            else []
        ),
        _corpus_chunks_line(report),
        encoding_line,
        f"- 标注集：开发集 {report.dev.queries} 条（可回答 {report.dev.answerable}、"
        f"拒答 {report.dev.unanswerable}）+ 留出集 {report.holdout.queries} 条"
        f"（可回答 {report.holdout.answerable}、拒答 {report.holdout.unanswerable}），共 "
        f"{report.dev.queries + report.holdout.queries} 条",
        f"- 拒答阈值 `{threshold_field}` = **{threshold:.4f}**"
        f"（开发集可回答问题 top1 分数的 {1 - KEEP_ANSWERABLE:.0%} 分位，"
        f"即 {KEEP_ANSWERABLE:.0%} 的可回答问题不被误拒，D4）",
        _threshold_recommendation(report),
        f"- 评测耗时：{report.eval_s:.1f} s（逐条查询）",
        "- 延迟口径：每条查询 = 问题编码 + 新建数据库连接（connect_timeout=5 s）+ pgvector 检索；"
        "p50/p95 是逐条墙钟，包含建连开销",
        "",
        "## 排名与拒答指标",
        "",
        metrics_table(report.dev, report.holdout),
        "",
        "## 开发集按问题类型的 R@5",
        "",
        by_tag_table(report.dev, "开发集"),
        "",
        "## D8 门禁",
        "",
        gate_table(report),
        "",
        "## 留出集方向（样本外）",
        "",
        "- 拒答阈值沿用开发集标定值（样本外），留出集排名指标照算。",
        f"- 方向一致：**{'是' if report.direction_consistent else '否'}**",
    ]
    lines.extend(f"  - {note}" for note in report.direction_notes)
    if report.gate_failures:
        lines.extend(["", "## 门禁未通过原因", ""])
        lines.extend(f"- {failure}" for failure in report.gate_failures)
    return "\n".join(lines) + "\n"


def _delta(value: float, is_percent: bool) -> str:
    """对比差值：比率类用百分点，MRR 用绝对值；正数表示混合模式更好。"""
    return f"{value:+.1%}" if is_percent else f"{value:+.3f}"


def comparison_table(vector: Report, hybrid: Report, comparison: ModeComparison) -> str:
    """T5 对比表：两种模式的开发集/留出集指标、差值与门禁结果。

    表里的 ``@{KS[-1]}`` 与容差文案都从 ``KS`` / ``HYBRID_MAX_REGRESSION`` 生成，和 ``compare_modes``
    的门禁逻辑保持同一来源（改 KS 或容差时展示不会与门禁脱节）。
    """
    direction_ok = comparison.vector_direction_consistent and comparison.hybrid_direction_consistent
    recall_label = f"R@{KS[-1]}"
    tolerance = _percentage_points(HYBRID_MAX_REGRESSION)

    def verdict(delta: float) -> str:
        return f"✓ 不低 {tolerance}" if delta >= -HYBRID_MAX_REGRESSION else f"✗ 低超过 {tolerance}"

    rows = [
        f"| 开发集 {recall_label} | {_pct(vector.dev.recall[f'@{KS[-1]}'])} "
        f"| {_pct(hybrid.dev.recall[f'@{KS[-1]}'])} "
        f"| {_delta(comparison.dev_recall_at_5_delta, True)} "
        f"| {verdict(comparison.dev_recall_at_5_delta)} |",
        f"| 开发集 MRR@10 | {vector.dev.mrr_at_10:.3f} | {hybrid.dev.mrr_at_10:.3f} "
        f"| {_delta(comparison.dev_mrr_at_10_delta, False)} "
        f"| {verdict(comparison.dev_mrr_at_10_delta)} |",
        f"| 开发集拒答拦截 | {_pct(vector.dev.rejection_rate)} | {_pct(hybrid.dev.rejection_rate)} "
        "| — | 参考（D8 由纯向量卡） |",
        f"| 留出集 {recall_label} | {_pct(vector.holdout.recall[f'@{KS[-1]}'])} "
        f"| {_pct(hybrid.holdout.recall[f'@{KS[-1]}'])} "
        f"| {_delta(hybrid.holdout.recall[f'@{KS[-1]}'] - vector.holdout.recall[f'@{KS[-1]}'], True)} "
        f"| {'✓ 两模式方向一致' if direction_ok else '✗ 方向不一致'} |",
        f"| 留出集 MRR@10 | {vector.holdout.mrr_at_10:.3f} | {hybrid.holdout.mrr_at_10:.3f} "
        f"| {_delta(hybrid.holdout.mrr_at_10 - vector.holdout.mrr_at_10, False)} "
        f"| {'✓ 两模式方向一致' if direction_ok else '✗ 方向不一致'} |",
        f"| 查询 p50 / p95 ms（开发集） "
        f"| {vector.dev.latency_p50_ms:.1f} / {vector.dev.latency_p95_ms:.1f} "
        f"| {hybrid.dev.latency_p50_ms:.1f} / {hybrid.dev.latency_p95_ms:.1f} | — | 延迟记录 |",
        f"| 查询 p50 / p95 ms（留出集） "
        f"| {vector.holdout.latency_p50_ms:.1f} / {vector.holdout.latency_p95_ms:.1f} "
        f"| {hybrid.holdout.latency_p50_ms:.1f} / {hybrid.holdout.latency_p95_ms:.1f} | — | 延迟记录 |",
    ]
    head = "| 指标 | 纯向量 | 混合 | 差值（混合 − 向量） | T5 门禁 |\n|---|---|---|---|---|"
    return "\n".join([head, *rows])


def render_comparison(vector: Report, hybrid: Report, comparison: ModeComparison) -> str:
    """两种模式的对比报告（``--mode both`` 打印到 stdout / 写到 ``--out`` 的 .md）。"""
    lines = [
        "# RAG 混合检索对比评测（BM25 + 向量 RRF vs 纯向量）",
        "",
        f"- 模型：`{vector.model}`（{vector.dim} 维，float32，CPU）；加载 "
        f"{'—' if vector.model_load_s is None else f'{vector.model_load_s:.1f} s'}（两种模式同一进程只加载一次）",
        _help_chunks_line(vector),
        f"- 检索模式：`vector` = 纯向量余弦 top-k（T4/D8 口径）；`hybrid` = BM25（中文字二元组 + 英文按词，"
        f"k1=1.5、b=0.75）+ 向量余弦 RRF（k={RRF_K}，权重 {HYBRID_WEIGHTS[0]:g}:{HYBRID_WEIGHTS[1]:g} "
        f"向量:BM25），两路候选深度 max(k, {HYBRID_CANDIDATE_DEPTH})，最终分数仍是余弦相似度",
        f"- 标注集：开发集 {vector.dev.queries} 条（可回答 {vector.dev.answerable}、"
        f"拒答 {vector.dev.unanswerable}）+ 留出集 {vector.holdout.queries} 条"
        f"（可回答 {vector.holdout.answerable}、拒答 {vector.holdout.unanswerable}），共 "
        f"{vector.dev.queries + vector.holdout.queries} 条",
        "- 延迟口径：每条查询 = 问题编码 + 新建数据库连接（connect_timeout=5 s）+ 检索；"
        "p50/p95 是逐条墙钟，包含建连开销",
        "",
        f"## 纯向量模式（{MODE_LABELS['vector']}，D8 门禁）",
        "",
        metrics_table(vector.dev, vector.holdout),
        "",
        gate_table(vector),
        "",
        f"## 混合模式（{MODE_LABELS['hybrid']}）",
        "",
        metrics_table(hybrid.dev, hybrid.holdout),
        "",
        "- D8 绝对门禁（**参考**：混合模式的硬门禁是与纯向量的 T5 对比，见下节）：",
        "",
        gate_table(hybrid),
        "",
        "## 两种模式对比（T5 门禁）",
        "",
        f"- 对比门禁：开发集 R@{KS[-1]}、MRR@10 相对纯向量下降不超过 "
        f"{_percentage_points(HYBRID_MAX_REGRESSION)}，且两模式留出集方向一致（留出集比开发集掉不超过 "
        f"{DIRECTION_TOLERANCE:.0%}）。",
        "",
        comparison_table(vector, hybrid, comparison),
        "",
        "## 结论",
        "",
        f"- 开发集 R@{KS[-1]}：纯向量 {_pct(vector.dev.recall[f'@{KS[-1]}'])} → 混合 "
        f"{_pct(hybrid.dev.recall[f'@{KS[-1]}'])}（{_delta(comparison.dev_recall_at_5_delta, True)}）",
        f"- 开发集 MRR@10：纯向量 {vector.dev.mrr_at_10:.3f} → 混合 "
        f"{hybrid.dev.mrr_at_10:.3f}（{_delta(comparison.dev_mrr_at_10_delta, False)}）",
        f"- 留出集方向：纯向量 **{'一致' if comparison.vector_direction_consistent else '不一致'}**、"
        f"混合 **{'一致' if comparison.hybrid_direction_consistent else '不一致'}**",
        f"- 查询延迟（开发集，含建连）：纯向量 {vector.dev.latency_p50_ms:.1f} / "
        f"{vector.dev.latency_p95_ms:.1f} ms；混合 {hybrid.dev.latency_p50_ms:.1f} / "
        f"{hybrid.dev.latency_p95_ms:.1f} ms（p50 / p95）",
        f"- T5 门禁：**{'通过' if comparison.passed else '未通过'}**",
        "",
        "## 留出集方向（样本外，两模式）",
        "",
    ]
    for label, report in (("纯向量", vector), ("混合", hybrid)):
        lines.append(f"- {label}：方向一致 **{'是' if report.direction_consistent else '否'}**")
        lines.extend(f"  - {note}" for note in report.direction_notes)
    if comparison.failures:
        lines.extend(["", "## T5 门禁未通过原因", ""])
        lines.extend(f"- {failure}" for failure in comparison.failures)
    return "\n".join(lines) + "\n"


def comparison_to_json(vector: Report, hybrid: Report, comparison: ModeComparison) -> dict[str, Any]:
    """对比评测的 JSON（``--mode both`` 且 ``--out`` 后缀是 .json 时写）。"""
    return {
        "chunks": vector.chunks,
        "chunks_in_db": vector.chunks_in_db,
        "baseline_help_chunks": BASELINE_HELP_CHUNKS,
        "model": vector.model,
        "dim": vector.dim,
        "model_load_s": vector.model_load_s,
        "hybrid_config": {
            "rrf_k": RRF_K,
            "candidate_depth": HYBRID_CANDIDATE_DEPTH,
            "dense_weight": HYBRID_WEIGHTS[0],
            "bm25_weight": HYBRID_WEIGHTS[1],
        },
        "comparison_gate": {
            "max_regression": HYBRID_MAX_REGRESSION,
            "passed": comparison.passed,
            "failures": list(comparison.failures),
            "dev_recall_at_5_delta": comparison.dev_recall_at_5_delta,
            "dev_mrr_at_10_delta": comparison.dev_mrr_at_10_delta,
            "direction": {
                "tolerance": DIRECTION_TOLERANCE,
                "vector_consistent": comparison.vector_direction_consistent,
                "hybrid_consistent": comparison.hybrid_direction_consistent,
            },
        },
        "modes": {
            "vector": report_to_json(vector),
            "hybrid": report_to_json(hybrid),
        },
    }


def report_to_json(report: Report) -> dict[str, Any]:
    """报告转成可 JSON 序列化的字典（dataclass → dict，元组保留顺序）。

    字段契约（``schema_version=2``，T7 起；上线收口加了可选的 ``news_set``，新闻报告为 fixture/real、帮助文档为 null）：
    在 v1 基础上新增 ``schema_version``、``corpus``、
    ``baseline_news_chunks``，以及**始终为数值**的 ``threshold``（本次评测标定的拒答阈值，下游不用再按
    语料判断该读哪个字段）；``threshold_help`` / ``threshold_news`` 语义保持不变（help 报告里
    threshold_help 为数值、threshold_news 为 null，news 报告相反），旧消费方仍可继续用。
    """
    is_news = report.corpus == "news"
    return {
        "schema_version": 2,
        "corpus": report.corpus,
        "chunks": report.chunks,
        "chunks_in_db": report.chunks_in_db,
        "baseline_help_chunks": BASELINE_HELP_CHUNKS,
        "baseline_news_chunks": NEWS_SETS[report.news_set].baseline_chunks if is_news else BASELINE_NEWS_CHUNKS,
        "news_set": report.news_set if is_news else None,
        "config_min_score": report.config_min_score,
        "model": report.model,
        "mode": report.mode,
        "dim": report.dim,
        "model_load_s": report.model_load_s,
        # 阈值键按语料写：help 报告保留原来的 threshold_help，news 报告写 threshold_news
        # threshold 始终为数值（v2）；threshold_help / threshold_news 保留原有语义（另一个为 null）
        "threshold": report.dev.threshold,
        "threshold_help": report.dev.threshold if not is_news else None,
        "threshold_news": report.dev.threshold if is_news else None,
        "gate": {
            "recall_at_5": GATE_RECALL_AT_5,
            "mrr_at_10": GATE_MRR,
            "reject_rate": GATE_REJECT,
            "passed": not report.gate_failures,
            "failures": list(report.gate_failures),
        },
        "direction": {
            "consistent": report.direction_consistent,
            "tolerance": DIRECTION_TOLERANCE,
            "notes": list(report.direction_notes),
        },
        "dev": _split_to_json(report.dev),
        "holdout": _split_to_json(report.holdout),
        "eval_s": report.eval_s,
    }


def _split_to_json(metrics: SplitMetrics) -> dict[str, Any]:
    return {
        "split": metrics.split,
        "queries": metrics.queries,
        "answerable": metrics.answerable,
        "unanswerable": metrics.unanswerable,
        "recall": metrics.recall,
        "mrr_at_10": metrics.mrr_at_10,
        "multi_hop_full_at_5": metrics.multi_hop_full_at_5,
        "by_tag_recall_at_5": metrics.by_tag_recall_at_5,
        "by_tag_counts": metrics.by_tag_counts,
        "threshold": metrics.threshold,
        "rejected": metrics.rejected,
        "rejection_rate": metrics.rejection_rate,
        "latency_p50_ms": metrics.latency_p50_ms,
        "latency_p95_ms": metrics.latency_p95_ms,
        "misses_at_5": list(metrics.misses_at_5),
        "hard_negatives": metrics.hard_negatives,
        "hard_negative_rejected": metrics.hard_negative_rejected,
    }


def build_report(
    *,
    chunks: int,
    chunks_in_db: int,
    model: str,
    dim: int,
    model_load_s: float | None,
    dev_scored: list[ScoredQuery],
    holdout_scored: list[ScoredQuery],
    eval_s: float,
    config_min_score: float | None = None,
    mode: str = "vector",
    corpus: Corpus = "help",
    news_set: NewsSet = "fixture",
) -> Report:
    """把逐条检索结果汇总成报告：开发集标定阈值，留出集用开发集阈值算样本外拒答。

    ``corpus`` 只影响报告标签/建议回填的配置字段（help → RAG_MIN_SCORE_HELP，
    news → RAG_MIN_SCORE_NEWS），指标口径两种语料完全相同（D4/D8）。
    """
    dev = evaluate_split("开发集", dev_scored)
    holdout = evaluate_split("留出集", holdout_scored, threshold=dev.threshold)
    consistent, notes = direction_consistency(dev, holdout)
    return Report(
        chunks=chunks,
        chunks_in_db=chunks_in_db,
        model=model,
        dim=dim,
        model_load_s=model_load_s,
        dev=dev,
        holdout=holdout,
        direction_consistent=consistent,
        direction_notes=notes,
        gate_failures=tuple(gate_failures(dev)),
        eval_s=eval_s,
        config_min_score=config_min_score,
        mode=mode,
        corpus=corpus,
        news_set=news_set,
    )
