"""校验用户 JWT（HS256），接 SDK 的 TokenVerifier 给 Streamable HTTP 的鉴权中间件用。

校验口径和 Java 的 TokenService/SecurityConfig、Agent 的 app.auth 一致：同一个 JWT_SECRET、
issuer=kurumistock、必须有 sub/exp/iss，sub 就是 userId。MCP 适配器是独立进程、不加载
Agent 的配置，所以这里保留一份等价的校验逻辑；改校验口径时三处要一起改（ADR 0017）。

Token 原文只用于转发给 Java（Authorization: Bearer <用户原始 JWT>）：不写日志、不返回给客户端，
连异常信息里也只记类型。
"""

from __future__ import annotations

import logging

import jwt
from mcp.server.auth.provider import AccessToken

log = logging.getLogger(__name__)

ALGORITHM = "HS256"


class JwtTokenVerifier:
    """用户 JWT → AccessToken。无效（签名、issuer、过期、缺 claim、sub 不是数字）一律返回 None → 401。"""

    def __init__(self, secret: str, issuer: str):
        # SecretStr 只在构造时取值，字符串不会出现在 repr/日志里
        self._secret = secret
        self._issuer = issuer

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=[ALGORITHM],
                issuer=self._issuer,
                options={"require": ["sub", "exp", "iss"]},
            )
            user_id = int(claims["sub"])
        except (jwt.PyJWTError, ValueError) as e:
            # 只记异常类型，token 原文和 claim 内容都不进日志
            log.debug("拒绝 JWT：%s", type(e).__name__)
            return None
        return AccessToken(
            token=token,
            client_id=str(user_id),
            scopes=[],
            # 权限模型（scope）和 OAuth 后置；P2 只区分「已登录用户」，RBAC 继续由 Java 按 JWT 里的 roles 做
            subject=str(user_id),
            claims={"iss": claims["iss"], "sub": str(user_id)},
            expires_at=int(claims["exp"]),
        )
