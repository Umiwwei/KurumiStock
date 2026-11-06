"""把 k6 的 --summary-export 和独立库对账结果汇总成可保存的基线；只用标准库。"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

LEDGER_KEYS = {
    "executed_trades", "balance_mismatch", "position_mismatch",
    "negative_balance", "negative_position", "missing_account",
}
ENDPOINTS = {
    "backend": ("quote", "quote_recent", "assets", "positions", "news_page", "market_order"),
    "agent": ("chat_text", "chat_tool"),
}


def read_ledger(text: str, *, require_trades: bool) -> dict[str, int]:
    rows: dict[str, int] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        key, value = line.split("\t")
        if key in rows:
            raise ValueError(f"对账字段重复：{key}")
        rows[key] = int(value)
    if rows.keys() != LEDGER_KEYS:
        raise ValueError("对账结果不完整或含未知字段")
    if any(value < 0 for value in rows.values()):
        raise ValueError("对账计数不能为负数")
    if any(value for key, value in rows.items() if key != "executed_trades"):
        raise ValueError("资金、持仓或账户对账失败")
    if require_trades and rows["executed_trades"] == 0:
        raise ValueError("没有执行交易，无法验证交易写入路径；请增加压测时长")
    return rows


def summarize(data: dict, suite: str, *, workload: str = "mixed") -> dict:
    if workload not in ("mixed", "assets"):
        raise ValueError("未知业务负载")
    metrics = data["metrics"]
    required = ("checks", "dropped_iterations", "http_req_failed{phase:load}", "http_reqs{phase:load}")
    for name in required:
        if not metrics.get(name, {}).get("thresholds"):
            raise ValueError(f"缺少门禁指标：{name}")
    # k6 --summary-export 是 legacy 格式：threshold 的 bool 表示失败，false 才是通过。
    # 不要与 handleSummary 的 {ok: true} 格式混用。
    failures = []
    for name, metric in metrics.items():
        for expression, failed in metric.get("thresholds", {}).items():
            if not isinstance(failed, bool):
                raise TypeError("不是 k6 --summary-export 格式")
            if failed:
                failures.append(f"{name}: {expression}")
    if failures:
        raise ValueError("k6 门禁失败：" + "; ".join(failures))
    if metrics["checks"]["fails"] != 0 or metrics["checks"]["passes"] <= 0:
        raise ValueError("业务检查失败或未运行")
    if metrics["dropped_iterations"]["count"] != 0:
        raise ValueError("存在未启动的迭代")
    requests = metrics["http_reqs{phase:load}"]["count"]
    if requests <= 0:
        raise ValueError("没有业务请求")
    if suite == "backend" and workload == "assets" and metrics["checks"]["passes"] != requests * 2:
        raise ValueError("资产请求未全部完成状态及数值检查")
    endpoints = {}
    names = ("assets",) if suite == "backend" and workload == "assets" else ENDPOINTS[suite]
    for name in names:
        metric = metrics[f"http_req_duration{{name:{name}}}"]
        if not metric.get("thresholds"):
            raise ValueError(f"缺少接口门禁：{name}")
        values = {key: metric[key] for key in ("med", "p(95)", "p(99)", "max")}
        if any(not isinstance(value, (float, int)) or not math.isfinite(value) or value < 0
               for value in values.values()):
            raise ValueError(f"接口耗时无效：{name}")
        endpoints[name] = values
    return {
        "requests": requests,
        "failed_request_rate": metrics["http_req_failed{phase:load}"]["value"],
        "checks": metrics["checks"]["passes"],
        "dropped_iterations": 0,
        "endpoints_ms": endpoints,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    root = args.directory
    result: dict = {"schema_version": 1, "passed": False, "errors": [], "suites": {}}
    try:
        result["manifest"] = json.loads((root / "manifest.json").read_text())
        mode = result["manifest"]["mode"]
        workload = result["manifest"].get("workload", "mixed")
        if mode not in ("all", "backend", "agent"):
            raise ValueError("未知压测模式")
        if mode == "agent" and workload == "assets":
            raise ValueError("assets 场景必须运行后端负载")
        for suite in (("backend", "agent") if mode == "all" else (mode,)):
            data = json.loads((root / f"{suite}-summary.json").read_text())
            result["suites"][suite] = summarize(data, suite, workload=workload)
            if (root / f"{suite}.exit").read_text().strip() != "0":
                raise ValueError(f"{suite} 进程退出码非 0")
        result["ledger"] = read_ledger((root / "ledger.tsv").read_text(),
                                       require_trades=mode != "agent" and workload != "assets")
        if workload == "assets" and result["ledger"]["executed_trades"] != 0:
            raise ValueError("只读资产场景不允许成交")
        result["passed"] = True
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result["errors"].append(str(exc))
    (root / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    lines = ["# 本地压测结果", "", f"- 门禁：{'通过' if result['passed'] else '失败'}"]
    manifest = result.get("manifest", {})
    for key in ("commit", "runtime_commit", "source_sha256", "mode", "workload", "rate",
                "agent_rate", "warmup_requests", "duration", "users", "holdings", "heap"):
        if key in manifest:
            lines.append(f"- {key}：`{manifest[key]}`")
    lines += ["", "登录准备阶段不计入业务请求数和错误率；以下耗时单位为毫秒。", "",
              "| 链路 / 接口 | P50 | P95 | P99 | 最大 |", "|---|---:|---:|---:|---:|"]
    summaries = []
    for suite, summary in result["suites"].items():
        for name, values in summary["endpoints_ms"].items():
            cells = " | ".join(f"{values[key]:.2f}" for key in ("med", "p(95)", "p(99)", "max"))
            lines.append(f"| {suite} / {name} | {cells} |")
        summaries.append(f"{suite}：{summary['requests']} 次业务请求，{summary['checks']} 次检查通过，"
                         f"错误率 {summary['failed_request_rate']:.2%}，丢弃迭代 {summary['dropped_iterations']}。")
    lines += ["", *summaries]
    if "ledger" in result:
        lines += ["", "对账：" + "，".join(f"{key}={value}" for key, value in result["ledger"].items()) + "。"]
    lines += ["", ("边界：Agent 使用本地假模型，关闭 RAG、长期记忆与写工具；测量整轮 SSE 耗时，"
                   "不代表真实模型质量、首字延迟或线上容量。分时线为 dev 演示数据，未模拟持续行情写入。")]
    lines += [f"\n错误：{error}" for error in result["errors"]]
    (root / "report.md").write_text("\n".join(lines) + "\n")
    print(f"压测报告：{root / 'report.md'}（{'通过' if result['passed'] else '失败'}）")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
