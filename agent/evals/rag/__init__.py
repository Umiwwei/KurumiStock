"""真实索引检索指标与拒答阈值标定（docs/agent/p2-rag-plan.md §4.2、§5 T4、D4/D8）。

和 ``evals/retrieval/compare.py`` 的区别：compare.py 是离线选型脚本（把块编码进内存、不接库），
这里评的是**真实向量索引**——每条查询都走 ``app.rag.search.search()``（编码 + pgvector 余弦 top-k），
所以数字就是线上检索路径的数字，用于 D8 门禁。

口径（与 ADR 0015 / compare.py 一致，便于直接对比）：

- 排名指标：Recall@1/3/5、MRR@10（只保留前 10 名，所以 ``reciprocal_rank`` 的平均是 MRR@10）、
  多跳问题前 5 名全中的比例、按问题类型的 Recall@5；
- 拒答阈值：可回答问题 top1 分数的 **5% 分位**（95% 的可回答问题 top1 高于它），
  拒答拦截率 = 拒答类问题中 top1 低于阈值的比例；开发集标定，留出集用开发集阈值算样本外；
- 延迟：单条查询从「编码问题」到「拿到 top-k」的墙钟 p50/p95（毫秒）；
- 门禁（D8）：开发集 R@5 ≥ 96.0%、MRR@10 ≥ 0.90、拒答拦截 ≥ 80%；留出集只确认方向一致。

本模块只放纯计算（构造数据即可单测，不依赖模型与数据库）；连真实索引的 CLI 在 ``__main__.py``。
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Any

from evals.retrieval import RetrievalQuery, recall_at_k, reciprocal_rank

# 排名指标取这几档；评测时查询深度（RANK_DEPTH）要 >= max(KS) 且 >= 10（MRR@10）
KS = (1, 3, 5)
RANK_DEPTH = 10
# 帮助文档基线块数（docs/help 当前 75 块，ADR 0015 的标定与门禁都基于它）。块数变化时拒答阈值
# 需要重新标定：报告、评测 CLI 与测试都用这个常量对照（不再散落硬编码 75）。
BASELINE_HELP_CHUNKS = 75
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


@dataclass(frozen=True)
class ScoredQuery:
    """一条查询的真实索引结果：前 k 名的块 ID、top1 分数、单条延迟。"""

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
    config_min_score: float | None = None  # 当前 RAG_MIN_SCORE_HELP 生效值，用于报告里对照标定值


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
    unanswerable = [item for item in scored if not item.query.relevant]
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
    return "\n".join([head, _split_row(dev, "开发集"), _split_row(holdout, "留出集")])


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
    """报告里打印建议回填的 RAG_MIN_SCORE_HELP，并对照当前配置默认值。"""
    threshold = report.dev.threshold
    line = f"- 建议回填 `RAG_MIN_SCORE_HELP={threshold:.4f}`"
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


def render_markdown(report: Report) -> str:
    """整份评测报告（直接写到 --out 的 .md / 打印到 stdout）。"""
    threshold = report.dev.threshold
    lines = [
        "# RAG 检索评测（真实向量索引）",
        "",
        f"- 模型：`{report.model}`（{report.dim} 维，float32，CPU）；加载 "
        f"{'—' if report.model_load_s is None else f'{report.model_load_s:.1f} s'}",
        _help_chunks_line(report),
        "- 查询编码：Qwen3-Embedding 官方检索指令前缀（与 ADR 0015 的 `evals/retrieval/compare.py` 的 "
        "`query_prompt` 同一句，sentence-transformers 按 `prompt + text` 拼接）；文档编码不带指令",
        f"- 标注集：开发集 {report.dev.queries} 条（可回答 {report.dev.answerable}、"
        f"拒答 {report.dev.unanswerable}）+ 留出集 {report.holdout.queries} 条"
        f"（可回答 {report.holdout.answerable}、拒答 {report.holdout.unanswerable}），共 "
        f"{report.dev.queries + report.holdout.queries} 条",
        f"- 拒答阈值 `rag_min_score_help` = **{threshold:.4f}**"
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


def report_to_json(report: Report) -> dict[str, Any]:
    """报告转成可 JSON 序列化的字典（dataclass → dict，元组保留顺序）。"""
    return {
        "chunks": report.chunks,
        "chunks_in_db": report.chunks_in_db,
        "baseline_help_chunks": BASELINE_HELP_CHUNKS,
        "config_min_score": report.config_min_score,
        "model": report.model,
        "dim": report.dim,
        "model_load_s": report.model_load_s,
        "threshold_help": report.dev.threshold,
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
) -> Report:
    """把逐条检索结果汇总成报告：开发集标定阈值，留出集用开发集阈值算样本外拒答。"""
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
    )
