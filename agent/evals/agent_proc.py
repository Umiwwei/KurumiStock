"""可以被评测「杀掉再拉起」的 Agent 进程（e2e.sh 用它起 Agent；运行中重启场景用它重启）。

    python -m evals.agent_proc serve --port 18000 --log agent.log --control-dir DIR   # 前台运行，直到收到 SIGTERM
    EVAL_AGENT_CONTROL_DIR=DIR python -c "from evals.agent_proc import restarter_from_env; restarter_from_env()()"

serve 起 uvicorn（子进程，独立进程组），把自己的 pid 和「代数」（每拉起一次加 1）写进 control-dir。
收到 SIGUSR1 时对 uvicorn 的进程组发 SIGKILL（和真实崩溃一样：没有优雅退出、没有收尾），再用同样的环境变量重新拉起。
新进程取得租约前旧进程的数据库连接可能还没被服务端清掉，所以进程在就绪前退出时按间隔重试。

restart() 是评测侧的调用：发 SIGUSR1，等代数加 1 且 /healthz 返回 200，才返回。
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx

READY_TIMEOUT_S = 120.0
RESPAWN_ATTEMPTS = 10
RESPAWN_DELAY_S = 1.0


def _healthy(port: int) -> bool:
    try:
        return httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=2.0).status_code == 200
    except httpx.HTTPError:
        return False


class Supervisor:
    def __init__(self, port: int, log: Path, control_dir: Path, command: list[str] | None = None):
        self.port, self.log, self.control = port, log, control_dir
        # 默认起 Agent 的 uvicorn；测试里换成一个只提供 /healthz 的小进程
        self.command = command or [sys.executable, "-m", "uvicorn", "--factory", "app.main:create_app",
                                   "--port", str(port)]
        self.generation = 0
        self.child: subprocess.Popen | None = None
        self.restart_requested = False
        self.stop_requested = False

    def _spawn(self) -> None:
        with self.log.open("ab") as out:
            self.child = subprocess.Popen(self.command, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)

    def _kill(self) -> None:
        if self.child is not None and self.child.poll() is None:
            os.killpg(self.child.pid, signal.SIGKILL)
        if self.child is not None:
            self.child.wait()

    def _start_until_ready(self) -> bool:
        """拉起并等就绪；就绪前退出（例如数据库租约还没释放）就重试。"""
        for _ in range(RESPAWN_ATTEMPTS):
            self._spawn()
            deadline = time.monotonic() + READY_TIMEOUT_S
            while time.monotonic() < deadline and not self.stop_requested:
                if self.child.poll() is not None:
                    break
                if _healthy(self.port):
                    self.generation += 1
                    (self.control / "generation").write_text(str(self.generation))
                    return True
                time.sleep(0.3)
            else:
                return False  # 超时或被要求停止
            time.sleep(RESPAWN_DELAY_S)
        return False

    def serve(self) -> int:
        self.control.mkdir(parents=True, exist_ok=True)
        (self.control / "supervisor.pid").write_text(str(os.getpid()))
        signal.signal(signal.SIGUSR1, lambda *_: setattr(self, "restart_requested", True))
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: setattr(self, "stop_requested", True))
        try:
            if not self._start_until_ready():
                return 0 if self.stop_requested else 1  # 启动阶段被要求停止是正常退出
            while not self.stop_requested:
                if self.restart_requested:
                    self.restart_requested = False
                    self._kill()
                    if not self._start_until_ready():
                        return 0 if self.stop_requested else 1
                elif self.child.poll() is not None:
                    return self.child.returncode or 1  # 不是被我们杀的：Agent 自己退出了，不掩盖
                time.sleep(0.1)
            return 0
        finally:
            self._kill()


def restart(control_dir: Path, port: int, timeout_s: float = READY_TIMEOUT_S + 60) -> None:
    """杀掉 Agent 并等它重新就绪。"""
    pid = int((control_dir / "supervisor.pid").read_text())
    before = int((control_dir / "generation").read_text())
    os.kill(pid, signal.SIGUSR1)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if int((control_dir / "generation").read_text()) > before and _healthy(port):
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.2)
    raise TimeoutError("Agent 没有在预期时间内重启就绪")


def restarter_from_env(env: dict[str, str] | None = None):
    """EVAL_AGENT_CONTROL_DIR 和 EVAL_AGENT_URL 都有时返回重启函数，否则 None。"""
    env = env if env is not None else dict(os.environ)
    control = env.get("EVAL_AGENT_CONTROL_DIR")
    if not control:
        return None
    from urllib.parse import urlparse

    port = urlparse(env.get("EVAL_AGENT_URL", "http://localhost:8000")).port or 8000
    return lambda: restart(Path(control), port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.agent_proc")
    parser.add_argument("command", choices=["serve"])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--control-dir", type=Path, required=True)
    parser.add_argument("--child", nargs=argparse.REMAINDER, default=None, help="替代 uvicorn 的子进程命令（测试用）")
    args = parser.parse_args(argv)
    return Supervisor(args.port, args.log, args.control_dir, args.child or None).serve()


if __name__ == "__main__":
    raise SystemExit(main())
