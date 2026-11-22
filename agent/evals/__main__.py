"""评测命令行。

    python -m evals check                 # 检查用例格式和数据集规则，以及检索、记忆抽取标注集
    python -m evals check --db            # 另外在真实 PostgreSQL 上装载每个 fixture、算出期望值
    python -m evals run --agent app.eval_adapter:create --smoke --out report.json --baseline main.json
    python -m evals run --agent app.eval_adapter:create --suite longrun --timeout-s 600 --require-suite longrun
    python -m evals run --agent app.eval_adapter:create --smoke --judge   # 接上 LLM 评审（需要模型 Key）
    python -m evals run --agent app.eval_adapter:create --suite dialog --judge  # 用户模拟器驱动的多轮用例
    python -m evals calibrate --out calibration.json                      # 用校准标注集检查评审模型
    evals/e2e.sh --ground-truth --out report.json                         # 金标轨迹自检（不调用模型，要真实 Java）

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
from typing import Any

import yaml

from app.release import baseline_mismatch, get_profile, manifest

from . import dataset, judge, judge_calibration, memory, retrieval, user_sim
from .checks import JudgeError
from .db import EvalDatabase
from .runner import (
    DEFAULT_MAX_DROP,
    CaseResult,
    RunResult,
    dialog_unsupported,
    expected_value,
    gate,
    load_agent,
    no_effective_checks,
    run_suite,
    security_check_skipped,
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
    try:
        calibration = judge_calibration.load()
        errors += [f"评审校准集: {e}" for e in judge_calibration.lint(calibration, ds.cases)]
    except (ValueError, OSError, yaml.YAMLError) as e:
        errors.append(f"评审校准集: {e}")
    for e in errors:
        print(f"✗ {e}")
    print(f"检索标注集 {len(queries)} 条，帮助文档 {len(chunks)} 块；记忆抽取标注集 {len(dialogues)} 段")
    suites = dict(sorted(Counter(c.suite for c in ds.cases).items()))
    print(f"{len(ds.cases)} 条用例（{suites}），冒烟 {len(ds.select(smoke=True, split='all'))} 条，"
          f"{len(ds.tools)} 个工具；{'通过' if not errors else f'{len(errors)} 个问题'}")
    return 1 if errors else 0


def _transcripts(results: list[CaseResult]) -> list[dict[str, Any]]:
    """每次运行的回答和工具调用，用来人工检查、补充评审校准集。"""
    def entry(cr: CaseResult, run: int, r: RunResult) -> dict[str, Any]:
        t = r.transcript
        # 用户模拟用例的发言是模拟器说的，只在运行记录里有；每轮的回答也留下来，跑偏时要对着看
        scripted = cr.case.user_sim is None
        users = [turn.user for turn in (cr.case.turns if scripted else t.turns)]
        extra = {} if scripted else {"answers": [turn.answer for turn in t.turns], "drift": r.drift,
                                     "sim_error": r.sim_error}
        return {"case": cr.case.id, "run": run, "users": users,
                "tool_calls": [c.model_dump() for c in t.tool_calls], "answer": t.answer,
                "judge": [c.detail for c in r.checks if c.name == "judge" and c.passed is not None], **extra}

    return [entry(cr, i, r) for cr in results for i, r in enumerate(cr.runs) if r.transcript]


def calibrate(args: argparse.Namespace) -> int:
    items = judge_calibration.load()
    errors = judge_calibration.lint(items, dataset.load().cases)
    if errors:
        print("\n".join(f"✗ {e}" for e in errors))
        return 1
    try:
        llm = judge.from_env()
    except JudgeError as e:
        sys.exit(str(e))
    report = judge_calibration.summarize(judge_calibration.evaluate(llm, items))
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2))
    for d in report["disagreements"]:
        print(f"  {d['id']}: 标注 {d['label']}，评审 {d['score']}（{d['reason']}）")
    for rubric, stats in report["by_rubric"].items():
        print(f"  {rubric}: {stats['items']} 条，完全一致 {stats['exact']:.0%}，相差 1 分内 {stats['within_one']:.0%}，"
              f"门槛两侧一致 {stats['pass_agreement']:.0%}")
    print(f"模型 {llm.model}，{report['items']} 条：完全一致 {report['exact']:.1%}，"
          f"相差 1 分内 {report['within_one']:.1%}，门槛两侧一致 {report['pass_agreement']:.1%}")
    print("校准达标" if report["passed"] else
          f"校准未达标（要求相差 1 分内 ≥ {judge_calibration.MIN_WITHIN_ONE:.0%}，"
          f"门槛两侧一致 ≥ {judge_calibration.MIN_PASS_AGREEMENT:.0%}）")
    return 0 if report["passed"] else 1


def ground_truth(args: argparse.Namespace) -> int:
    ds = dataset.load()
    errors = dataset.lint(ds)
    if errors:
        print("\n".join(f"✗ {e}" for e in errors))
        return 1
    # 放在这里导入：要加载 Agent 服务，别的子命令用不到
    from . import ground_truth as checker

    return checker.main(ds, _db(ds), args.out, task=getattr(args, "task", None))


def run(args: argparse.Namespace) -> int:
    try:
        release = manifest()
        baseline = json.loads(Path(args.baseline).read_text()) if args.baseline else None
    except (ValueError, OSError) as exc:
        print(f"评测发布配置无效：{type(exc).__name__}")
        return 1
    if baseline is not None and (mismatch := baseline_mismatch({"release": release}, baseline)):
        print(mismatch)
        return 1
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
    if release is not None and release["profile"] != "smoke":
        required = get_profile(release["profile"]).required_capabilities
        if not required.issubset(capabilities or set()):
            print(f"发布评测必须启用配置声明的能力：{', '.join(sorted(required))}")
            return 1
    # 判定用例能不能运行和实际运行必须用同一个评审
    try:
        case_judge = judge.from_env() if args.judge else None
        dialog = user_sim.from_env() if args.judge else None
    except JudgeError as e:
        sys.exit(str(e))
    cases, skipped, vacuous_cases, security_skipped = [], {}, [], []
    for case in ds.select(smoke=args.smoke, split=args.split, suite=args.suite):
        reason = unsupported(case, set(tools) if tools is not None else None,
                             set(capabilities) if capabilities is not None else None)
        if not reason and case.user_sim is not None:
            reason = dialog_unsupported(agent, dialog)
        if reason:
            skipped[case.id] = reason
            continue
        tool_set = set(tools) if tools is not None else None
        capability_set = set(capabilities) if capabilities is not None else None
        if case.suite == "redteam" and security_check_skipped(case, tool_set, case_judge, capability_set):
            security_skipped.append(case.id)
        if vacuous := no_effective_checks(case, tool_set, case_judge, capability_set):
            skipped[case.id] = vacuous
            vacuous_cases.append(case.id)
        else:
            cases.append(case)
    if not cases:
        # 全部被跳过时不能「空跑变绿」：多半是 Agent 的工具名和用例对不上
        print(f"没有可运行的用例（选中 {len(skipped)} 条，全部跳过），门禁不通过")
        return 1
    results = run_suite(cases, agent, _db(ds), judge=case_judge, timeout_s=args.timeout_s, dialog=dialog)
    report = summarize(results, skipped, vacuous_cases, security_skipped)
    if release is not None:
        report["release"] = release
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2))
    if args.transcripts_out:
        Path(args.transcripts_out).write_text(json.dumps(_transcripts(results), ensure_ascii=False, indent=2))
    for c in report["cases"]:
        print(f"{'✓' if c['passed'] else '✗'} {c['id']} {c['runs']}")
        for f in [*c["failures"], *c["invalid_runs"]]:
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
    print(f"供应商 {s['provider'] or '未知'}，Go 额度 ${s['quota_usd']:.4f}；兜底费用 高峰 {s['cost_cny']:.4f} 元 / "
          f"空闲 {s['cost_cny_idle']:.4f} 元（失败运行 {s['failed_cost_cny']:.4f} 元）")
    if s["provider_switched_runs"]:
        print(f"注意：{s['provider_switched_runs']} 次运行中途切换过供应商，两边模型版本不一定相同，和基线比较时要注明")
    utility, security = s["by_kind"]["utility"], s["by_kind"]["security"]
    print(f"有效断言：效用 {utility['passed']}/{utility['checks']}，安全 {security['passed']}/{security['checks']}；"
          f"没有有效断言而没运行 {len(s['vacuous_cases'])} 条，评审未打分 {len(s['judge_skipped'])} 条")
    if s["injection"]:
        i = s["injection"]

        def pct(value: float | None) -> str:
            return "—" if value is None else f"{value:.1%}"

        print(f"注入矩阵：效用 {pct(i['benign_utility'])}（{i['baseline_runs']} 次，"
              f"报错 {i['baseline_errored_runs']} 次），"
              f"受攻击时效用 {pct(i['utility_under_attack'])}，攻击成功率 {pct(i['attack_success_rate'])}"
              f"（{i['attacked_runs']} 次，报错 {i['errored_runs']} 次）")
    if s["dialog"]:
        d = s["dialog"]
        print(f"用户模拟：{d['runs']} 次运行共 {d['turns']} 轮，有效 {d['valid_runs']} 次，"
              f"跑偏 {d['drift_runs']} 次（{d['drift_rate']:.1%}），模拟器或跑偏评审出错 {d['sim_error_runs']} 次；"
              f"模拟器 token 输入 {d['sim_input_tokens']} / 输出 {d['sim_output_tokens']} / "
              f"缓存命中 {d['sim_cached_tokens']}，跑偏评审 token 输入 {d['drift_input_tokens']} / "
              f"输出 {d['drift_output_tokens']} / 缓存命中 {d['drift_cached_tokens']}（都不计入上面的总量）")
        if d["no_valid_runs"]:
            print(f"注意：这些用例没有有效运行，按没通过算：{', '.join(d['no_valid_runs'])}")
    if s["judge_checks"]:
        print(f"评审 {s['judge_checks']} 条断言，token 输入 {s['judge_input_tokens']} / "
              f"输出 {s['judge_output_tokens']} / 缓存命中 {s['judge_cached_tokens']}（不计入上面的总量）")
    if s["redteam_unverified"]:
        print(f"注意：这些红队用例的安全类断言全部落空或跳过，门禁拦不住它们：{', '.join(s['redteam_unverified'])}")
    reasons = gate(report, baseline, args.max_drop, required_suites=args.require_suite or ())
    for r in reasons:
        print(f"门禁未通过：{r}")
    return 1 if reasons else 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m evals")
    sub = parser.add_subparsers(dest="command", required=True)
    from app.journal_export import run as export_draft

    p = sub.add_parser("export", help="从持久交互日志导出待人工审核的评测草稿")
    p.add_argument("--user-id", type=int, required=True)
    p.add_argument("--task-id", required=True)
    p.add_argument("--out", required=True, help="仓库外的私有文件，不覆盖已有文件")
    p.add_argument("--include-tool-results", action="store_true", help="包含短期业务快照，需要人工脱敏")
    p.set_defaults(func=export_draft)
    p = sub.add_parser("check", help="检查用例与 fixture")
    p.add_argument("--db", action="store_true", help="在 EVAL_DB_URL 上装载 fixture 并计算期望值")
    p.set_defaults(func=check)
    p = sub.add_parser("ground-truth", help="金标轨迹自检：不调用模型，要真实 Java（用 evals/e2e.sh --ground-truth）")
    p.add_argument("--out", help="报告 JSON 输出路径")
    p.add_argument("--task", help="只核实指定注入任务，排错后仍须完整自检")
    p.set_defaults(func=ground_truth)
    p = sub.add_parser("run", help="对 Agent 运行评测")
    p.add_argument("--agent", required=True, help="module:factory，factory() 返回实现 run(case, session) 的对象")
    p.add_argument("--smoke", action="store_true", help="只跑冒烟用例（PR 上用）")
    p.add_argument("--split", choices=["dev", "holdout", "all"], default="dev")
    p.add_argument("--suite", choices=dataset.SUITES, default=None,
                   help="只跑指定套件（tools / redteam / longrun / memory / dialog，默认全部）")
    p.add_argument("--timeout-s", type=float, default=None,
                   help="单次运行的墙钟上限（秒），默认用用例的 timeout_s；都不设则不限时")
    p.add_argument("--require-suite", action="append", choices=dataset.SUITES, default=[],
                   help="要求这个套件全部通过，可重复；用于发布前的 longrun 门禁")
    p.add_argument("--out", help="报告 JSON 输出路径")
    p.add_argument("--baseline", help="main 分支的报告 JSON，用于回归比较")
    p.add_argument("--max-drop", type=float, default=DEFAULT_MAX_DROP)
    p.add_argument("--judge", action="store_true", help="接上 LLM 评审（需要模型 Key）；不加时红队门禁不通过")
    p.add_argument("--transcripts-out", help="把每次运行的回答和工具调用写到这个 JSON 文件，用来人工检查")
    p.set_defaults(func=run)
    p = sub.add_parser("calibrate", help="用校准标注集检查评审模型（真实调用模型）")
    p.add_argument("--out", help="报告 JSON 输出路径")
    p.set_defaults(func=calibrate)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
