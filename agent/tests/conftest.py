import os

import pytest

from evals import dataset
from evals.db import EvalDatabase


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


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings():
    from app.config import Settings

    return Settings(AGENT_SERVICE_TOKEN=TEST_SERVICE_TOKEN, JWT_SECRET=TEST_JWT_SECRET,
                    KURUMI_API_URL="http://kurumi.test")


def make_token(user_id: int = 1001, username: str = "eval_alice", admin: bool = False, *,
               secret: str = TEST_JWT_SECRET, issuer: str = "kurumistock", expires_in: int = 3600, **extra) -> str:
    """按 Java TokenService 的格式签一个 JWT。"""
    import time

    import jwt

    now = int(time.time())
    claims = {"iss": issuer, "sub": str(user_id), "iat": now, "exp": now + expires_in, "username": username,
              "roles": ["USER", "ADMIN"] if admin else ["USER"], **extra}
    return jwt.encode(claims, secret, algorithm="HS256")
