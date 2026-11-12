"""验证仅限 MCP 和内部 API 的短期 RSA 委托；验签逻辑与 app.auth 共用。

MCP 只接受 agent:read，服务工具表仍然只有只读操作；登录令牌和 Agent 聊天委托均不能代用。
"""

from __future__ import annotations

import logging

import jwt
from mcp.server.auth.provider import AccessToken

from app.auth import delegation_claims

log = logging.getLogger(__name__)

ALGORITHM = "RS256"


class JwtTokenVerifier:
    """用户 JWT → AccessToken。无效（签名、issuer、过期、缺 claim、sub 不是数字）一律返回 None → 401。"""

    def __init__(self, public_key: str | None, issuer: str, jwks_url: str = ""):
        # SecretStr 只在构造时取值，字符串不会出现在 repr/日志里
        self._public_key = public_key
        self._issuer = issuer
        self._jwks_url = jwks_url

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = delegation_claims(token, issuer=self._issuer, public_key=self._public_key,
                                        jwks_url=self._jwks_url, audience="kurumistock-mcp")
            user_id = int(claims["sub"])
        except (jwt.PyJWTError, ValueError) as e:
            # 只记异常类型，token 原文和 claim 内容都不进日志
            log.debug("拒绝 JWT：%s", type(e).__name__)
            return None
        return AccessToken(
            token=token,
            client_id=str(user_id),
            scopes=claims["scope"].split(),
            # 权限模型（scope）和 OAuth 后置；P2 只区分「已登录用户」，RBAC 继续由 Java 按 JWT 里的 roles 做
            subject=str(user_id),
            claims={"iss": claims["iss"], "sub": str(user_id)},
            expires_at=int(claims["exp"]),
        )
