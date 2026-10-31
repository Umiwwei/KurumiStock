"""离线比较向量模型在检索标注集上的效果和速度（P2 向量模型选型，ADR 0015）。

不接数据库、不改 app/：把 docs/help 的全部块编码进内存，对标注集里每个问题算余弦相似度排序，
统计 Recall@k、MRR@10、多跳全命中率、拒答区分度和 CPU 上的速度。

模型依赖不在 pyproject 里（torch 很大，只有选型时用一次），运行时临时装：

    cd agent
    uv run --with 'sentence-transformers>=3.4' --with 'transformers>=4.51' \\
        python -m evals.retrieval.compare --models bm25,qwen3-0.6b,bge-m3,bge-small-zh --out report.json

只用 CPU：设置 CUDA_VISIBLE_DEVICES= 或者机器上本来就没有 GPU。模型从 Hugging Face 下载，需要能访问 huggingface.co。
`--split dev`（默认）只看开发集，选型和调参只看它；定型前再用 `--split holdout` 跑一次确认。
拒答阈值默认用被评估集合自身的可回答问题定（`--threshold-split same`，样本内）；评估保留集想看样本外效果时加
`--threshold-split dev`，改用开发集可回答问题的 top1 分数定阈值。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import Chunk, RetrievalQuery, load_chunks, load_queries, recall_at_k, reciprocal_rank

KS = (1, 3, 5)
# 拒答阈值按「保留这个比例的可回答问题」来定，再看能拦下多少拒答类问题
KEEP_ANSWERABLE = 0.95


@dataclass(frozen=True)
class ModelSpec:
    name: str
    hf_id: str
    # sentence-transformers 的 encode 参数：查询和文档各自要加的指令前缀
    query_prompt: str | None = None


# 主选 + 两个挑战者，理由见 docs/adr/0015-embedding-model-selection.md
MODELS: dict[str, ModelSpec] = {
    # 主选；查询要带任务指令，文档不带
    "qwen3-0.6b": ModelSpec(
        "qwen3-0.6b", "Qwen/Qwen3-Embedding-0.6B",
        query_prompt="Instruct: 根据用户的问题，检索能回答它的帮助文档章节\nQuery:",
    ),
    # 同量级挑战者；多语言，查询文档都不加指令
    "bge-m3": ModelSpec("bge-m3", "BAAI/bge-m3"),
    # 小模型挑战者；查询加官方检索指令
    "bge-small-zh": ModelSpec(
        "bge-small-zh", "BAAI/bge-small-zh-v1.5",
        query_prompt="为这个句子生成表示以用于检索相关文章：",
    ),
}


class Retriever:
    name: str

    def index(self, docs: list[str]) -> None:
        raise NotImplementedError

    def search(self, query: str) -> list[float]:
        """返回每个文档的相似度，顺序和 index() 时一致。"""
        raise NotImplementedError


def _tokens(text: str) -> list[str]:
    """中文按字的二元组，英文和数字按词，统一小写。不依赖分词库，只当词法基线。"""
    out: list[str] = []
    for run in re.findall(r"[一-鿿]+|[A-Za-z0-9+]+", text.lower()):
        if run[0].isascii():
            out.append(run)
        else:
            out.extend(run[i:i + 2] for i in range(max(len(run) - 1, 1)))
    return out


class BM25(Retriever):
    """词法基线：给向量模型定一个下限，也是以后混合检索里的那一路。"""

    name = "bm25"

    def __init__(self, k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b

    def index(self, docs: list[str]) -> None:
        self._docs = [Counter(_tokens(d)) for d in docs]
        self._lens = [sum(d.values()) for d in self._docs]
        self._avg = sum(self._lens) / len(self._lens)
        df = Counter(t for d in self._docs for t in d)
        n = len(docs)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str) -> list[float]:
        terms = _tokens(query)
        scores = []
        for d, length in zip(self._docs, self._lens, strict=True):
            s = 0.0
            for t in terms:
                tf = d.get(t, 0)
                if tf:
                    s += self._idf[t] * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * length / self._avg))
            scores.append(s)
        return scores


class Dense(Retriever):
    def __init__(self, spec: ModelSpec, batch_size: int = 16):
        import torch  # 只有跑向量模型时才需要
        import transformers
        from sentence_transformers import SentenceTransformer

        self.name, self.spec, self.batch_size = spec.name, spec, batch_size
        started = time.perf_counter()
        # 有些模型的 config 写的是 bfloat16，在 CPU 上会明显变慢；统一按 float32 相比才公平
        self.model = SentenceTransformer(spec.hf_id, device="cpu", model_kwargs={"dtype": torch.float32})
        # 旧版 transformers 不认 model_kwargs 里的 dtype（只认 torch_dtype）：加载后不是 fp32 就回退重载一次，
        # 避免「以为指定了 float32、实际按 config 的 bfloat16 跑」，那样 CPU 上的速度和结果都不可比
        if self._dtype() != torch.float32:
            self.model = SentenceTransformer(spec.hf_id, device="cpu",
                                            model_kwargs={"torch_dtype": torch.float32})
        if self._dtype() != torch.float32:
            raise RuntimeError(f"{spec.hf_id} 未按 float32 加载（实际 {self._dtype()}），"
                               "CPU 上的速度和结果都不可比")
        self.transformers_version = transformers.__version__
        try:
            # 模型实际拉取的 HF commit，用来在报告里复现；取不到就是 None
            self.model_revision = getattr(self.model[0].auto_model.config, "_commit_hash", None)
        except Exception:
            self.model_revision = None
        self.load_s = time.perf_counter() - started

    def _dtype(self):
        first = next(self.model.parameters(), None)
        return None if first is None else first.dtype

    def index(self, docs: list[str]) -> None:
        self._docs = self.model.encode(docs, batch_size=self.batch_size, normalize_embeddings=True,
                                       convert_to_numpy=True)

    def search(self, query: str) -> list[float]:
        q = self.model.encode([query], prompt=self.spec.query_prompt, normalize_embeddings=True,
                              convert_to_numpy=True)[0]
        return (self._docs @ q).tolist()


@dataclass
class Report:
    model: str
    split: str
    queries: int
    answerable: int
    recall: dict[str, float]
    mrr_at_10: float
    multi_hop_full_recall_at_5: float | None
    by_tag_recall_at_5: dict[str, float]
    reject_threshold: float | None
    unanswerable_rejected: float | None
    reject_threshold_source: str | None
    index_s: float
    index_ms_per_chunk: float
    query_ms_p50: float
    query_ms_p95: float
    load_s: float | None = None
    hf_id: str | None = None
    model_revision: str | None = None
    transformers_version: str | None = None
    misses_at_5: list[str] = field(default_factory=list)


def _percentile(values: Sequence[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(p * (len(ordered) - 1)))]


def evaluate(retriever: Retriever, chunks: dict[str, Chunk], queries: list[RetrievalQuery], split: str,
             threshold_split: str = "same") -> Report:
    ids = list(chunks)
    started = time.perf_counter()
    retriever.index([chunks[c].context for c in ids])
    index_s = time.perf_counter() - started

    selected = [q for q in queries if split == "all" or q.split == split]
    latencies: list[float] = []
    ranked: dict[str, list[str]] = {}
    top1: dict[str, float] = {}
    for q in selected:
        t = time.perf_counter()
        scores = retriever.search(q.query)
        latencies.append((time.perf_counter() - t) * 1000)
        order = sorted(range(len(ids)), key=lambda i: scores[i], reverse=True)
        # 只保留前 10 名，所以由它算出的 reciprocal_rank 平均是 MRR@10（不做全量排名）
        ranked[q.id] = [ids[i] for i in order[:10]]
        top1[q.id] = scores[order[0]]

    answerable = [q for q in selected if q.relevant]
    recall = {f"@{k}": statistics.fmean(recall_at_k(ranked[q.id], q.relevant, k) for q in answerable) for k in KS}
    mrr_at_10 = statistics.fmean(reciprocal_rank(ranked[q.id], q.relevant) for q in answerable)
    multi = [q for q in answerable if "multi_hop" in q.tags]
    tags = sorted({t for q in answerable for t in q.tags})
    by_tag = {t: statistics.fmean(recall_at_k(ranked[q.id], q.relevant, 5) for q in answerable if t in q.tags)
              for t in tags}

    unanswerable = [q for q in selected if not q.relevant]
    threshold = rejected = None
    # 定阈值用的查询集合和被评估的查询集合分开：dev 模式在开发集上单独 search 一遍取 top1，
    # 不计入上面的延迟统计（延迟只统计被评估集合）
    if threshold_split == "dev":
        threshold_scores = [max(retriever.search(q.query)) for q in queries if q.split == "dev" and q.relevant]
        threshold_source = "dev"
    else:
        threshold_scores = [top1[q.id] for q in answerable]
        threshold_source = "same"
    if unanswerable and threshold_scores:
        # 低于阈值就拒答；阈值取可回答问题 top1 分数的 5% 分位，保证 95% 的可回答问题不被误拒
        threshold = _percentile(threshold_scores, 1 - KEEP_ANSWERABLE)
        rejected = sum(top1[q.id] < threshold for q in unanswerable) / len(unanswerable)

    spec = getattr(retriever, "spec", None)
    return Report(
        model=retriever.name, split=split, queries=len(selected), answerable=len(answerable),
        recall=recall, mrr_at_10=mrr_at_10,
        multi_hop_full_recall_at_5=(statistics.fmean(recall_at_k(ranked[q.id], q.relevant, 5) == 1 for q in multi)
                                    if multi else None),
        by_tag_recall_at_5=by_tag, reject_threshold=threshold, unanswerable_rejected=rejected,
        reject_threshold_source=threshold_source if threshold is not None else None,
        index_s=index_s, index_ms_per_chunk=index_s * 1000 / len(ids),
        query_ms_p50=_percentile(latencies, 0.5), query_ms_p95=_percentile(latencies, 0.95),
        load_s=getattr(retriever, "load_s", None),
        hf_id=spec.hf_id if spec is not None else None,
        model_revision=getattr(retriever, "model_revision", None),
        transformers_version=getattr(retriever, "transformers_version", None),
        misses_at_5=[q.id for q in answerable if not set(ranked[q.id][:5]) & set(q.relevant)],
    )


def build(name: str) -> Retriever:
    if name == "bm25":
        return BM25()
    if name not in MODELS:
        raise SystemExit(f"未知模型 {name}，可选：bm25, {', '.join(MODELS)}")
    return Dense(MODELS[name])


_THRESHOLD_SOURCE_LABEL = {"same": "被评估集合自身（样本内）", "dev": "开发集（样本外）"}


def _runtime_line(reports: list[Report]) -> str:
    """表下注一行运行环境：transformers 版本和每个向量模型的 HF id @ revision。"""
    dense = [r for r in reports if r.hf_id]
    if not dense:
        return "运行环境：未加载向量模型（BM25 基线，不需要 transformers）"
    version = next((r.transformers_version for r in dense if r.transformers_version), "unknown")
    models = "；".join(f"{r.model}={r.hf_id}@{r.model_revision or 'unknown'}" for r in dense)
    return f"运行环境：transformers {version}；{models}"


def markdown(reports: list[Report]) -> str:
    head = ("| 模型 | 加载 s | R@1 | R@3 | R@5 | MRR@10 | 多跳全中@5 | 拒答拦截 | 建索引 ms/块 | 查询 p50 / p95 ms |\n"
            "|---|---|---|---|---|---|---|---|---|---|")
    rows = []
    for r in reports:
        def pct(x: float | None) -> str:
            return "—" if x is None else f"{x:.1%}"
        load = "—" if r.load_s is None else f"{r.load_s:.1f}"
        rows.append(f"| {r.model} | {load} | {pct(r.recall['@1'])} | {pct(r.recall['@3'])} | {pct(r.recall['@5'])} "
                    f"| {r.mrr_at_10:.3f} | {pct(r.multi_hop_full_recall_at_5)} | {pct(r.unanswerable_rejected)} "
                    f"| {r.index_ms_per_chunk:.1f} | {r.query_ms_p50:.1f} / {r.query_ms_p95:.1f} |")
    table = "\n".join([head, *rows])
    notes = [_runtime_line(reports)]
    sources = sorted({_THRESHOLD_SOURCE_LABEL[r.reject_threshold_source] for r in reports
                      if r.reject_threshold_source in _THRESHOLD_SOURCE_LABEL})
    if sources:
        notes.append("拒答阈值来源：" + "、".join(sources) + "。")
    return table + "\n\n" + "\n".join(notes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--models", default="bm25," + ",".join(MODELS), help="逗号分隔")
    parser.add_argument("--split", choices=["dev", "holdout", "all"], default="dev")
    parser.add_argument("--threshold-split", choices=["same", "dev"], default="same",
                        help="定拒答阈值用哪组问题：same=被评估集合自身（默认，样本内），dev=开发集（样本外）")
    parser.add_argument("--out", type=Path, help="完整结果写成 JSON")
    args = parser.parse_args(argv)

    chunks, queries = load_chunks(), load_queries()
    reports = []
    for name in args.models.split(","):
        print(f"… {name}", flush=True)
        reports.append(evaluate(build(name.strip()), chunks, queries, args.split, args.threshold_split))
    print(f"\n{len(chunks)} 块，{args.split} 集 {reports[0].queries} 条问题（可回答 {reports[0].answerable} 条）\n")
    print(markdown(reports))
    if args.out:
        args.out.write_text(json.dumps([asdict(r) for r in reports], ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
