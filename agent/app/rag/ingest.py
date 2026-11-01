"""帮助文档入库：切块 → 编码 → 幂等写入 rag.chunk（docs/agent/p2-rag-plan.md §4.1、§5 T3、D3）。

显式 CLI，不进服务启动流程（D3，避免启动时依赖模型下载）：

    # 生产 / CI：连接串只走环境变量 RAG_DB_URL
    RAG_DB_URL=postgresql://kurumi:kurumi@localhost:5433/kurumi python -m app.rag.ingest
    RAG_DB_URL=... python -m app.rag.ingest --rebuild          # 清空后全量重建
    RAG_DB_URL=... python -m app.rag.ingest --source docs/help/trading.md   # 只更新一篇（可重复）

写法约定：

- 切块与标注集同源：直接调用 evals.retrieval.load_chunks()，不另写一套切块（避免指标与线上不一致）；
- 入库文本用 Chunk.context（「文件标题 > 节标题」+ 正文），title 列存「文件标题 > 节标题」，
  source 列是 docs/help/<文件名>.md（块 ID 是「文件名#节 ID」，见 evals/retrieval 与 docs/help/README.md）；
- 按 id 幂等 upsert（on conflict (id) do update）：文档改了就重编码并更新，重跑不会重复；
- 整个入库在同一个事务里（--rebuild 的 delete 也在里面）：失败整体回滚，不会留下半套数据，也不会在重建失败时丢旧数据；
- 连接串取 RagSettings.rag_db_url（RAG_DB_URL），缺失时清晰报错并退出非 0。
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from pydantic import ValidationError

from app.config import RagSettings
from app.rag.encoder import DEFAULT_BATCH_SIZE, EmbeddingEncoder, SentenceTransformerEncoder
from app.rag.migrate import ConfigError, _redact, default_db_url
from evals.retrieval import Chunk, load_chunks

# 帮助文档的 source 前缀：块 ID 是「文件名#节 ID」，source = docs/help/<文件名>.md
SOURCE_PREFIX = "docs/help"

# 编码进度回调：(已完成, 总数)
ProgressCallback = Callable[[int, int], None]

# 按 id 幂等：重跑更新文本、向量和更新时间，不会插出第二行（§4.1「upsert 按 id 幂等」）
_UPSERT_SQL = """
insert into rag.chunk (id, source, title, body, embedding)
values (%s, %s, %s, %s, %s)
on conflict (id) do update set
    source = excluded.source,
    title = excluded.title,
    body = excluded.body,
    embedding = excluded.embedding,
    updated_at = now()
"""


class IngestError(Exception):
    """入库失败（配置/数据/库状态问题）。message 直接给用户看，不能带连接串密码。"""


class NoChunksError(IngestError):
    """没有可入库的块（--source 过滤后为空，或帮助文档目录为空）。"""


@dataclass(frozen=True)
class IngestStats:
    """一次入库的数字：源块数、编码耗时、新增/更新行数（CLI 打印与测试断言都用它）。"""

    model_name: str
    dim: int
    model_import_s: float | None
    model_load_s: float | None
    total_chunks: int      # 帮助文档全部块
    source_chunks: int     # 本次处理（按 --source 过滤后）
    encoded: int
    encode_s: float
    inserted: int
    updated: int
    cleared: bool

    @property
    def written(self) -> int:
        return self.inserted + self.updated

    @property
    def ms_per_chunk(self) -> float:
        return self.encode_s * 1000 / self.encoded if self.encoded else 0.0


def source_for(chunk_id: str) -> str:
    """块 ID（文件名#节 ID）→ source 列（docs/help/文件名.md）。"""
    file_stem, sep, _ = chunk_id.partition("#")
    if not sep or not file_stem:
        raise ValueError(f"块 ID 格式不对（应为「文件名#节 ID」）：{chunk_id}")
    return f"{SOURCE_PREFIX}/{file_stem}.md"


def chunk_title(chunk: Chunk) -> str:
    """title 列：「文件标题 > 节标题」，与 Chunk.context 的第一行一致。"""
    return f"{chunk.doc_title} > {chunk.title}"


def _as_patterns(sources: tuple[str, ...] | list[str]) -> list[str]:
    """规范化 --source：去掉首尾空白和结尾斜杠；空白或只有 / 的前缀报错，不能悄悄当成「全量」。"""
    patterns: list[str] = []
    for source in sources:
        pattern = source.strip().rstrip("/")
        if not pattern:
            raise ValueError(f"--source 不能是空字符串或只有 /：{source!r}")
        patterns.append(pattern)
    return patterns


def _source_matches(source: str, pattern: str) -> bool:
    """--source 匹配：精确文件名、省略 .md 的文件名、或目录前缀；文件名必须整段对上。

    例：docs/help/trading 匹配 docs/help/trading.md，但不匹配 docs/help/trading-advanced.md 或
    docs/help/trading2.md；docs/help 匹配该目录下全部文件。
    """
    if source == pattern or source == f"{pattern}.md":
        return True
    return source.startswith(f"{pattern}/")


def select_chunks(chunks: dict[str, Chunk], sources: tuple[str, ...] | list[str] = ()) -> list[Chunk]:
    """按 source 过滤块；不传 sources 表示全量。按块 ID 排序，保证输出稳定。"""
    ordered = [chunks[chunk_id] for chunk_id in sorted(chunks)]
    patterns = _as_patterns(sources)
    if not patterns:
        return ordered
    return [chunk for chunk in ordered if any(_source_matches(source_for(chunk.id), p) for p in patterns)]


def _no_chunks_message(sources: tuple[str, ...] | list[str]) -> str:
    if sources:
        return (
            f"没有块匹配 --source {list(sources)}：source 是 docs/help/<文件名>.md，"
            "可以只写到文件名前缀，例如 docs/help/trading.md 或 docs/help/trading"
        )
    return f"帮助文档里没有可入库的块：检查 {SOURCE_PREFIX}/*.md 是否按 docs/help/README.md 的约定写了节注释"


def encode_chunks(
    encoder: EmbeddingEncoder,
    chunks: list[Chunk],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    on_batch: ProgressCallback | None = None,
) -> list[tuple[Chunk, list[float]]]:
    """按 batch_size 分批编码；每批校验向量条数与维度，返回 [(块, 向量)]。"""
    if batch_size < 1:
        raise ValueError("batch_size 必须大于 0")
    pending: list[tuple[Chunk, list[float]]] = []
    total = len(chunks)
    for start in range(0, total, batch_size):
        batch = chunks[start : start + batch_size]
        try:
            vectors = encoder.encode([chunk.context for chunk in batch], batch_size=batch_size)
        except RuntimeError as exc:
            # 带批次和块范围，main 能给出可读错误（否则只看到模型内部的 RuntimeError）
            first, last = start + 1, start + len(batch)
            raise IngestError(
                f"编码第 {first}–{last} 块失败（第 {start // batch_size + 1} 批，batch_size={batch_size}）：{exc}"
            ) from exc
        if len(vectors) != len(batch):
            raise IngestError(f"编码器返回 {len(vectors)} 个向量，本批有 {len(batch)} 块")
        for chunk, vector in zip(batch, vectors, strict=True):
            if len(vector) != encoder.dim:
                raise IngestError(
                    f"块 {chunk.id} 的向量维度是 {len(vector)}，配置的维度是 {encoder.dim}"
                    "（改维度要同步改 rag.chunk.embedding 的列宽）"
                )
            pending.append((chunk, vector))
        if on_batch is not None:
            on_batch(min(start + batch_size, total), total)
    return pending


def _check_schema(conn: psycopg.Connection) -> None:
    """建表是独立入口（python -m app.rag.migrate），这里缺表/扩展时给可操作的报错。"""
    if conn.execute("select to_regclass('rag.chunk')").fetchone()[0] is None:
        raise IngestError("向量表 rag.chunk 不存在：先运行 python -m app.rag.migrate 建表")
    if conn.execute("select 1 from pg_extension where extname = 'vector'").fetchone() is None:
        raise IngestError("向量库没有 vector 扩展：先运行 python -m app.rag.migrate 建表（依赖 pgvector）")


def write_chunks(
    conn: psycopg.Connection,
    pending: list[tuple[Chunk, list[float]]],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    rebuild: bool = False,
) -> tuple[int, int, bool]:
    """在一个事务里写一批/整体；返回 (新增行数, 更新行数, 是否清空过表)。

    调用方负责事务边界（psycopg 连接的上下文在成功时提交、异常时回滚）。--rebuild 的 delete 也在这个
    事务里：重建中途失败会回滚，旧数据还在。先查本批已存在的 id 再 upsert，统计「新增 / 更新」。
    """
    if batch_size < 1:
        raise ValueError("batch_size 必须大于 0")
    if rebuild and not pending:
        # 空库清表没有意义，还会把别的 source 的数据删掉：直接拒绝
        raise IngestError("没有可写入的块，拒绝清空 rag.chunk（--rebuild 需要至少一个块）")
    cleared = False
    if rebuild:
        conn.execute("delete from rag.chunk")
        cleared = True
    inserted = updated = 0
    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        ids = [chunk.id for chunk, _ in batch]
        existing = {row[0] for row in conn.execute("select id from rag.chunk where id = any(%s)", (ids,))}
        rows = [
            (chunk.id, source_for(chunk.id), chunk_title(chunk), chunk.context, Vector(vector))
            for chunk, vector in batch
        ]
        with conn.cursor() as cur:
            cur.executemany(_UPSERT_SQL, rows)
        batch_updated = len(existing & set(ids))
        updated += batch_updated
        inserted += len(ids) - batch_updated
    return inserted, updated, cleared


def ingest(
    db_url: str,
    *,
    encoder: EmbeddingEncoder,
    rebuild: bool = False,
    sources: tuple[str, ...] | list[str] = (),
    batch_size: int = DEFAULT_BATCH_SIZE,
    help_dir: Path | None = None,
    chunks: dict[str, Chunk] | None = None,
    on_batch: ProgressCallback | None = None,
) -> IngestStats:
    """切块 → 编码 → 一个事务里幂等写入 rag.chunk；返回统计（数量与耗时）。

    连接串由调用方解析（CLI 取 RAG_DB_URL）。编码在事务外先做完：编码失败不会碰库；
    写库失败整体回滚（含 --rebuild 的 delete）。

    chunks：已经读取好的全部帮助文档块。CLI 预检时读一次、把同一份数据传进来，避免二次解析
    （TOCTOU：两次读取之间文件可能被改，导致预检与实际入库的块不一致）；不传则按 help_dir 现读。
    """
    all_chunks = chunks if chunks is not None else (load_chunks(help_dir) if help_dir is not None else load_chunks())
    selected = select_chunks(all_chunks, sources)
    if not selected:
        raise NoChunksError(_no_chunks_message(sources))

    started = time.perf_counter()
    pending = encode_chunks(encoder, selected, batch_size=batch_size, on_batch=on_batch)
    encode_s = time.perf_counter() - started

    with psycopg.connect(db_url) as conn:
        _check_schema(conn)
        register_vector(conn)
        inserted, updated, cleared = write_chunks(
            conn, pending, batch_size=batch_size, rebuild=rebuild
        )

    return IngestStats(
        model_name=encoder.model_name,
        dim=encoder.dim,
        model_import_s=getattr(encoder, "import_s", None),
        model_load_s=getattr(encoder, "load_s", None),
        total_chunks=len(all_chunks),
        source_chunks=len(selected),
        encoded=len(pending),
        encode_s=encode_s,
        inserted=inserted,
        updated=updated,
        cleared=cleared,
    )


def _print_progress(done: int, total: int) -> None:
    print(f"编码 {done}/{total}", file=sys.stderr, flush=True)


def _print_stats(stats: IngestStats, batch_size: int) -> None:
    timings = []
    if stats.model_import_s is not None:
        timings.append(f"依赖 import {stats.model_import_s:.2f} s")
    if stats.model_load_s is not None:
        timings.append(f"加载 {stats.model_load_s:.2f} s")
    # 只有真实模型才有 import/加载耗时；fake encoder 没有这些数字，不要打「float32，CPU」误导
    timing_text = f"（{'，'.join(timings)}，float32，CPU）" if timings else ""
    if stats.cleared:
        print("重建：已清空 rag.chunk（同一事务，失败回滚）")
    print(f"模型：{stats.model_name}{timing_text}")
    print(f"源 chunk：{stats.total_chunks} 块，本次处理 {stats.source_chunks} 块")
    print(f"编码：{stats.encoded} 块，{stats.encode_s:.2f} s，{stats.ms_per_chunk:.1f} ms/块（batch {batch_size}）")
    print(f"写入：新增 {stats.inserted} 行，更新 {stats.updated} 行，共 {stats.written} 行")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.rag.ingest",
        description="帮助文档切块 → 编码 → 幂等写入 rag.chunk（docs/agent/p2-rag-plan.md §5 T3）",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="先清空 rag.chunk 再全量重建（与写入同一事务，失败回滚保留旧数据）",
    )
    parser.add_argument(
        "--source",
        action="append",
        default=[],
        metavar="PATH",
        help="只处理匹配的 source 前缀（如 docs/help/trading.md 或 docs/help/trading），可重复；默认全量",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        metavar="N",
        help=f"编码与写库每批多少块，默认 {DEFAULT_BATCH_SIZE}",
    )
    parser.add_argument(
        "--model",
        metavar="PATH",
        help="向量模型名或本地模型目录，默认取 RAG_EMBEDDING_MODEL（Qwen/Qwen3-Embedding-0.6B）",
    )
    args = parser.parse_args(argv)
    if args.batch_size < 1:
        parser.error("--batch-size 必须大于 0")
    # --rebuild 会清空整个 rag.chunk，--source 只处理匹配到的文件：一起用会把其它文件的数据删掉，直接拒绝
    if args.rebuild and args.source:
        parser.error(
            "--rebuild 会清空整个 rag.chunk，不能和 --source 一起用："
            "全量重建用 --rebuild，按文件增量更新用 --source"
        )
    try:
        sources = _as_patterns(args.source)
    except ValueError as exc:
        parser.error(str(exc))

    # 先校验配置与数据，再加载模型：缺 RAG_DB_URL 或 --source 没有匹配块时不必等模型加载
    try:
        db_url = default_db_url()
    except ConfigError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if not db_url:
        print(
            "错误：没有配置向量库连接串。请设置环境变量 RAG_DB_URL（见 docs/development.md 的 RAG 一节），"
            "并先运行 python -m app.rag.migrate 建表。",
            file=sys.stderr,
        )
        return 2
    try:
        settings = RagSettings()  # default_db_url() 已校验过一次；这里取模型名与维度，仍按配置错误处理
    except ValidationError as exc:
        print(f"错误：RAG 配置无效：{exc}", file=sys.stderr)
        return 2
    try:
        all_chunks = load_chunks()
    except (OSError, ValueError) as exc:
        print(f"错误：读取帮助文档失败：{exc}", file=sys.stderr)
        return 1
    if not select_chunks(all_chunks, sources):
        print(f"错误：{_no_chunks_message(sources)}", file=sys.stderr)
        return 2

    model_name = args.model or settings.rag_embedding_model
    print(f"加载向量模型 {model_name}（CPU，float32）…", file=sys.stderr, flush=True)
    try:
        encoder = SentenceTransformerEncoder(
            model_name, dim=settings.rag_embedding_dim, batch_size=args.batch_size
        )
    except (RuntimeError, ValueError, OSError) as exc:
        # OSError：本地模型目录不存在/读不了；RuntimeError：缺 rag extra、dtype/维度不符
        print(f"错误：加载向量模型失败：{exc}", file=sys.stderr)
        return 1

    try:
        stats = ingest(
            db_url,
            encoder=encoder,
            rebuild=args.rebuild,
            sources=sources,
            batch_size=args.batch_size,
            chunks=all_chunks,
            on_batch=_print_progress,
        )
    except IngestError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    except (psycopg.Error, OSError) as exc:
        print(f"错误：入库失败：{_redact(str(exc), db_url)}", file=sys.stderr)
        return 1
    _print_stats(stats, args.batch_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
