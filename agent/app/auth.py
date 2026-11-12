"""验证 Java 的短期 RSA 委托，转发到内部 API；不持有登录签名密钥。

身份只来自已验签的 sub；检查发行方、精确受众、用途、read scope 和最多十分钟的寿命。
凭据不进入模型上下文、日志或交互事件。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache

import jwt
from fastapi import HTTPException, Request, status

from .config import Settings

ALGORITHM = "RS256"
AUDIENCE = "kurumistock-agent"


def assert_runtime_environment() -> None:
    forbidden = ("JWT_SECRET", "AGENT_DELEGATION_PRIVATE_KEY_BASE64", "AGENT_DELEGATION_PRIVATE_KEY_FILE")
    if any(os.environ.get(name) for name in forbidden):
        raise RuntimeError("Agent / MCP 进程不得接收登录或委托签名私钥，请移除 Java 专用环境变量")


@lru_cache(maxsize=8)
def _jwks(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=60, timeout=5)


def delegation_claims(token: str, *, issuer: str, public_key: str | None, jwks_url: str,
                      audience: str = AUDIENCE) -> dict:
    if jwt.get_unverified_header(token).get("alg") != ALGORITHM:
        raise jwt.InvalidAlgorithmError("invalid_delegation_algorithm")
    key = public_key or _jwks(jwks_url).get_signing_key_from_jwt(token).key
    claims = jwt.decode(token, key, algorithms=[ALGORITHM], issuer=issuer, audience=audience,
                        options={"require": ["sub", "exp", "iat", "iss", "aud", "scope", "token_use"]})
    if (len(claims["aud"]) != 2 or set(claims["aud"]) != {audience, "kurumistock-internal"}
            or claims["token_use"] != "agent-delegation"
            or not isinstance(claims["scope"], str) or "agent:read" not in claims["scope"].split()
            or not set(claims["scope"].split()).issubset({"agent:read", "agent:memory", "agent:propose"})
            or (audience == "kurumistock-mcp" and set(claims["scope"].split()) != {"agent:read"})
            or float(claims["exp"]) - float(claims["iat"]) > 600):
        raise jwt.InvalidTokenError("invalid_delegation")
    return claims


@dataclass(frozen=True)
class CurrentUser:
    user_id: int
    username: str
    admin: bool
    # 原始 JWT，只用于转发给 Java；不写日志、不交给模型，也不参与比较和哈希
    token: str = field(repr=False, compare=False)
    # JWT 的 exp（epoch 秒）。M2 后台任务用它推导「身份过期」的单调时钟 deadline；不参与比较和哈希
    # （同一个用户不同次登录的 token 过期时间不同，比较用户身份时不该受影响）
    expires_at: float | None = field(default=None, compare=False)


class InvalidToken(Exception):
    pass


def verify_token(token: str, settings: Settings) -> CurrentUser:
    try:
        claims = delegation_claims(token, issuer=settings.jwt_issuer, public_key=settings.delegation_public_key,
                                    jwks_url=f"{settings.kurumi_api_url.rstrip('/')}/.well-known/agent-jwks.json")
        user_id = int(claims["sub"])
    except (jwt.PyJWTError, ValueError) as e:
        raise InvalidToken(type(e).__name__) from e
    roles = claims.get("roles") or []
    return CurrentUser(
        user_id=user_id,
        username=str(claims.get("username") or ""),
        admin=isinstance(roles, list) and "ADMIN" in roles,
        token=token,
        expires_at=float(claims["exp"]),
    )


def current_user(request: Request) -> CurrentUser:
    """FastAPI 依赖：从 Authorization: Bearer 取出并校验 JWT，失败返回 401。配置取自 app.state.settings。"""
    settings: Settings = request.app.state.settings
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"code": "unauthenticated"},
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        return verify_token(token.strip(), settings)
    except InvalidToken:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"code": "unauthenticated"},
                            headers={"WWW-Authenticate": "Bearer"}) from None
