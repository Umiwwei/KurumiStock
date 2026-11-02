"""MCP 只读适配器的配置，全部来自环境变量。

MCP 是独立进程（ADR 0003），只读适配器不需要 Agent 服务那套完整配置（模型、RAG、预算），
所以这里单独定义一份最小的配置，不继承 app.config.Settings：环境里即使有 RAG_ENABLED 之类的
变量，也不会让适配器因为无关的必填项起不来。

公开地址：`MCP_PUBLIC_URL` 是适配器对外公开的地址，用作 SDK `AuthSettings` 的 resource server URL；
`MCP_ISSUER_URL` 是 OAuth 未落地前的 issuer 占位（默认同 `MCP_PUBLIC_URL`）。OAuth 还没实现，
这两个值目前只出现在受保护资源元数据/WWW-Authenticate 里，不是授权服务端点；部署在反向代理/TLS
后面时必须显式配置成外部可访问的 https 地址（ADR 0017）。

传输安全：`KURUMI_API_URL` 指向非 loopback 地址时必须用 https（用户 JWT 和服务令牌都会经它
转发，生产必须 TLS）；本地开发确需明文 http 时显式设置 `ALLOW_INSECURE_INTERNAL_HTTP=true`
（默认 false）。loopback（127.0.0.0/8、::1、localhost）允许明文 http。

密钥用 SecretStr 保存，打印配置时显示为 **********；启动缺配置时的可读错误由 __main__ 给出，
只报字段名，不回显环境变量里的值。
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 和 Java 的 AgentSecurityConfig / SecurityConfig 一致：JWT_SECRET、AGENT_SERVICE_TOKEN 至少 32 字节
MIN_SECRET_BYTES = 32
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _is_loopback(host: str) -> bool:
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _validate_http_url(value: str, field: str) -> str:
    """校验是带 host 的 http(s) 地址并去掉结尾斜杠。

    先 urlparse 再 rstrip：直接 rstrip("/") 会把不合法但以 http:// 开头的值变成 http:，
    掩盖错误（DeepSeek 审阅指出）。
    """
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{field} 必须是带 host 的 http:// 或 https:// 地址")
    return value.rstrip("/")


class McpSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", frozen=True)

    # 用户身份：校验 Java 签发的 JWT（HS256），和后端的 JWT_SECRET 是同一个值
    jwt_secret: SecretStr = Field(alias="JWT_SECRET")
    jwt_issuer: str = Field(default="kurumistock", alias="JWT_ISSUER")

    # Java 后端：内部接口 /internal/agent/v1/* 的地址和服务令牌（和后端的 AGENT_SERVICE_TOKEN 是同一个值）。
    # 非 loopback 地址必须 https（用户 JWT 和服务令牌都会经它转发，生产必须 TLS）；本地开发临时用明文
    # http 时显式打开 ALLOW_INSECURE_INTERNAL_HTTP=true。
    kurumi_api_url: str = Field(alias="KURUMI_API_URL")
    agent_service_token: SecretStr = Field(alias="AGENT_SERVICE_TOKEN")
    kurumi_api_timeout_s: float = Field(default=10.0, gt=0, alias="KURUMI_API_TIMEOUT_S")
    allow_insecure_internal_http: bool = Field(default=False, alias="ALLOW_INSECURE_INTERNAL_HTTP")

    # 监听地址。默认只听本机：适配器只读，但也没有 OAuth/scope，先由反向代理或内网限制对外暴露（ADR 0017）
    mcp_host: str = Field(default="127.0.0.1", alias="MCP_HOST")
    mcp_port: int = Field(default=19000, ge=1, le=65535, alias="MCP_PORT")

    # 对外公开的地址（resource server URL）；不配时按监听地址推导。反向代理/TLS 部署要显式配 https 外部地址。
    mcp_public_url: str | None = Field(default=None, alias="MCP_PUBLIC_URL")
    # OAuth 未落地前的 issuer 占位（默认同 public_url）；接入 OAuth 后改由授权服务器提供，见 ADR 0017
    mcp_issuer_url: str | None = Field(default=None, alias="MCP_ISSUER_URL")

    @field_validator("agent_service_token", "jwt_secret")
    @classmethod
    def _long_enough(cls, v: SecretStr, info) -> SecretStr:
        if len(v.get_secret_value().encode()) < MIN_SECRET_BYTES:
            raise ValueError(f"{info.field_name} 至少 {MIN_SECRET_BYTES} 字节")
        return v

    @field_validator("kurumi_api_url")
    @classmethod
    def _kurumi_api_url(cls, v: str) -> str:
        return _validate_http_url(v, "KURUMI_API_URL")

    @field_validator("mcp_public_url")
    @classmethod
    def _public_url(cls, v: str | None) -> str | None:
        return None if v is None else _validate_http_url(v, "MCP_PUBLIC_URL")

    @field_validator("mcp_issuer_url")
    @classmethod
    def _issuer_url(cls, v: str | None) -> str | None:
        return None if v is None else _validate_http_url(v, "MCP_ISSUER_URL")

    @model_validator(mode="after")
    def _internal_http_needs_tls(self) -> McpSettings:
        parsed = urlparse(self.kurumi_api_url)
        if parsed.scheme == "http" and not _is_loopback(parsed.hostname or ""):
            if not self.allow_insecure_internal_http:
                raise ValueError(
                    "KURUMI_API_URL 指向非本机地址时必须使用 https（生产必须 TLS）；"
                    "本地开发确需明文 http 时显式设置 ALLOW_INSECURE_INTERNAL_HTTP=true"
                )
        return self

    @property
    def public_url(self) -> str:
        """适配器对外公开的基地址（AuthSettings.resource_server_url）。"""
        return self.mcp_public_url or f"http://{self.mcp_host}:{self.mcp_port}"

    @property
    def issuer_url(self) -> str:
        """OAuth 未落地前的 issuer 占位（默认同 public_url）。"""
        return self.mcp_issuer_url or self.public_url
