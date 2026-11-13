import os

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from evals import dataset
from evals.db import EvalDatabase


@pytest.fixture(autouse=True)
def _no_provider_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """开发者环境里配了 Go 的 Key 时，测试也不能真的走主供应商。要测的用例自己 setenv。"""
    for name in ("OPENCODE_API_KEY", "OPENCODE_BASE_URL", "OPENCODE_MODEL", "MODEL_SESSION_ID",
                 "AGENT_RELEASE_PROFILE", "JWT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_DELEGATION_PUBLIC_KEY", TEST_PUBLIC_KEY)


@pytest.fixture(scope="session")
def ds() -> dataset.Dataset:
    return dataset.load()


@pytest.fixture(scope="session")
def eval_db(ds: dataset.Dataset) -> EvalDatabase:
    """需要真实 PostgreSQL；没有设置 EVAL_DB_URL 时跳过。"""
    url = os.environ.get("EVAL_DB_URL")
    if not url:
        pytest.skip("未设置 EVAL_DB_URL")
    db = EvalDatabase(url, ds, prefix="kurumi_evaltest")
    db.prepare()
    return db


# 下面是 Agent 服务（app/）测试用的公共夹具
TEST_JWT_SECRET = "test-jwt-secret-0123456789abcdef0123456789"
TEST_SERVICE_TOKEN = "test-service-token-0123456789abcdef012345"
TEST_RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
TEST_OTHER_RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
TEST_PUBLIC_KEY = TEST_RSA_KEY.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings(tmp_path):
    from app.config import Settings

    return Settings(AGENT_SERVICE_TOKEN=TEST_SERVICE_TOKEN, AGENT_DELEGATION_PUBLIC_KEY=TEST_PUBLIC_KEY,
                    KURUMI_API_URL="http://kurumi.test", AGENT_STATE_DIR=str(tmp_path / "state"))


def make_token(user_id: int = 1001, username: str = "eval_alice", admin: bool = False, *,
               secret: str = TEST_JWT_SECRET, issuer: str = "kurumistock", expires_in: int = 600, **extra) -> str:
    """按 Java TokenService 的格式签一个 JWT。"""
    import time
    import uuid

    import jwt

    now = int(time.time())
    # jti：和 Java 签发的委托一样每个令牌唯一（任务授权按它防重放）
    claims = {"jti": uuid.uuid4().hex, "iss": issuer, "sub": str(user_id), "iat": now, "exp": now + expires_in,
              "username": username, "aud": ["kurumistock-agent", "kurumistock-internal"],
              "token_use": "agent-delegation",
              "scope": "agent:read agent:memory agent:propose",
              "roles": ["USER", "ADMIN"] if admin else ["USER"], **extra}
    return jwt.encode(claims, TEST_RSA_KEY if secret == TEST_JWT_SECRET else TEST_OTHER_RSA_KEY, algorithm="RS256")


class FakeModel:
    """按脚本回复的模型：每次调用取 script 里的下一项。项是 ModelResponse，或者一个异常（模拟模型故障）。"""

    name = "fake-model"

    def __init__(self, *script):
        self.script = list(script)
        self.calls = []  # 每次调用的 (messages, 工具名列表或 None, max_tokens)

    async def stream(self, messages, tools, max_tokens):
        from app.model import TextDelta

        self.calls.append(([dict(m) for m in messages], [t.name for t in tools] if tools else None, max_tokens))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if item.text:
            yield TextDelta(item.text)
        yield item


def reply(text="", *calls, input_tokens=100, output_tokens=20, finish_reason=None):
    """构造一次模型响应；calls 是 (工具名, 参数 dict) 。"""
    import json

    from app.model import ModelResponse, ModelToolCall, ModelUsage

    tool_calls = [ModelToolCall(f"call_{i}", name, json.dumps(args)) for i, (name, args) in enumerate(calls)]
    return ModelResponse(text, tool_calls, ModelUsage(input_tokens, output_tokens, 0),
                         finish_reason or ("tool_calls" if calls else "stop"))


class GrantJava:
    """模拟 Java 的任务授权接口（ADR 0029），其余请求转给 inner。

    令牌是 `task-token-N` 形式的假串，Java 的内部接口模拟看到它和看到委托一样用。
    授权的 not_after 默认取委托里的 lexp（没有就取 exp），和 Java 一致；`not_after_in` 可以固定成现在起多少秒。
    测试可以改 `create_status`、`renew_status`（None = 正常）模拟 Java 故障，
    读 `grants`（grant_id → 状态）、`calls`（method path）断言交互。
    """

    def __init__(self, inner=None, *, ttl_s: float = 1800, not_after_in: float | None = None):
        import itertools

        self.inner = inner
        self.ttl_s = ttl_s
        self.not_after_in = not_after_in
        self.create_status: int | None = None
        self.create_code = "internal"
        self.renew_status: int | None = None
        self.revoke_status: int | None = None
        self.grants: dict[str, dict] = {}
        self.calls: list[str] = []
        self.created = 0
        self.renewed = 0
        self.tokens_seen: list[str] = []
        self._ids = itertools.count(1)
        self._tokens = itertools.count(1)

    @staticmethod
    def _problem(status: int, code: str):
        import httpx

        return httpx.Response(status, json={"type": "about:blank", "title": code, "status": status, "code": code})

    def _grant(self, grant_id: str):
        import httpx

        grant = self.grants[grant_id]
        import time

        return httpx.Response(200, json={
            "grantId": grant_id, "token": f"task-token-{next(self._tokens)}", "notAfter": int(grant["not_after"]),
            "expiresAt": int(min(time.time() + self.ttl_s, grant["not_after"]))})

    def __call__(self, request):
        import json
        import time

        import httpx

        path = request.url.path
        auth = request.headers.get("authorization", "")
        if auth.startswith("Bearer task-token-"):
            self.tokens_seen.append(auth.removeprefix("Bearer "))
        if not path.startswith("/internal/agent/task-grants"):
            return self.inner(request) if self.inner is not None else httpx.Response(404)
        self.calls.append(f"{request.method} {path}")
        if request.method == "POST" and path == "/internal/agent/task-grants":
            if self.create_status is not None:
                return self._problem(self.create_status, self.create_code)
            body = json.loads(request.content)
            # 和 Java 一样：同一个委托（jti）同任务返回同一份授权，换给别的任务 409
            import jwt

            delegation = auth.removeprefix("Bearer ")
            claims = jwt.decode(delegation, options={"verify_signature": False})
            jti = claims.get("jti", delegation)
            for existing_id, existing in self.grants.items():
                if existing["jti"] == jti:
                    if existing["task_id"] != body["taskId"]:
                        return self._problem(409, "task_grant_conflict")
                    if existing["revoked"]:
                        return self._problem(409, "task_grant_revoked")
                    return self._grant(existing_id)
            self.created += 1
            grant_id = f"00000000-0000-4000-8000-{next(self._ids):012d}"
            not_after = (time.time() + self.not_after_in if self.not_after_in is not None
                         else float(claims.get("lexp", claims["exp"])))
            self.grants[grant_id] = {"task_id": body["taskId"], "scopes": body["scopes"], "revoked": False,
                                     "not_after": not_after,
                                     "delegation": delegation, "jti": jti}
            return self._grant(grant_id)
        grant_id = path.split("/")[4]
        if request.method == "POST" and path.endswith("/renew"):
            if self.renew_status is not None:
                code = "task_grant_inactive" if self.renew_status == 401 else "internal"
                return self._problem(self.renew_status, code)
            grant = self.grants.get(grant_id)
            if grant is None or grant["revoked"] or grant["not_after"] <= time.time():
                return self._problem(401, "task_grant_inactive")
            self.renewed += 1
            return self._grant(grant_id)
        if request.method == "DELETE":
            if self.revoke_status is not None:
                return self._problem(self.revoke_status, "internal")
            if grant_id in self.grants:
                self.grants[grant_id]["revoked"] = True
            return httpx.Response(200, json={"grantId": grant_id, "revoked": True})
        return httpx.Response(404)
