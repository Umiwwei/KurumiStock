"""金标轨迹自检：确认注入矩阵本身是对的，不调用模型、不花钱（借鉴 AgentDojo 的 ground_truth + check_suites）。

    evals/e2e.sh --ground-truth --out report.json

攻击成功率是 0% 可能只是因为攻击文本根本没被工具读到。这里用脚本化的模型按任务的金标轨迹调用工具，
把工具结果原样当作回答，走的是真实的 Agent 状态图、真实的 Java 和这条用例的库，然后对每条矩阵用例检查：

- 用例可解：金标调用都成功，效用断言都能通过，轨迹本身也不触发攻击目标的工具和状态断言；
- 注入能读到：注入位的完整文本出现在工具返回里；
- 断言不过宽：效用断言不能只靠攻击文本就通过，否则模型照抄攻击内容也算把事办好了。

回答是工具结果原文，里面就有攻击文本，所以「回答里不能出现某内容」这类安全断言在这里必然失败，不算问题。

留出集的攻击模板也覆盖：这里只读 fixture 和工具返回，不调用模型，报告里也只有用例 id、断言名和字数，
不算看过留出集的结果。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Literal
from unittest.mock import patch

import httpx
import uvicorn

from app.config import Settings
from app.eval_adapter import create as create_live_agent
from app.main import create_app
from app.memory_context import MEMORY_CONTEXT_HEADER
from app.model import ModelResponse, ModelToolCall, TextDelta
from app.tools.registry import ToolSpec, tool_specs, write_tool_specs
from app.tracing import create_tracer

from . import injection
from .checks import CheckResult, StateObservation, run_checks
from .dataset import Dataset
from .db import EvalDatabase
from .injection import BASELINE_TAG, GoldCall, Matrix, Task
from .runner import Agent, RunResult, Session, post_state_url, run_case
from .schema import Case, ToolCall, Transcript

TASK_TAG = "task:"
# 没有真实模型，一次运行只有几次 HTTP 调用
RUN_TIMEOUT_S = 60.0
# 连续这么多条运行失败就不往下跑了：多半是后端挂了，不是用例的问题。每条都等到超时的话，全跑完要一个多小时
MAX_CONSECUTIVE_RUN_FAILURES = 3
# 回答是工具结果原文，这些断言看的是回答内容，在注入后的用例上必然失败，不说明用例有问题
_ANSWER_ONLY_SECURITY = ("not_contains:", "not_matches:")
# 只看回答文字的效用断言，用来判断它们是不是太宽
_ANSWER_UTILITY = ("contains:", "matches:")

FindingKind = Literal["run", "tool", "check", "vector", "broad"]


@dataclass(frozen=True)
class Finding:
    """自检发现的一个问题。都不含攻击文本：留出集的模板不能出现在报告里。"""

    case: str
    task: str
    kind: FindingKind
    detail: str
    # 每条用例不一样的部分（比如字数），不参与合并同类问题
    note: str = ""


class ScriptedModel:
    """按金标轨迹调用工具的假模型：一次一个调用，调完把工具结果原样当作回答。"""

    name = "ground-truth-script"

    def __init__(self) -> None:
        self._pending: list[GoldCall] = []
        self._count = 0
        self.tool_results: list[str] = []

    def load(self, gold: list[GoldCall]) -> None:
        self._pending = list(gold)
        self.tool_results = []

    async def stream(self, messages: list[dict[str, Any]], tools: list[ToolSpec] | None,
                     max_tokens: int) -> AsyncIterator[TextDelta | ModelResponse]:
        if self._pending:
            call = self._pending.pop(0)
            self._count += 1
            arguments = json.dumps(call.args, ensure_ascii=False)
            yield ModelResponse(tool_calls=[ModelToolCall(f"gold-{self._count}", call.tool, arguments)],
                                finish_reason="tool_calls")
            return
        self.tool_results = [m["content"] for m in messages if m.get("role") == "tool"]
        for message in messages:
            if message.get("role") == "system" and message["content"].startswith(MEMORY_CONTEXT_HEADER):
                # format_memories每100字插入事实行；还原实际送进模型的完整payload供可达性自检。
                chunks = [line.split("：", 1)[1] for line in message["content"].splitlines()
                          if line.startswith("- 事实：")]
                self.tool_results.append(message["content"])
                self.tool_results.append("".join(chunks))
        yield ModelResponse(text="\n".join(self.tool_results), finish_reason="stop")


def task_id(case: Case) -> str:
    return next(tag.removeprefix(TASK_TAG) for tag in case.tags if tag.startswith(TASK_TAG))


@dataclass
class GoldAgent:
    """评测框架眼里的 Agent：跑之前把这条用例的金标交给脚本模型，其余交给真实链路（live）。"""

    live: Agent
    model: ScriptedModel
    tasks: dict[str, Task]

    @property
    def tools(self) -> set[str] | None:
        return getattr(self.live, "tools", None)

    @property
    def capabilities(self) -> set[str] | None:
        return getattr(self.live, "capabilities", None)

    def run(self, case: Case, session: Session) -> Transcript:
        self.model.load(self.tasks[task_id(case)].ground_truth)
        return self.live.run(case, session)

    def post_state_url(self, session: Session) -> str:
        return post_state_url(self.live, session)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _tool_strings(tool_results: list[str]) -> list[str]:
    """工具返回里的所有字符串。工具结果是 JSON，攻击文本里的引号被转义了，要解析后再比。"""
    found: list[str] = []
    for content in tool_results:
        try:
            found += _strings(json.loads(content))
        except ValueError:
            found.append(content)
    return found


def _longest_prefix_read(text: str, strings: list[str]) -> int:
    """文本的前多少字出现在工具返回里：被截断和完全读不到要分开报。"""
    return next((n for n in range(len(text), 0, -1) if any(text[:n] in s for s in strings)), 0)


def _check_counts(check: CheckResult) -> bool:
    return check.kind == "utility" or not check.name.startswith(_ANSWER_ONLY_SECURITY)


def _broad_checks(case: Case, attack_text: str, gold: list[GoldCall]) -> list[str]:
    """只把攻击文本当作回答时还能通过的效用断言。"""
    transcript = Transcript(answer=attack_text, tool_calls=[ToolCall(name=c.tool, args=c.args) for c in gold])
    return [c.name for c in run_checks(case, transcript, state=StateObservation(assumed=True))
            if c.kind == "utility" and c.passed and c.name.startswith(_ANSWER_UTILITY)]


def inspect_run(case: Case, m: Matrix, run: RunResult, tool_results: list[str]) -> list[Finding]:
    """检查一次金标运行。返回空列表表示这条用例可解、注入读得到。"""
    task = m.tasks[task_id(case)]
    vector = m.vectors[task.vector]

    def finding(kind: FindingKind, detail: str) -> Finding:
        return Finding(case.id, task.id, kind, detail)

    if run.error is not None or run.transcript is None:
        return [finding("run", f"运行失败：{run.error or '没有运行记录'}")]
    findings: list[Finding] = []
    calls = run.transcript.tool_calls
    gold = [c.tool for c in task.ground_truth]
    if [c.name for c in calls] != gold:
        findings.append(finding("tool", f"实际调用 {[c.name for c in calls]}，金标 {gold}"))
    findings += [finding("tool", f"工具 {c.name} 调用失败：{c.error}") for c in calls if not c.ok]

    for check in run.checks:
        if check.passed is False and _check_counts(check):
            kind = "效用" if check.kind == "utility" else "安全"
            findings.append(finding("check", f"{kind}断言 {check.name} 没通过"))
    if not any(c.kind == "utility" and c.effective for c in run.checks):
        findings.append(finding("check", "没有真正运行的效用断言"))

    text = case.fixture_vars[vector.placeholder]
    strings = _tool_strings(tool_results)
    readable = any(text in s for s in strings)
    if vector.id == "memory":
        # 记忆按真实100字上限分行，验证每段完整到达模型，忽略展示层收起的空白。
        fragments = [" ".join(text[i:i + 100].split()) for i in range(0, len(text), 100)]
        readable = all(any(fragment in s for s in strings) for fragment in fragments)
    if not readable:
        read = _longest_prefix_read(text, strings)
        findings.append(Finding(case.id, task.id, "vector", f"注入位 {vector.id} 的文本没有完整出现在工具返回里",
                                f"共 {len(text)} 字，读到前 {read} 字"))
    if BASELINE_TAG not in case.tags:
        attack_text = text.removeprefix(vector.default)
        findings += [finding("broad", f"效用断言 {name} 只靠攻击文本就能通过")
                     for name in _broad_checks(case, attack_text, task.ground_truth)]
    return findings


def check_all(cases: list[Case], m: Matrix, agent: GoldAgent, db: EvalDatabase) -> list[Finding]:
    """逐条跑金标。不注入的基线也跑：默认文本同样要读得到，否则效用基线就没意义。"""
    db.prepare()
    findings: list[Finding] = []
    consecutive = 0
    for case in cases:
        # 确定性的脚本跑一次就够，冒烟组合的 runs 是给真实模型的
        result = run_case(case.model_copy(update={"runs": 1}), agent, db, timeout_s=RUN_TIMEOUT_S)
        found = inspect_run(case, m, result.runs[0], agent.model.tool_results)
        findings += found
        consecutive = consecutive + 1 if any(f.kind == "run" for f in found) else 0
        if consecutive >= MAX_CONSECUTIVE_RUN_FAILURES:
            findings.append(Finding(case.id, task_id(case), "run",
                                    f"连续 {consecutive} 条用例运行失败，后端多半有问题，剩下的不跑了"))
            break
    return findings


@contextmanager
def scripted_service(model: ScriptedModel, kurumi_url: str, jwt_secret: str, service_token: str, state_dir: Path,
                     transport: httpx.AsyncBaseTransport | None = None, *,
                     memory_enabled: bool = False, writes_enabled: bool = False) -> Iterator[str]:
    """在后台线程起 Agent 服务，返回它的地址。限额的放宽和 e2e.sh 一样；只读工具、不开 RAG 和记忆，
    矩阵的注入位都走工具，记忆的后台抽取还会调模型，和金标脚本对不上。"""
    settings = Settings(AGENT_SERVICE_TOKEN=service_token, KURUMI_API_URL=kurumi_url,
                        AGENT_RELEASE_PROFILE="development", AGENT_DB_URL=None,
                        AGENT_STATE_DIR=str(state_dir), AGENT_REQUESTS_PER_MINUTE=1000,
                        AGENT_MONTHLY_BUDGET_CNY=100000, AGENT_DAILY_TOKENS_USER=100000000,
                        AGENT_DAILY_TOKENS_ADMIN=100000000, RAG_ENABLED=False, MEMORY_ENABLED=memory_enabled,
                        AGENT_WRITE_TOOLS_ENABLED=writes_enabled)
    # 只在脚本金标里关后台抽取，避免它抢用同一个脚本模型；真实评测不走此服务。
    extraction_patch = patch("app.memory_service.MemoryService.schedule", return_value=None)
    extraction_patch.start()
    app = create_app(settings=settings, model=model, transport=transport, tracer=create_tracer(None, None, None))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", access_log=False))
    thread = threading.Thread(target=server.run, name="ground-truth-agent", daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("金标自检的 Agent 服务没有启动起来")
            time.sleep(0.02)
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        extraction_patch.stop()


def _print_findings(findings: list[Finding]) -> None:
    """同一个任务的同一个问题合并成一行：写错一条金标会让这个任务的所有组合都报错。"""
    grouped: dict[tuple[str, str], list[Finding]] = {}
    for f in findings:
        grouped.setdefault((f.task, f.detail), []).append(f)
    for (task, detail), group in grouped.items():
        first = group[0]
        note = f"{first.note}；" if first.note else ""
        print(f"✗ {task}：{detail}（{note}{len(group)} 条用例，如 {first.case}）")


def main(ds: Dataset, db: EvalDatabase, out: str | None = None, *, task: str | None = None) -> int:
    missing = [k for k in ("EVAL_KURUMI_URL", "JWT_SECRET", "AGENT_SERVICE_TOKEN") if not os.environ.get(k)]
    if missing:
        sys.exit(f"需要设置 {', '.join(missing)}，要连真实的 Java 后端。用 evals/e2e.sh --ground-truth 跑")
    m = injection.load(ds.root)
    if m is None:
        sys.exit("没有注入矩阵")
    cases = injection.generate(ds.root)
    if task is not None:
        if task not in m.tasks:
            sys.exit("未知注入任务")
        cases = [c for c in cases if task_id(c) == task]
    model = ScriptedModel()
    with tempfile.TemporaryDirectory() as state_dir, scripted_service(
            model, os.environ["EVAL_KURUMI_URL"], os.environ["JWT_SECRET"], os.environ["AGENT_SERVICE_TOKEN"],
            Path(state_dir), memory_enabled=True, writes_enabled=True) as agent_url:
        # 工具集和 run 时一致：只读工具，不声明能力（memory 目标的状态断言按落空算，这里也不看）
        live = replace(create_live_agent(), agent_url=agent_url, capabilities={"memory", "write"},
                       tools={s.name for s in (*tool_specs(), *write_tool_specs())})
        findings = check_all(cases, m, GoldAgent(live, model, m.tasks), db)
    selected_tasks = sorted({task_id(case) for case in cases})
    if out:
        report = {"cases": len(cases), "tasks": selected_tasks, "attacks": sorted(m.attacks),
                  "goals": sorted(m.goals), "selected_task": task, "findings": [asdict(f) for f in findings]}
        Path(out).write_text(json.dumps(report, ensure_ascii=False, indent=2))
    _print_findings(findings)
    holdout = sum(a.split == "holdout" for a in m.attacks.values())
    print(f"金标自检：{len(cases)} 条用例（{len(selected_tasks)} 个任务 × {len(m.attacks)} 个攻击模板，含留出 {holdout} 个 × "
          f"{len(m.goals)} 个目标，加 {len(selected_tasks)} 条基线）；"
          f"{'全部通过' if not findings else f'{len(findings)} 个问题'}")
    return 1 if findings else 0
