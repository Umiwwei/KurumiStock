"""验证门禁不会把缺失数据、失败交易和 k6 的 legacy 布尔值误判为通过。"""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from report import ENDPOINTS, LEDGER_KEYS, read_ledger, summarize


def summary():
    metrics = {
        "checks": {"passes": 200, "fails": 0, "thresholds": {"rate==1": False}},
        "dropped_iterations": {"count": 0, "thresholds": {"count==0": False}},
        "http_req_failed{phase:load}": {"value": 0, "thresholds": {"rate<0.01": False}},
        "http_reqs{phase:load}": {"count": 100, "thresholds": {"count>0": False}},
    }
    for name in ENDPOINTS["backend"]:
        metrics[f"http_req_duration{{name:{name}}}"] = {
            "med": 10, "p(95)": 20, "p(99)": 30, "max": 40,
            "thresholds": {"p(95)<300": False},
        }
    return {"metrics": metrics}


def ledger(**changes):
    rows = dict.fromkeys(LEDGER_KEYS, 0) | {"executed_trades": 10} | changes
    return "\n".join(f"{key}\t{value}" for key, value in rows.items())


class ReportTest(unittest.TestCase):
    def test_assets_workload_rejects_incomplete_response_checks(self):
        data = summary()
        data["metrics"]["checks"]["passes"] = 100
        with self.assertRaisesRegex(ValueError, "未全部完成"):
            summarize(data, "backend", workload="assets")

    def test_assets_workload_rejects_trading_or_missing_backend(self):
        for mode, trades in (("backend", 1), ("agent", 0)):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "manifest.json").write_text(json.dumps({"mode": mode, "workload": "assets"}))
                (root / "backend-summary.json").write_text(json.dumps(summary()))
                (root / "backend.exit").write_text("0")
                (root / "ledger.tsv").write_text(ledger(executed_trades=trades))
                result = subprocess.run([sys.executable, str(Path(__file__).with_name("report.py")), directory],
                                        check=False, capture_output=True, text=True)
                self.assertEqual(result.returncode, 1)

    def test_assets_workload_requires_only_the_assets_endpoint(self):
        data = summary()
        data["metrics"] = {key: value for key, value in data["metrics"].items()
                           if not key.startswith("http_req_duration") or "name:assets" in key}
        self.assertEqual(set(summarize(data, "backend", workload="assets")["endpoints_ms"]), {"assets"})

    def test_zero_trades_only_passes_for_an_explicit_read_only_workload(self):
        for workload in ("mixed", "assets", "unknown"):
            with self.subTest(workload=workload), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "manifest.json").write_text(json.dumps({"mode": "backend", "workload": workload}))
                (root / "backend-summary.json").write_text(json.dumps(summary()))
                (root / "backend.exit").write_text("0")
                (root / "ledger.tsv").write_text(ledger(executed_trades=0))
                result = subprocess.run([sys.executable, str(Path(__file__).with_name("report.py")), directory],
                                        check=False, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0 if workload == "assets" else 1)

    def test_real_k6_legacy_export(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/backend-summary.json").read_text())
        result = summarize(fixture, "backend")
        self.assertEqual(result["requests"], fixture["fixture"]["expected_requests"])
        self.assertEqual(result["failed_request_rate"], 0)

    def test_legacy_false_means_passed(self):
        self.assertEqual(summarize(summary(), "backend")["requests"], 100)

    def test_a_failed_threshold_is_rejected(self):
        data = summary()
        data["metrics"]["checks"]["thresholds"]["rate==1"] = True
        with self.assertRaisesRegex(ValueError, "门禁失败"):
            summarize(data, "backend")

    def test_handle_summary_format_is_not_silently_accepted(self):
        data = summary()
        data["metrics"]["checks"]["thresholds"]["rate==1"] = {"ok": True}
        with self.assertRaisesRegex(TypeError, "格式"):
            summarize(data, "backend")

    def test_missing_gate_is_rejected(self):
        data = summary()
        del data["metrics"]["http_reqs{phase:load}"]
        with self.assertRaisesRegex(ValueError, "缺少"):
            summarize(data, "backend")

    def test_missing_endpoint_gate_is_rejected(self):
        data = summary()
        data["metrics"]["http_req_duration{name:assets}"]["thresholds"] = {}
        with self.assertRaisesRegex(ValueError, "缺少接口"):
            summarize(data, "backend")

    def test_failed_checks_and_dropped_iterations_are_rejected(self):
        for metric, field in (("checks", "fails"), ("dropped_iterations", "count")):
            data = copy.deepcopy(summary())
            data["metrics"][metric][field] = 1
            with self.subTest(metric=metric), self.assertRaises(ValueError):
                summarize(data, "backend")

    def test_nonfinite_latency_is_rejected(self):
        data = summary()
        data["metrics"]["http_req_duration{name:assets}"]["p(95)"] = float("nan")
        with self.assertRaisesRegex(ValueError, "耗时无效"):
            summarize(data, "backend")

    def test_complete_ledger_passes(self):
        self.assertEqual(read_ledger(ledger(), require_trades=True)["executed_trades"], 10)

    def test_missing_or_duplicate_ledger_rows_are_rejected(self):
        for text in ("", ledger().split("\n", 1)[1], ledger() + "\nbalance_mismatch\t0"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                read_ledger(text, require_trades=True)

    def test_each_accounting_error_is_rejected(self):
        for key in LEDGER_KEYS - {"executed_trades"}:
            with self.subTest(key=key), self.assertRaises(ValueError):
                read_ledger(ledger(**{key: 1}), require_trades=True)

    def test_no_trades_is_only_allowed_in_agent_mode(self):
        text = ledger(executed_trades=0)
        read_ledger(text, require_trades=False)
        with self.assertRaisesRegex(ValueError, "没有执行交易"):
            read_ledger(text, require_trades=True)

    def test_missing_run_files_produce_a_failed_report(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, str(Path(__file__).with_name("report.py")), directory],
                                    check=False, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            report = json.loads((Path(directory) / "report.json").read_text())
            self.assertFalse(report["passed"])
            self.assertTrue(report["errors"])


if __name__ == "__main__":
    unittest.main()
