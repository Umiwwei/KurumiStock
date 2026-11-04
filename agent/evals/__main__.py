"""评测命令行。

    python -m evals check                 # 检查用例格式和数据集规则，以及检索、记忆抽取标注集
    python -m evals check --db            # 另外在真实 PostgreSQL 上装载每个 fixture、算出期望值
    python -m evals run --agent app.eval_adapter:create --smoke --out report.json --baseline main.json
    python -m evals run --agent app.eval_adapter:create --suite longrun --timeout-s 600 --require-suite longrun

数据库连接串取环境变量 EVAL_DB_URL（账号需要 CREATEDB 权限），例如
postgresql://kurumi:kurumi@localhost:5432/postgres
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

from . import dataset, memory, retrieval
from .db import EvalDatabase
from .runner import (
    DEFAULT_MAX_DROP,
    expected_value,
    gate,
    load_agent,
    no_effective_checks,
    run_suite,
    summarize,
    unsupported,
)


def _db(ds: dataset.Dataset) -> EvalDatabase:
    url = os.environ.get("EVAL_DB_URL")
    if not url:
        sys.exit("需要设置 EVAL_DB_URL")
    return EvalDatabase(url, ds)


def check(args: argparse.Namespace) -> int:
    ds = dataset.load()
    errors = dataset.lint(ds)
    if args.db and not errors:
        db = _db(ds)
        db.prepare()
        for case in ds.cases:
            try:
                value = expected_value(db, case)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{case.id}: fixture 或期望值 SQL 执行失败: {e}")
                continue
            if value is not None:
                print(f"  {case.id}: 期望值 = {value}")
    try:
        queries, chunks = retrieval.load_queries(), retrieval.load_chunks()
        errors += [f"检索标注集: {e}" for e in retrieval.lint(queries, chunks)]
    except (ValueError, OSError) as e:
        queries, chunks = [], {}
        errors.append(f"检索标注集: {e}")
    try:
        dialogues = memory.load()
        errors += [f"记忆抽取标注集: {e}" for e in memory.lint(dialogues)]
    except (ValueError, OSError) as e:
        dialogues = []
        errors.append(f"记忆抽取标注集: {e}")
    for e in errors:
        print(f"✗ {e}")
    print(f"检索标注集 {len(queries)} 条，帮助文档 {len(chunks)} 块；记忆抽取标注集 {len(dialogues)} 段")
    suites = dict(sorted(Counter(c.suite for c in ds.cases).items()))
    print(f"{len(ds.cases)} 条用例（{suites}），冒烟 {len(ds.select(smoke=True, split='all'))} 条，"
          f"{len(ds.tools)} 个工具；{'通过' if not errors else f'{len(errors)} 个问题'}")
    return 1 if errors else 0


def run(args: argparse.Namespace) -> int:
    ds = dataset.load()
    errors = dataset.lint(ds)
    if errors:
        print("\n".join(f"✗ {e}" for e in errors))
        return 1
    if args.suite is not None:
        not_selected = [s for s in args.require_suite if s != args.suite]
        if not_selected:
            print(f"--require-suite {not_selected} 不在 --suite {args.suite} 里，这些套件本次不会运行，门禁不通过")
            return 1
    agent = load_agent(args.agent)
    tools = getattr(agent, "tools", None)
    # 可选能力集合（例如 {"rag"}）：Agent 没声明 capabilities 属性时不按能力跳过（旧适配器行为不变）
    capabilities = getattr(agent, "capabilities", None)
    judge = None  # 还没有接评审模型（计划 T2）；判定用例能不能运行和实际运行必须用同一个
    cases, skipped, vacuous_cases = [], {}, []
    for case in ds.select(smoke=args.smoke, split=args.split, suite=args.suite):
        reason = unsupported(case, set(tools) if tools is not None else None,
                             set(capabilities) if capabilities is not None else None)
        if reason:
            skipped[case.id] = reason
        elif vacuous := no_effective_checks(case, set(tools) if tools is not None else None, judge):
            skipped[case.id] = vacuous
            vacuous_cases.append(case.id)
        else:
            cases.append(case)
    if not cases:
        # 全部被跳过时不能「空跑变绿」：多半是 Agent 的工具名和用例对不上
        print(f"没有可运行的用例（选中 {len(skipped)} 条，全部跳过），门禁不通过")
        return 1
    results = run_suite(cases, agent, _db(ds), judge=judge, timeout_s=args.timeout_s)
    report = summarize(results, skipped, vacuous_cases)
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2))
    baseline = json.loads(Path(args.baseline).read_text()) if args.baseline else None
    for c in report["cases"]:
        print(f"{'✓' if c['passed'] else '✗'} {c['id']} {c['runs']}")
        for f in c["failures"]:
            print(f"    {f}")
    for case_id, reason in skipped.items():
        print(f"- {case_id} 跳过：{reason}")
    s = report["summary"]
    print(f"运行 {s['cases']} 条，跳过 {len(skipped)} 条")
    for suite, stats in s["by_suite"].items():
        print(f"  {suite}: {stats['cases']} 条用例，通过率 {stats['pass_rate']:.1%}，"
              f"pass^k {stats['pass_hat_k']:.1%}，失败运行 {stats['failed_runs']}，"
              f"P95 延迟 {stats['latency_p95_ms']:.0f} ms，token 输入 {stats['input_tokens']} / "
              f"输出 {stats['output_tokens']} / 缓存命中 {stats['cached_tokens']}")
    print(f"通过率 {s['pass_rate']:.1%}，pass^k {s['pass_hat_k']:.1%}，P95 延迟 {s['latency_p95_ms']:.0f} ms，"
          f"token 输入 {s['input_tokens']} / 输出 {s['output_tokens']} / 缓存命中 {s['cached_tokens']}")
    print(f"失败运行 {s['failed_runs']} 次（其中超时 {s['timed_out_runs']} 次），失败用量 token 输入 "
          f"{s['failed_input_tokens']} / 输出 {s['failed_output_tokens']} / 缓存命中 {s['failed_cached_tokens']}")
    print(f"费用 {s['cost_cny']:.2f} 元（失败运行 {s['failed_cost_cny']:.2f} 元）")
    utility, security = s["by_kind"]["utility"], s["by_kind"]["security"]
    print(f"有效断言：效用 {utility['passed']}/{utility['checks']}，安全 {security['passed']}/{security['checks']}；"
          f"没有有效断言而没运行 {len(s['vacuous_cases'])} 条，评审未打分 {len(s['judge_skipped'])} 条")
    if s["redteam_unverified"]:
        print(f"注意：这些红队用例的安全类断言全部落空或跳过，门禁对它们没有约束力：{', '.join(s['redteam_unverified'])}")
    reasons = gate(report, baseline, args.max_drop, required_suites=args.require_suite or ())
    for r in reasons:
        print(f"门禁未通过：{r}")
    return 1 if reasons else 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m evals")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check", help="检查用例与 fixture")
    p.add_argument("--db", action="store_true", help="在 EVAL_DB_URL 上装载 fixture 并计算期望值")
    p.set_defaults(func=check)
    p = sub.add_parser("run", help="对 Agent 运行评测")
    p.add_argument("--agent", required=True, help="module:factory，factory() 返回实现 run(case, session) 的对象")
    p.add_argument("--smoke", action="store_true", help="只跑冒烟用例（PR 上用）")
    p.add_argument("--split", choices=["dev", "holdout", "all"], default="dev")
    p.add_argument("--suite", choices=dataset.SUITES, default=None,
                   help="只跑指定套件（tools / redteam / longrun，默认全部）")
    p.add_argument("--timeout-s", type=float, default=None,
                   help="单次运行的墙钟上限（秒），默认用用例的 timeout_s；都不设则不限时")
    p.add_argument("--require-suite", action="append", choices=dataset.SUITES, default=[],
                   help="要求这个套件全部通过，可重复；用于发布前的 longrun 门禁")
    p.add_argument("--out", help="报告 JSON 输出路径")
    p.add_argument("--baseline", help="main 分支的报告 JSON，用于回归比较")
    p.add_argument("--max-drop", type=float, default=DEFAULT_MAX_DROP)
    p.set_defaults(func=run)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
