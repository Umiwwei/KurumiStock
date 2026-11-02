"""真实索引检索评测 CLI：``python -m evals.rag --db``（docs/agent/p2-rag-plan.md §5 T4/T5、D8）。

和离线选型脚本 ``python -m evals.retrieval.compare`` 不同：这里每条查询都走线上检索路径
``app.rag.search.search()``（编码问题 + pgvector 余弦 top-k；混合模式再加 BM25 + RRF），评的是入库后的
真实索引；需要先 ``python -m app.rag.migrate`` 建表、``python -m app.rag.ingest`` 入库。

用法：

    RAG_DB_URL=postgresql://kurumi:kurumi@localhost:5433/kurumi python -m evals.rag --db
    RAG_DB_URL=... python -m evals.rag --db --out /tmp/rag-report.md   # .json 后缀写 JSON
    RAG_DB_URL=... python -m evals.rag --db --k 10                     # 排名截断深度，默认 10
    RAG_DB_URL=... python -m evals.rag --db --mode hybrid              # 只评 T5 混合检索
    RAG_DB_URL=... python -m evals.rag --db --mode both --out report.md  # 对比向量 vs 混合（模型只加载一次）

新闻语料（T7，评测 fixture，先 ``python -m app.rag.news_ingest --fixture evals/rag/news/corpus.yaml`` 入库）：

    RAG_DB_URL=... python -m evals.rag --db --corpus news --out /tmp/news-report.md
    RAG_DB_URL=... python -m evals.rag --db --corpus news --mode hybrid

新闻模式只统计库内 ``source like 'news:%'`` 的行、只评单模式（``--mode both`` 只支持帮助文档），
指标口径与帮助文档相同（D8 阈值），报告里建议回填 ``RAG_MIN_SCORE_NEWS``。

门禁（D8，开发集，默认 ``--mode vector`` 与单模式 ``hybrid``）：R@5 ≥ 96.0%、MRR@10 ≥ 0.90、
拒答拦截 ≥ 80%；不达标 exit 非 0。``--mode both`` 时纯向量模式的 D8 绝对门禁保持原样，另外加 T5 对比门禁：
混合模式开发集 R@5、MRR@10 相对纯向量下降不超过 1 个百分点，且两模式留出集方向一致，否则 exit 非 0。
留出集用开发集标定出的拒答阈值算样本外拒答，排名指标照算，报告方向是否一致（不单独卡 D8 门禁）。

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
from app.rag.news import NEWS_SOURCE_PREFIX, chunk_news
from app.rag.search import SearchError, search
from evals.rag.news import (
    NEWS_SETS,
    NewsQuery,
    load_corpus,
)
from evals.rag.news import (
    lint as lint_news,
)
from evals.rag.news import (
    load_queries as load_news_queries,
)
from evals.retrieval import RetrievalQuery, load_chunks, load_queries

from . import (
    BASELINE_HELP_CHUNKS,
    CORPUS_LABELS,
    DISABLE_MIN_SCORE,
    HYBRID_MAX_REGRESSION,
    MODE_LABELS,
    RANK_DEPTH,
    Corpus,
    ModeComparison,
    Report,
    ScoredQuery,
    build_report,
    compare_modes,
    comparison_to_json,
    render_comparison,
    render_markdown,
    report_to_json,
)

# agent/ 目录：错误提示里给出相对 agent/ 的语料路径（CLI 在 agent/ 下运行）
AGENT_ROOT = Path(__file__).resolve().parents[2]


def _display_path(path: Path) -> str:
    """错误提示里的语料路径：能算出相对 agent/ 的路径就用相对路径，否则（符号链接、别处安装）用绝对路径。"""
    try:
        return str(path.resolve().relative_to(AGENT_ROOT))
    except ValueError:
        return str(path)

# 两份语料在 rag.chunk 里的 source 前缀（source = docs/help/xxx.md 或 news:<id>）
HELP_SOURCE_PREFIX = "docs/help/"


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


def news_chunk_ids(db_url: str) -> set[str]:
    """库内新闻块的 id 集合（source like 'news:%'）：与新闻 fixture 语料逐条对照。

    只数 news 行：帮助文档行（source = docs/help/*.md）不算新闻覆盖度（T7）。
    """
    with psycopg.connect(db_url) as conn:
        if conn.execute("select to_regclass('rag.chunk')").fetchone()[0] is None:
            raise SearchError("向量表 rag.chunk 不存在：先运行 python -m app.rag.migrate 建表")
        return {
            row[0]
            for row in conn.execute(
                "select id from rag.chunk where source like %s", (f"{NEWS_SOURCE_PREFIX}%",)
            )
        }


def collect(
    queries: list[RetrievalQuery] | list[NewsQuery],
    *,
    db_url: str,
    encoder,
    rank_depth: int,
    mode: str = "vector",
    corpus: Corpus = "help",
    depth: int | None = None,
    search_source_prefix: str | None = None,
) -> list[ScoredQuery]:
    """对一批标注问题跑真实检索，返回每条的排名/top1/延迟。

    ``min_score`` 显式关掉阈值过滤（``DISABLE_MIN_SCORE``）：排名指标要原始 top-k，
    阈值只在统计拒答拦截时用（否则 R@5 会被「阈值先剪掉结果」污染）。

    ``mode`` 透传给 ``app.rag.search.search()``：``vector``（默认，T4 口径）或 ``hybrid``（T5）。

    ``corpus`` 只用于选默认阈值（这里显式关阈值，不影响）。有新闻行入库后，``rag.chunk`` 里
    帮助文档与新闻混在一张表，``search()`` 的 ``corpus`` 不按语料过滤，评测必须自己隔离：

    - ``search_source_prefix`` 透传给 ``search()``，在 SQL 侧按 ``source like '<前缀>%'`` 过滤向量候选
      与混合模式的 BM25 语料（帮助文档用 ``docs/help/``、新闻用 ``news:``）。这样 help 的 D8/T5 指标
      只评帮助文档语料（BM25 的 N/df 也不会被另一份语料带偏），news 指标同理；
    - 纯帮助文档库 / 无隔离需求时不传，行为与 T4/T5 完全一致；
    - 排名按检索顺序截断到 ``rank_depth``、top1 取（过滤后）命中的最高余弦（拒答阈值标定口径不变）。
    """
    results: list[ScoredQuery] = []
    for item in queries:
        started = time.perf_counter()
        hits = search(
            item.query,
            k=rank_depth if depth is None else depth,
            min_score=DISABLE_MIN_SCORE,
            encoder=encoder,
            db_url=db_url,
            mode=mode,
            corpus=corpus,
            source_prefix=search_source_prefix,
        )
        latency_ms = (time.perf_counter() - started) * 1000
        results.append(
            ScoredQuery(
                query=item,
                # 排名只保留前 rank_depth 名：MRR@10 只看前 10 名（新闻模式检索深度可能更大）
                ranked=tuple(hit.id for hit in hits)[:rank_depth],
                # top1 取结果里最高的余弦，而不是 hits[0].score：hybrid 模式按 RRF 排序，
                # hits[0] 不一定是余弦最高的块；T4 的「top1 余弦分数」口径两种模式保持一致
                top1=max((hit.score for hit in hits), default=float("-inf")),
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


def write_comparison_report(
    path: Path, vector: Report, hybrid: Report, comparison: ModeComparison
) -> None:
    """写 ``--mode both`` 的对比报告：.json 后缀写含两模式与对比门禁的 JSON，其他后缀写 markdown。"""
    if path.suffix == ".json":
        path.write_text(
            json.dumps(comparison_to_json(vector, hybrid, comparison), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    else:
        path.write_text(render_comparison(vector, hybrid, comparison), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m evals.rag",
        description=(
            "在真实 pgvector 索引上复跑检索标注集（帮助文档 232 条 / 新闻 fixture；"
            "docs/agent/p2-rag-plan.md §5 T4/T5/T7、D8）"
        ),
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
        "--corpus",
        choices=("help", "news"),
        default="help",
        help=(
            "评测哪份语料：help=帮助文档（默认，T4/T5/D8 口径）；news=新闻 fixture（T7，"
            "需先 python -m app.rag.news_ingest --fixture 入库，只统计 source like 'news:%' 行）"
        ),
    )
    parser.add_argument(
        "--news-set",
        choices=("fixture", "real"),
        default="fixture",
        help=(
            "--corpus news 时用哪份新闻语料：fixture=24 条中文评测 fixture（默认，T7 口径）；"
            "real=BBC Business + Hacker News 真实快照 66 条（上线收口，线上 RAG_MIN_SCORE_NEWS 按它标定）"
        ),
    )
    parser.add_argument(
        "--mode",
        choices=("vector", "hybrid", "both"),
        default="vector",
        help=(
            "检索模式：vector=纯向量（默认，T4/D8 口径）；hybrid=BM25 + 向量 RRF（T5）；"
            "both=同一进程只加载一次模型、依次评估两种模式并输出对比报告（T5 对比门禁，仅帮助文档）"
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
    if args.corpus == "news" and args.mode == "both":
        # 新闻评测只跑单模式：T5 的「混合不劣于纯向量」对比门禁只对帮助文档定义
        parser.error("--mode both 只支持帮助文档语料；新闻评测请用单模式 --mode vector 或 --mode hybrid")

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

    # 语料准备：help 沿用 T4/T5 的切块与标注集；news 用 evals/rag/news/ 的 fixture 语料与 qrels（T7）。
    # 两边都要「库内行数/ID 与语料一一对应」，否则召回指标评的不是全量语料，直接按门禁失败处理。
    search_options: dict[str, object] = {}
    if args.corpus == "news":
        news_set = NEWS_SETS[args.news_set]
        corpus_file, queries_file, baseline_news = news_set.corpus_file, news_set.queries_file, news_set.baseline_chunks
        try:
            news_corpus = load_corpus(corpus_file)
            queries = load_news_queries(queries_file)
        except (OSError, ValueError) as exc:
            print(f"错误：读取新闻语料或标注集失败：{exc}", file=sys.stderr)
            return 1
        news_chunks = chunk_news(news_corpus)
        lint_errors = lint_news(queries, news_corpus)
        if lint_errors:
            print("错误：新闻标注集 lint 未通过：" + "；".join(lint_errors), file=sys.stderr)
            return 1
        if len(news_chunks) != baseline_news:
            print(
                f"提醒：新闻语料可入库 {len(news_chunks)} 个块（基线 {baseline_news} 条）："
                "条数变了，新闻拒答阈值需要重新标定。",
                file=sys.stderr,
            )
        try:
            db_news_ids = news_chunk_ids(db_url)
        except SearchError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 1
        except (psycopg.Error, OSError) as exc:
            print(f"错误：连接向量库失败：{_redact(str(exc), db_url)}", file=sys.stderr)
            return 1
        expected_ids = {chunk.id for chunk in news_chunks}
        if db_news_ids != expected_ids:
            missing = sorted(expected_ids - db_news_ids)
            extra = sorted(db_news_ids - expected_ids)
            # 修复指引要能照着执行：多出来的行（例如换了另一份新闻语料）upsert 删不掉，要先清掉再入库
            steps = "先运行 python -m app.rag.migrate 建表，"
            if extra:
                steps += "再删掉库里的旧新闻行（delete from rag.chunk where source like 'news:%'），"
            steps += f"然后 python -m app.rag.news_ingest --fixture {_display_path(corpus_file)} 按 id 幂等入库"
            print(
                f"错误：库内 source like 'news:%' 的行与新闻语料（--news-set {args.news_set}）不一致"
                f"（缺 {len(missing)} 条、多 {len(extra)} 条）：{steps}"
                f"（门禁不通过）。缺: {missing[:5]} 多: {extra[:5]}",
                file=sys.stderr,
            )
            return 1
        chunks_count = len(news_chunks)
        chunks_in_db = len(db_news_ids)
        # 新闻评测同样用 SQL 级 source_prefix 限定语料：只检索 source like 'news:%' 的行，
        # 帮助文档块不参与候选（帮助文档默认评测不传这些参数，行为不变）。
        search_options = {
            "corpus": "news",
            "search_source_prefix": NEWS_SOURCE_PREFIX,
        }
        config_min_score = settings.rag_min_score_news
    else:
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
        chunks_count = len(chunks)
        config_min_score = settings.rag_min_score_help
        # 库里有新闻行时，help 评测要隔离新闻语料：search() 的 corpus 只选阈值、不按语料过滤，
        # 混排会把新闻块排进帮助文档候选，而且混合模式的 BM25 语料/IDF 会被新闻行带偏。
        # 用 SQL 级 source_prefix="docs/help/" 只检索帮助文档语料；纯帮助文档库不传参数，
        # 行为与 T4/T5 完全一致。
        try:
            news_rows = len(news_chunk_ids(db_url))
        except SearchError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 1
        except (psycopg.Error, OSError) as exc:
            print(f"错误：连接向量库失败：{_redact(str(exc), db_url)}", file=sys.stderr)
            return 1
        if news_rows:
            search_options = {"search_source_prefix": HELP_SOURCE_PREFIX}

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
    # both：同一进程只加载一次模型，依次评两种模式（避免重复加载/重复读标注集）
    selected_modes = ["vector", "hybrid"] if args.mode == "both" else [args.mode]
    reports: dict[str, Report] = {}
    for retrieval_mode in selected_modes:
        print(
            f"开跑（{MODE_LABELS[retrieval_mode]}）：开发集 {len(dev_queries)} 条、"
            f"留出集 {len(holdout_queries)} 条，排名深度 {args.k}…",
            file=sys.stderr,
            flush=True,
        )
        started = time.perf_counter()
        try:
            dev_scored = collect(
                dev_queries,
                db_url=db_url,
                encoder=encoder,
                rank_depth=args.k,
                mode=retrieval_mode,
                **search_options,
            )
            holdout_scored = collect(
                holdout_queries,
                db_url=db_url,
                encoder=encoder,
                rank_depth=args.k,
                mode=retrieval_mode,
                **search_options,
            )
        except SearchError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 1
        except (psycopg.Error, OSError) as exc:
            print(f"错误：检索失败：{_redact(str(exc), db_url)}", file=sys.stderr)
            return 1
        eval_s = time.perf_counter() - started
        reports[retrieval_mode] = build_report(
            chunks=chunks_count,
            chunks_in_db=chunks_in_db,
            model=model_name,
            dim=settings.rag_embedding_dim,
            model_load_s=model_load_s,
            dev_scored=dev_scored,
            holdout_scored=holdout_scored,
            eval_s=eval_s,
            config_min_score=config_min_score,
            mode=retrieval_mode,
            corpus=args.corpus,
            news_set=args.news_set,
        )

    if args.mode == "both":
        vector_report, hybrid_report = reports["vector"], reports["hybrid"]
        comparison = compare_modes(vector_report, hybrid_report)
        print(render_comparison(vector_report, hybrid_report, comparison))
        if args.out:
            try:
                write_comparison_report(args.out, vector_report, hybrid_report, comparison)
            except OSError as exc:
                print(f"错误：报告写入 {args.out} 失败：{exc}", file=sys.stderr)
                return 1
            print(f"报告已写入 {args.out}", file=sys.stderr)
        failures = [
            f"D8（纯向量）：{failure}" for failure in vector_report.gate_failures
        ] + [f"T5 对比：{failure}" for failure in comparison.failures]
        if failures:
            print(f"门禁未通过：{'；'.join(failures)}", file=sys.stderr)
            return 1
        print(
            "门禁通过（D8：纯向量开发集 R@5 ≥ 96.0%、MRR@10 ≥ 0.90、拒答拦截 ≥ 80%；"
            f"T5：混合模式开发集 R@5、MRR@10 相对纯向量下降 ≤ "
            f"{HYBRID_MAX_REGRESSION * 100:g} 个百分点，"
            "两模式留出集方向一致）",
            file=sys.stderr,
        )
        return 0

    report = reports[args.mode]
    print(render_markdown(report))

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
    mode_note = "" if args.mode == "vector" else f"（{MODE_LABELS[args.mode]}）"
    corpus_note = "" if args.corpus == "help" else f"（{CORPUS_LABELS[args.corpus]}语料）"
    print(
        f"门禁通过{corpus_note}{mode_note}"
        "（D8：开发集 R@5 ≥ 96.0%、MRR@10 ≥ 0.90、拒答拦截 ≥ 80%）",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
