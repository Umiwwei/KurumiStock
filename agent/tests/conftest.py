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

    import jwt

    now = int(time.time())
    claims = {"iss": issuer, "sub": str(user_id), "iat": now, "exp": now + expires_in, "username": username,
              "aud": ["kurumistock-agent", "kurumistock-internal"], "token_use": "agent-delegation",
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
