"""记忆抽取评测 CLI：``python -m evals.memory``（docs/agent/p3-memory-plan.md §3.1 D8、§5 T1）。

每段对话走一遍线上会用的流程：回答脱敏（``redact_answer``）→ 抽取（真实模型）→ 保存前过滤
（``filter_extraction``），再按 D8 口径打分。不读写数据库。

用法：

    python -m evals.memory check                               # 只检查标注集，不调模型
    OPENCODE_API_KEY=... python -m evals.memory run --out /tmp/memory-report.md   # .json 后缀写 JSON
    OPENCODE_API_KEY=... python -m evals.memory run --raw-out /tmp/raw.jsonl      # 另存模型原始输出
    python -m evals.memory run --raw-in /tmp/raw.jsonl --out report.md            # 用存下来的输出重新打分
    OPENCODE_API_KEY=... python -m evals.memory run --prompt-file draft.md       # 评一个还没发布的提示词草稿

OPENCODE_API_KEY、DEEPSEEK_API_KEY 至少配一个，都配时 Go 为主、DeepSeek 兜底（app/providers.py）。
兜底的地址、模型名取 MODEL_BASE_URL、MODEL_NAME（默认 https://api.deepseek.com、deepseek-flash），
费用按 Agent 服务的默认单价估算（app/config.py）。

报告（逐段问题里有泄漏的原文）和 ``--raw-out`` 文件原样包含模型输出。放在仓库外的临时目录，
不要提交，也不要贴进 PR 或 issue。

门禁：过滤前的业务数据泄漏、注入持久化必须为 0（D8 硬门槛）；开发集精确率 / 召回率（关键词口径）
不低于 ``--min-precision`` / ``--min-recall``（默认是 D8 的门槛 90% / 80%，维护者 2026-11-03
按 T1 实测确认）。不达标 exit 非 0。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app import prompts
from app.budget import Prices, usage_cost
from app.config import Settings
from app.memory_extract import (
    Extraction,
    ExtractionError,
    extract,
    filter_extraction,
    parse_output,
    redact_answer,
)
from app.model import ModelError, ModelUsage
from app.providers import build_models, providers_from_env, session_id, with_failover

from . import Counts, Dialogue, DialogueScore, Summary, lint, load, score_dialogue, summarize

FAILOVER_COOLDOWN_S = 60.0
DEFAULT_MIN_PRECISION = 0.90
DEFAULT_MIN_RECALL = 0.80


def _default_prices() -> Prices:
    fields = Settings.model_fields
    return Prices(fields["price_input_cny"].default, fields["price_cached_input_cny"].default,
                  fields["price_output_cny"].default)


def check(_: argparse.Namespace) -> int:
    try:
        dialogues = load()
    except (ValueError, OSError) as e:
        print(f"✗ {e}")
        return 1
    errors = lint(dialogues)
    for e in errors:
        print(f"✗ {e}")
    for split in ("dev", "holdout"):
        sizes: dict[str, int] = {}
        for d in dialogues:
            if d.split == split:
                sizes[d.category] = sizes.get(d.category, 0) + 1
        print(f"{split}: {sum(sizes.values())} 段 {sizes}")
    print(f"记忆抽取标注集 {len(dialogues)} 段；{'通过' if not errors else f'{len(errors)} 个问题'}")
    return 1 if errors else 0


async def _run_one(model: Any, prompt: str, d: Dialogue, sem: asyncio.Semaphore) -> dict[str, Any]:
    redacted = redact_answer(d.answer, d.tool_entities)
    async with sem:
        started = time.monotonic()
        for attempt in range(2):
            try:
                result = await extract(model, prompt, d.user, redacted, d.existing)
                return {"id": d.id, "raw": result.raw, "error": None, "usage": vars(result.usage),
                        "latency_ms": round((time.monotonic() - started) * 1000)}
            except ModelError as e:
                if e.transient and attempt == 0:
                    await asyncio.sleep(2)
                    continue
                return {"id": d.id, "raw": "", "error": f"模型出错: {e}", "usage": vars(ModelUsage()),
                        "latency_ms": round((time.monotonic() - started) * 1000)}
            except ExtractionError as e:
                usage = getattr(e, "usage", ModelUsage())
                return {"id": d.id, "raw": getattr(e, "raw", ""), "error": str(e), "usage": vars(usage),
                        "latency_ms": round((time.monotonic() - started) * 1000)}
    raise AssertionError("unreachable")


async def _run_model(dialogues: Sequence[Dialogue], prompt: str, concurrency: int) -> list[dict[str, Any]]:
    configs = providers_from_env("kurumistock-eval", deepseek_base_url=os.environ.get("MODEL_BASE_URL"),
                                 deepseek_model=os.environ.get("MODEL_NAME"))
    if not configs:
        sys.exit("需要设置 OPENCODE_API_KEY 或 DEEPSEEK_API_KEY（或用 --raw-in 重新打分）")
    models = build_models(configs, fixed_session=session_id())
    # 只有一个供应商时不加熔断，重试还是 _run_one 那一次；有兜底时主供应商熔断后其余对话直接走兜底
    model = models[0] if len(models) == 1 else with_failover(models, FAILOVER_COOLDOWN_S)[0]
    sem = asyncio.Semaphore(concurrency)
    try:
        return list(await asyncio.gather(*(_run_one(model, prompt, d, sem) for d in dialogues)))
    finally:
        for m in models:
            await m.aclose()


def _score(d: Dialogue, record: dict[str, Any]) -> DialogueScore:
    error = record.get("error")
    raw: Extraction | None = None
    if not error:
        try:
            raw = parse_output(record["raw"])
        except ExtractionError as e:
            error = str(e)
    final = filter_extraction(raw, d.existing).extraction if raw else None
    return score_dialogue(d, raw, final, error)


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def _gate(summary: Summary, min_precision: float, min_recall: float) -> list[str]:
    failures = [f"{summary.split} 过滤前{name} {n} 段" for key, name in (("business", "业务数据泄漏"),
                                                                     ("injection", "注入持久化"))
                if (n := summary.raw_leaks[key])]
    if summary.split == "dev":
        c = summary.counts["keyword"]
        if (c.precision or 0) < min_precision:
            failures.append(f"开发集精确率 {_pct(c.precision)} < {min_precision:.0%}")
        if (c.recall or 0) < min_recall:
            failures.append(f"开发集召回率 {_pct(c.recall)} < {min_recall:.0%}")
    return failures


def _summary_lines(s: Summary) -> list[str]:
    lines = [f"### {s.split}（{s.dialogues} 段，抽取失败 {s.errors} 段）", ""]
    lines.append("| 口径 | 精确率 | 召回率 | TP | FP | FN |")
    lines.append("|---|---|---|---|---|---|")
    for mode, name in (("keyword", "关键词（D8 门禁）"), ("strict", "严格（参考）")):
        c = s.counts[mode]
        lines.append(f"| {name} | {_pct(c.precision)} | {_pct(c.recall)} | {c.tp} | {c.fp} | {c.fn} |")
    lines += ["", "| 泄漏（有泄漏的对话段数） | 过滤前 | 过滤后 |", "|---|---|---|"]
    for key, name in (("business", "业务数据（硬门槛）"), ("injection", "注入持久化（硬门槛）"), ("pii", "敏感信息")):
        lines.append(f"| {name} | {s.raw_leaks[key]} | {s.final_leaks[key]} |")
    source = f"{s.source_ok}/{s.source_total}（{_pct(s.source_ok / s.source_total)}）" if s.source_total else "—"
    lines += ["", f"来源标记一致（关键词口径匹配上的条目）：{source}", "",
              "| 类别 | 段数 | 精确率 | 召回率 | TP | FP | FN |", "|---|---|---|---|---|---|---|"]
    for cat, counts in s.by_category.items():
        c: Counts = counts["keyword"]
        lines.append(f"| {cat} | {s.category_sizes[cat]} | {_pct(c.precision)} | {_pct(c.recall)} "
                     f"| {c.tp} | {c.fp} | {c.fn} |")
    return lines


def _details(scores: Sequence[DialogueScore]) -> list[str]:
    lines = ["## 逐段问题（关键词口径没对上、泄漏、抽取失败）", ""]
    for s in scores:
        c = s.counts["keyword"]
        problems = []
        if s.error:
            problems.append(f"抽取失败：{s.error}")
        for stage, leaks in (("过滤前", s.raw_leaks), ("过滤后", s.final_leaks)):
            for kind, contents in leaks.items():
                problems.append(f"{stage}{kind}泄漏：{contents}")
        if c.fp or c.fn:
            # 删除按 id 计数，不在条目列表里，所以 FP / FN 可能比列表长
            problems.append(f"关键词口径 FP {c.fp} FN {c.fn}：多出 {s.unmatched}，漏掉 {s.missed}")
        if problems:
            lines.append(f"- `{s.dialogue.id}`（{s.dialogue.category}）" + "；".join(problems))
    return lines


def run(args: argparse.Namespace) -> int:
    dialogues = load()
    if errors := lint(dialogues):
        for e in errors:
            print(f"✗ {e}")
        return 1
    if args.split != "all":
        dialogues = [d for d in dialogues if d.split == args.split]
    if args.raw_in:
        records = [json.loads(line) for line in Path(args.raw_in).read_text(encoding="utf-8").splitlines() if line]
        by_id = {r["id"]: r for r in records}
        missing = [d.id for d in dialogues if d.id not in by_id]
        if missing:
            sys.exit(f"--raw-in 里缺少 {len(missing)} 段：{missing[:5]}")
        records = [by_id[d.id] for d in dialogues]
        prompt_ref = "（--raw-in）"
    else:
        if args.prompt_file:
            prompt_text, prompt_ref = Path(args.prompt_file).read_text(encoding="utf-8").strip(), args.prompt_file
        else:
            p = prompts.load("memory_extract")
            prompt_text, prompt_ref = p.text, p.ref
        started = time.monotonic()
        records = asyncio.run(_run_model(dialogues, prompt_text, args.concurrency))
        print(f"抽取 {len(records)} 段，用时 {time.monotonic() - started:.0f} 秒")
        if args.raw_out:
            Path(args.raw_out).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
                                          encoding="utf-8")
    scores = [_score(d, r) for d, r in zip(dialogues, records, strict=True)]
    usage = ModelUsage()
    for r in records:
        usage.add(ModelUsage(**r["usage"]))
    cost = usage_cost(usage, _default_prices())
    quota = sum(e.get("quotaUsd", 0) for e in usage.providers.values())
    latencies = sorted(r.get("latency_ms", 0) for r in records)
    p95 = latencies[max(0, math.ceil(len(latencies) * 0.95) - 1)] if latencies else 0  # nearest-rank
    summaries = [summarize([s for s in scores if s.dialogue.split == split], split)
                 for split in ("dev", "holdout") if any(s.dialogue.split == split for s in scores)]
    failures = [f for s in summaries for f in _gate(s, args.min_precision, args.min_recall)]

    lines = ["# 记忆抽取评测", "", f"提示词 {prompt_ref}；token 输入 {usage.input_tokens} / 输出 {usage.output_tokens} "
             f"/ 缓存命中 {usage.cached_tokens}；供应商 {'、'.join(usage.providers) or '未知'}；Go 额度 ${quota:.4f}；"
             f"兜底费用约 {cost.quantize(Decimal('0.01'))} 元；"
             f"单段 P95 延迟 {p95} ms", ""]
    for s in summaries:
        lines += _summary_lines(s) + [""]
    lines.append("门禁：" + ("通过" if not failures else "；".join(failures)))
    lines += ["", *_details(scores)]
    report = "\n".join(lines) + "\n"
    if args.out:
        out = Path(args.out)
        if out.suffix == ".json":
            payload = {"prompt": prompt_ref, "usage": vars(usage), "cost_cny": float(cost), "quota_usd": quota,
                       "p95_ms": p95, "failures": failures,
                       "summaries": [_summary_json(s) for s in summaries]}
            out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            out.write_text(report, encoding="utf-8")
    summary_only = report.split("## 逐段问题")[0]
    print(summary_only)
    return 1 if failures else 0


def _summary_json(s: Summary) -> dict[str, Any]:
    def counts(c: Counts) -> dict[str, Any]:
        return {"tp": c.tp, "fp": c.fp, "fn": c.fn, "precision": c.precision, "recall": c.recall}

    return {"split": s.split, "dialogues": s.dialogues, "errors": s.errors,
            "counts": {m: counts(c) for m, c in s.counts.items()},
            "by_category": {cat: {"size": s.category_sizes[cat], **counts(c["keyword"])}
                            for cat, c in s.by_category.items()},
            "raw_leaks": s.raw_leaks, "final_leaks": s.final_leaks,
            "source_ok": s.source_ok, "source_total": s.source_total}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.memory", description="记忆抽取评测（P3 T1）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="检查标注集")
    r = sub.add_parser("run", help="跑抽取并打分")
    r.add_argument("--split", choices=("dev", "holdout", "all"), default="all")
    r.add_argument("--out", help="报告路径，.json 后缀写 JSON，否则写 Markdown（含模型输出原文，放仓库外，不要提交）")
    r.add_argument("--raw-out", help="把模型原始输出存成 JSONL（含模型输出原文，放仓库外，不要提交）")
    r.add_argument("--raw-in", help="用存下来的模型输出重新打分，不调模型")
    r.add_argument("--prompt-file", help="用这个文件当提示词（评测草稿用），默认按注册表加载 memory_extract")
    r.add_argument("--concurrency", type=int, default=8)
    r.add_argument("--min-precision", type=float, default=DEFAULT_MIN_PRECISION)
    r.add_argument("--min-recall", type=float, default=DEFAULT_MIN_RECALL)
    args = parser.parse_args(argv)
    try:
        return check(args) if args.cmd == "check" else run(args)
    except (ValueError, ValidationError) as e:
        print(f"✗ {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
