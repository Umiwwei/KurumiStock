"""验证 Java 的短期 RSA 委托，转发到内部 API；不持有登录签名密钥。

身份只来自已验签的 sub；检查发行方、精确受众、用途、read scope 和最多十分钟的寿命。
凭据不进入模型上下文、日志或交互事件。
"""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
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


class TaskCredentials:
    """后台任务的凭据（ADR 0029）：Java 任务级授权的引用加当前的任务令牌，只在内存里，运行中由续签协程更新。

    令牌不进 repr、日志、事件和追踪。``failed`` 表示 Java 明确告知授权已撤销或过期（401），任务在下一个
    模型/工具边界以 auth_expired 结束；5xx、超时之类的临时故障不会置位。
    ``refresh`` 由任务注册表设置：工具调用被 Java 以 401 拒绝时，马上续签一次确认授权是否还有效
    （成功返回 True，工具调用可以用新令牌重试一次；授权已失效时置 failed 并返回 False）。
    """

    __slots__ = ("grant_id", "_token", "expires_at", "not_after", "failed", "refresh")

    def __init__(self, grant_id: str, token: str, expires_at: float, not_after: float):
        self.grant_id = grant_id
        self._token = token
        # 令牌的 exp 和授权的 not_after，都是 epoch 秒
        self.expires_at = expires_at
        self.not_after = not_after
        self.failed = False
        self.refresh: Callable[[], Awaitable[bool]] | None = None

    @property
    def token(self) -> str:
        return self._token

    def update(self, token: str, expires_at: float) -> None:
        self._token = token
        self.expires_at = expires_at

    def __repr__(self) -> str:
        return f"TaskCredentials(grant_id={self.grant_id!r}, not_after={self.not_after})"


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
    # 后台任务（/v1/tasks）用任务级授权的凭据代替委托调 Java；对话（/v1/chat）为 None，仍然用 token
    credentials: TaskCredentials | None = field(default=None, repr=False, compare=False)

    @property
    def bearer(self) -> str:
        """调 Java 内部接口时带的令牌：任务有授权凭据时用当前的任务令牌，否则是请求带来的委托。"""
        return self.credentials.token if self.credentials is not None else self.token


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
