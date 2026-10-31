"""用户身份只来自 Java 签发的 JWT（docs/agent/design.md「架构」）。

- Agent 用和 Java 相同的 JWT_SECRET 校验签名、签发者和过期时间，从 sub 取 userId、从 roles 判断是否管理员；
- 调 Java 内部接口时原样转发这个 JWT，Java 自己再校验一遍并从中取 userId；
- 模型看到的工具参数里没有 userId，也没有任何能换成别人身份的入口。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import jwt
from fastapi import HTTPException, Request, status

from .config import Settings

ALGORITHM = "HS256"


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
        claims = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[ALGORITHM],
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "exp", "iss"]},
        )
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
