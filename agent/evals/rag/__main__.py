"""真实索引检索评测 CLI：``python -m evals.rag --db``（docs/agent/p2-rag-plan.md §5 T4、D8）。

和离线选型脚本 ``python -m evals.retrieval.compare`` 不同：这里每条查询都走线上检索路径
``app.rag.search.search()``（编码问题 + pgvector 余弦 top-k），评的是入库后的真实索引；
需要先 ``python -m app.rag.migrate`` 建表、``python -m app.rag.ingest`` 入库。

用法：

    RAG_DB_URL=postgresql://kurumi:kurumi@localhost:5433/kurumi python -m evals.rag --db
    RAG_DB_URL=... python -m evals.rag --db --out /tmp/rag-report.md   # .json 后缀写 JSON
    RAG_DB_URL=... python -m evals.rag --db --k 10                     # 排名截断深度，默认 10

门禁（D8，开发集）：R@5 ≥ 96.0%、MRR@10 ≥ 0.90、拒答拦截 ≥ 80%；不达标 exit 非 0。
留出集用开发集标定出的拒答阈值算样本外拒答，排名指标照算，报告方向是否一致（不单独卡门禁）。

指标口径与 ADR 0015 / ``evals/retrieval/compare.py`` 一致：查询编码带 Qwen3-Embedding 官方检索指令、
文档编码不带（前缀在 ``app.rag.search`` 里拼，不改编码器）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import psycopg
from pydantic import ValidationError

from app.config import MAX_TOP_K, RagSettings
from app.rag.encoder import SentenceTransformerEncoder
from app.rag.migrate import ConfigError, _invalid_fields, _redact, default_db_url
from app.rag.search import SearchError, search
from evals.retrieval import RetrievalQuery, load_chunks, load_queries

from . import (
    BASELINE_HELP_CHUNKS,
    DISABLE_MIN_SCORE,
    RANK_DEPTH,
    Report,
    ScoredQuery,
    build_report,
    render_markdown,
    report_to_json,
)


def chunk_count(db_url: str) -> int:
    """库内帮助文档向量行数（source like 'docs/help/%'）：与帮助文档块数对照，确认入库完整。

    只数 help 行：新闻（source = news:<id>，T7）或其他语料行不能算进帮助文档的覆盖度。
    """
    with psycopg.connect(db_url) as conn:
        if conn.execute("select to_regclass('rag.chunk')").fetchone()[0] is None:
            raise SearchError("向量表 rag.chunk 不存在：先运行 python -m app.rag.migrate 建表")
        return conn.execute(
            "select count(*) from rag.chunk where source like 'docs/help/%'"
        ).fetchone()[0]


def collect(queries: list[RetrievalQuery], *, db_url: str, encoder, rank_depth: int) -> list[ScoredQuery]:
    """对一批标注问题跑真实检索，返回每条的排名/top1/延迟。

    ``min_score`` 显式关掉阈值过滤（``DISABLE_MIN_SCORE``）：排名指标要原始 top-k，
    阈值只在统计拒答拦截时用（否则 R@5 会被「阈值先剪掉结果」污染）。
    """
    results: list[ScoredQuery] = []
    for item in queries:
        started = time.perf_counter()
        hits = search(
            item.query,
            k=rank_depth,
            min_score=DISABLE_MIN_SCORE,
            encoder=encoder,
            db_url=db_url,
        )
        latency_ms = (time.perf_counter() - started) * 1000
        results.append(
            ScoredQuery(
                query=item,
                ranked=tuple(hit.id for hit in hits),
                top1=hits[0].score if hits else float("-inf"),
                latency_ms=latency_ms,
            )
        )
    return results


def write_report(path: Path, report: Report) -> None:
    """写报告：.json 后缀写 JSON，其他后缀写 markdown；IO 失败向上抛 OSError 由 CLI 转退出码 1。"""
    if path.suffix == ".json":
        path.write_text(
            json.dumps(report_to_json(report), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    else:
        path.write_text(render_markdown(report), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m evals.rag",
        description="在真实 pgvector 索引上复跑 232 条检索标注集（docs/agent/p2-rag-plan.md §5 T4、D8）",
    )
    parser.add_argument(
        "--db",
        action="store_true",
        help="连接 RAG_DB_URL 指向的真实向量索引（必须；这个套件评的就是真实索引）",
    )
    parser.add_argument(
        "--out",
        type=Path,
        metavar="PATH",
        help="报告输出路径：.json 后缀写 JSON，其他后缀（建议 .md）写 markdown",
    )
    parser.add_argument(
        "--k",
        type=int,
        default=RANK_DEPTH,
        metavar="N",
        help=(
            f"排名截断深度，默认并至少为 {RANK_DEPTH}（MRR@10 需要前 10 名、R@5 需要前 5 名），"
            f"最大 {MAX_TOP_K}"
        ),
    )
    parser.add_argument(
        "--model",
        metavar="PATH",
        help="向量模型名或本地模型目录，默认取 RAG_EMBEDDING_MODEL（Qwen/Qwen3-Embedding-0.6B）",
    )
    args = parser.parse_args(argv)

    if not args.db:
        print(
            "错误：这个套件评的是真实向量索引，需要 --db（连接 RAG_DB_URL 指向的 pgvector 库）。"
            "离线选型对比请用 python -m evals.retrieval.compare。",
            file=sys.stderr,
        )
        return 2
    if args.k < RANK_DEPTH or args.k > MAX_TOP_K:
        # MRR@10 只保留前 10 名，--k 小于 10 会让 MRR@10 与 ADR 0015 口径不可比
        parser.error(f"--k 至少 {RANK_DEPTH}（MRR@10 需要前 {RANK_DEPTH} 名）、最大 {MAX_TOP_K}")

    try:
        db_url = default_db_url()
    except ConfigError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if not db_url:
        print(
            "错误：没有配置向量库连接串。请设置环境变量 RAG_DB_URL（见 docs/development.md 的 RAG 一节）。",
            file=sys.stderr,
        )
        return 2
    try:
        settings = RagSettings()
    except ValidationError as exc:
        # 配置校验错误（例如 RAG_TOP_K=0）：可读错误 + 退出码 2，不打印 traceback
        print(f"错误：RAG 配置无效：{_invalid_fields(exc)}", file=sys.stderr)
        return 2

    try:
        chunks = load_chunks()
        queries = load_queries()
    except (OSError, ValueError) as exc:
        print(f"错误：读取帮助文档或标注集失败：{exc}", file=sys.stderr)
        return 1
    if len(chunks) != BASELINE_HELP_CHUNKS:
        print(
            f"提醒：帮助文档切出 {len(chunks)} 块（基线 {BASELINE_HELP_CHUNKS} 块）："
            "块数变了，拒答阈值需要重新标定。",
            file=sys.stderr,
        )

    try:
        chunks_in_db = chunk_count(db_url)
    except SearchError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except (psycopg.Error, OSError) as exc:
        print(f"错误：连接向量库失败：{_redact(str(exc), db_url)}", file=sys.stderr)
        return 1
    if chunks_in_db != len(chunks):
        # 库内帮助文档行数和标注集的块数必须一一对应，否则召回指标评的不是全量语料：
        # 直接按门禁失败处理（退出码 1），不再只打 warning 继续跑。
        print(
            f"错误：库内 docs/help 行 {chunks_in_db} 与帮助文档 {len(chunks)} 块不一致："
            "先运行 python -m app.rag.migrate 建表、python -m app.rag.ingest 补齐入库（门禁不通过）。",
            file=sys.stderr,
        )
        return 1

    model_name = args.model or settings.rag_embedding_model
    print(f"加载向量模型 {model_name}（CPU，float32）…", file=sys.stderr, flush=True)
    try:
        encoder = SentenceTransformerEncoder(
            model_name, dim=settings.rag_embedding_dim
        )
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"错误：加载向量模型失败：{exc}", file=sys.stderr)
        return 1
    model_load_s = getattr(encoder, "load_s", None)

    dev_queries = [item for item in queries if item.split == "dev"]
    holdout_queries = [item for item in queries if item.split == "holdout"]
    print(
        f"开跑：开发集 {len(dev_queries)} 条、留出集 {len(holdout_queries)} 条，排名深度 {args.k}…",
        file=sys.stderr,
        flush=True,
    )
    started = time.perf_counter()
    try:
        dev_scored = collect(dev_queries, db_url=db_url, encoder=encoder, rank_depth=args.k)
        holdout_scored = collect(holdout_queries, db_url=db_url, encoder=encoder, rank_depth=args.k)
    except SearchError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except (psycopg.Error, OSError) as exc:
        print(f"错误：检索失败：{_redact(str(exc), db_url)}", file=sys.stderr)
        return 1
    eval_s = time.perf_counter() - started

    report: Report = build_report(
        chunks=len(chunks),
        chunks_in_db=chunks_in_db,
        model=model_name,
        dim=settings.rag_embedding_dim,
        model_load_s=model_load_s,
        dev_scored=dev_scored,
        holdout_scored=holdout_scored,
        eval_s=eval_s,
        config_min_score=settings.rag_min_score_help,
    )
    text = render_markdown(report)
    print(text)

    if args.out:
        try:
            write_report(args.out, report)
        except OSError as exc:
            print(f"错误：报告写入 {args.out} 失败：{exc}", file=sys.stderr)
            return 1
        print(f"报告已写入 {args.out}", file=sys.stderr)

    if report.gate_failures:
        print(f"门禁未通过：{'；'.join(report.gate_failures)}", file=sys.stderr)
        return 1
    print("门禁通过（D8：开发集 R@5 ≥ 96.0%、MRR@10 ≥ 0.90、拒答拦截 ≥ 80%）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
