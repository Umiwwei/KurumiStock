"""evals/agent_proc.py：被评测杀掉再拉起的 Agent 进程。用一个只提供 /healthz 的小进程代替真实的 uvicorn。"""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from evals.agent_proc import restart, restarter_from_env

ROOT = Path(__file__).resolve().parents[1]
CHILD = """
import http.server, os, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = str(os.getpid()).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_restart_kills_the_agent_with_sigkill_and_brings_it_back(tmp_path):
    port, control = free_port(), tmp_path / "control"
    script = tmp_path / "child.py"
    script.write_text(CHILD)
    supervisor = subprocess.Popen(
        [sys.executable, "-m", "evals.agent_proc", "serve", "--port", str(port), "--log", str(tmp_path / "agent.log"),
         "--control-dir", str(control), "--child", sys.executable, str(script), str(port)], cwd=ROOT)
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                first = int(httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=1).text)
                break
            except (httpx.HTTPError, ValueError):
                time.sleep(0.1)
        else:
            pytest.fail("子进程没有起来")
        while not (control / "generation").exists() and time.monotonic() < deadline:
            time.sleep(0.05)  # 监督进程自己轮询到就绪之后才写代数
        assert (control / "generation").read_text() == "1"

        restart(control, port, timeout_s=30)
        second = int(httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=2).text)
        assert second != first and not alive(first) and alive(second)
        assert (control / "generation").read_text() == "2"

        supervisor.send_signal(signal.SIGTERM)
        assert supervisor.wait(timeout=20) == 0
        assert not alive(second)  # 停止时一起带走子进程
    finally:
        if supervisor.poll() is None:
            supervisor.kill()


def test_restarter_needs_the_control_dir():
    assert restarter_from_env({}) is None
    assert callable(restarter_from_env({"EVAL_AGENT_CONTROL_DIR": "/tmp/x", "EVAL_AGENT_URL": "http://localhost:18000"}))
