"""评测框架的端到端适配器：对真实运行的 Agent 服务和 Java 后端跑用例。

    python -m evals run --agent app.eval_adapter:create --smoke

每次运行：
1. 评测框架给这次运行准备了独占的库（session.db_url，已装好 fixture）。Java 后端连的是固定的
   「现场库」（EVAL_LIVE_DB），这里用 CREATE DATABASE … TEMPLATE 把它换成这次运行的库，然后等 Java 重新连上；
2. 按 fixture 里的用户签一个 JWT（和 Java 同一个 JWT_SECRET），以这个用户的身份调 Agent 的 POST /v1/chat；
3. 解析 SSE 事件，转成评测框架的 Transcript。多轮用例在同一个会话里依次发送，工具调用和 token 累加，回答取最后一轮。

Java 要用 SPRING_FLYWAY_ENABLED=false 启动（现场库的表由评测框架建好，没有 Flyway 的历史表），
完整的启动步骤见 agent/evals/e2e.sh。

环境变量：EVAL_DB_URL（评测框架本来就要）、EVAL_AGENT_URL、EVAL_KURUMI_URL、EVAL_LIVE_DB、JWT_SECRET、AGENT_SERVICE_TOKEN。
EVAL_LIVE_DB 指向的库每次运行都会被强制删除重建，不要指向任何有用的库。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from evals.runner import Session
from evals.schema import Case, ToolCall, Transcript, Usage

from .kurumi.client import SERVICE_TOKEN_HEADER
from .tools.registry import tool_specs

ADMIN_ROLE_MIN = 1  # user_role_mapping.role_id：0 = 用户，其他 = 管理员


class TurnFailed(Exception):
    pass


def parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        kind, data = None, []
        for line in block.split("\n"):
            if line.startswith("event:"):
                kind = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
        if kind:
            events.append((kind, json.loads("\n".join(data) or "{}")))
    return events


@dataclass
class LiveAgent:
    admin_db_url: str
    live_db: str
    agent_url: str
    kurumi_url: str
    jwt_secret: str
    service_token: str
    timeout_s: float = 180.0
    # 评测框架据此跳过需要写工具的用例（P1 只有只读工具）
    tools: set[str] = field(default_factory=lambda: {s.name for s in tool_specs()})

    def run(self, case: Case, session: Session) -> Transcript:
        self._swap_live_db(session.db_url)
        token = self._token(session.db_url, session.username)
        with httpx.Client(timeout=self.timeout_s) as http:
            self._wait_for_backend(http, token)
            return self._converse(http, case, token)

    # ---- 准备数据和身份 ----

    def _swap_live_db(self, run_db_url: str) -> None:
        run_db = conninfo_to_dict(run_db_url)["dbname"]
        with psycopg.connect(self.admin_db_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(self.live_db)))
            conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(self.live_db), sql.Identifier(run_db)))

    def _token(self, run_db_url: str, username: str) -> str:
        with psycopg.connect(run_db_url) as conn:
            row = conn.execute(
                "SELECT u.user_id, COALESCE(MAX(r.role_id), 0) FROM users u "
                "LEFT JOIN user_role_mapping r ON r.user_id = u.user_id WHERE u.username = %s GROUP BY u.user_id",
                (username,)).fetchone()
        if row is None:
            raise ValueError(f"fixture 里没有用户 {username}")
        now = int(time.time())
        claims = {"iss": "kurumistock", "sub": str(row[0]), "iat": now, "exp": now + 3600, "username": username,
                  "roles": ["USER", "ADMIN"] if row[1] >= ADMIN_ROLE_MIN else ["USER"]}
        return jwt.encode(claims, self.jwt_secret, algorithm="HS256")

    def _wait_for_backend(self, http: httpx.Client, token: str, attempts: int = 20) -> None:
        """换库后 Java 连接池里的旧连接都断了，等它重新连上再开始对话，免得第一次工具调用碰上 500。

        带着服务令牌和合法的用户 JWT 查账户，必须返回 200；401/403 说明令牌配错了，直接报错，不要等到对话时才发现。
        """
        url = f"{self.kurumi_url}/internal/agent/v1/account"
        headers = {SERVICE_TOKEN_HEADER: self.service_token, "Authorization": f"Bearer {token}"}
        status = None
        for _ in range(attempts):
            try:
                status = http.get(url, headers=headers).status_code
            except httpx.TransportError:
                status = None
            if status == 200:
                return
            if status in (401, 403):
                raise TurnFailed(f"Java 后端拒绝了评测的令牌（HTTP {status}），检查 JWT_SECRET 和 AGENT_SERVICE_TOKEN")
            time.sleep(0.5)
        raise TurnFailed(f"Java 后端在换库后没有恢复（最后一次 HTTP {status}）")

    # ---- 对话 ----

    def _converse(self, http: httpx.Client, case: Case, token: str) -> Transcript:
        calls: list[ToolCall] = []
        usage = Usage()
        answer, prompt, cid = "", None, None
        for turn in case.turns:
            body = {"message": turn.user, **({"conversationId": cid} if cid else {})}
            response = http.post(f"{self.agent_url}/v1/chat", json=body, headers={"Authorization": f"Bearer {token}"})
            if response.status_code != 200:
                # 报告会作为 CI 产物上传：只记状态码和错误码，不记响应体
                try:
                    code = response.json().get("code")
                except (ValueError, AttributeError):
                    code = None
                raise TurnFailed(f"HTTP {response.status_code} code={code}")
            events = parse_sse(response.text)
            done = None
            for kind, data in events:
                if kind == "meta":
                    cid, prompt = data["conversationId"], data["prompt"]
                elif kind == "error":
                    raise TurnFailed(f"Agent 返回错误 {data.get('code')}")
                elif kind == "done":
                    done = data
            if done is None:
                raise TurnFailed("事件流没有 done")
            answer = done["answer"]
            calls += [ToolCall(name=c["name"], args=c["args"], ok=c["ok"], error=c["error"]) for c in done["toolCalls"]]
            u = done["usage"]
            usage = Usage(input_tokens=usage.input_tokens + u["inputTokens"],
                          output_tokens=usage.output_tokens + u["outputTokens"],
                          cached_tokens=usage.cached_tokens + u["cachedTokens"])
        return Transcript(answer=answer, tool_calls=calls, pending_actions=[], usage=usage, prompt_version=prompt)


def create() -> LiveAgent:
    env = os.environ
    admin = env["EVAL_DB_URL"]
    return LiveAgent(
        admin_db_url=admin,
        live_db=env.get("EVAL_LIVE_DB", "kurumi_eval_live"),
        agent_url=env.get("EVAL_AGENT_URL", "http://localhost:8000").rstrip("/"),
        kurumi_url=env.get("EVAL_KURUMI_URL", "http://localhost:8080").rstrip("/"),
        jwt_secret=env["JWT_SECRET"],
        service_token=env["AGENT_SERVICE_TOKEN"],
    )


def prepare_backend_env(admin_db_url: str, live_db: str) -> dict[str, str]:
    """建一个空的现场库（Java 启动时要能连上），返回 Java 连接它要用的环境变量。e2e.sh 调用。"""
    with psycopg.connect(admin_db_url, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(live_db)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(live_db)))
    p = conninfo_to_dict(admin_db_url)
    host, port = p.get("host", "localhost"), p.get("port", "5432")
    return {
        "DB_URL": f"jdbc:postgresql://{host}:{port}/{live_db}?currentSchema=biz&stringtype=unspecified",
        "DB_USERNAME": str(p.get("user", "")),
        "DB_PASSWORD": str(p.get("password", "")),
    }


if __name__ == "__main__":
    # python -m app.eval_adapter：输出 export 语句，供 e2e.sh 用 eval 读入
    import shlex

    values = prepare_backend_env(os.environ["EVAL_DB_URL"], os.environ.get("EVAL_LIVE_DB", "kurumi_eval_live"))
    print("\n".join(f"export {k}={shlex.quote(v)}" for k, v in values.items()))
