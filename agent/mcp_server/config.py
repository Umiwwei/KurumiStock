"""MCP 只读适配器的配置，全部来自环境变量。

MCP 是独立进程（ADR 0003），只读适配器不需要 Agent 服务那套完整配置（模型、RAG、预算），
所以这里单独定义一份最小的配置，不继承 app.config.Settings：环境里即使有 RAG_ENABLED 之类的
变量，也不会让适配器因为无关的必填项起不来。

密钥用 SecretStr 保存，打印配置时显示为 **********；启动缺配置时的可读错误由 __main__ 给出，
只报字段名，不回显环境变量里的值。
"""

from __future__ import annotations

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 和 Java 的 AgentSecurityConfig / SecurityConfig 一致：JWT_SECRET、AGENT_SERVICE_TOKEN 至少 32 字节
MIN_SECRET_BYTES = 32


class McpSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", frozen=True)

    # 用户身份：校验 Java 签发的 JWT（HS256），和后端的 JWT_SECRET 是同一个值
    jwt_secret: SecretStr = Field(alias="JWT_SECRET")
    jwt_issuer: str = Field(default="kurumistock", alias="JWT_ISSUER")

    # Java 后端：内部接口 /internal/agent/v1/* 的地址和服务令牌（和后端的 AGENT_SERVICE_TOKEN 是同一个值）
    kurumi_api_url: str = Field(alias="KURUMI_API_URL")
    agent_service_token: SecretStr = Field(alias="AGENT_SERVICE_TOKEN")
    kurumi_api_timeout_s: float = Field(default=10.0, gt=0, alias="KURUMI_API_TIMEOUT_S")

    # 监听地址。默认只听本机：适配器只读，但也没有 OAuth/scope，先由反向代理或内网限制对外暴露（ADR 0017）
    mcp_host: str = Field(default="127.0.0.1", alias="MCP_HOST")
    mcp_port: int = Field(default=19000, ge=1, le=65535, alias="MCP_PORT")

    @field_validator("agent_service_token", "jwt_secret")
    @classmethod
    def _long_enough(cls, v: SecretStr, info) -> SecretStr:
        if len(v.get_secret_value().encode()) < MIN_SECRET_BYTES:
            raise ValueError(f"{info.field_name} 至少 {MIN_SECRET_BYTES} 字节")
        return v

    @field_validator("kurumi_api_url")
    @classmethod
    def _http_url(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError("KURUMI_API_URL 必须是 http:// 或 https:// 地址")
        return v.rstrip("/")

    @property
    def public_url(self) -> str:
        """本适配器的公开基地址。SDK 的 AuthSettings 需要 issuer/resource URL（OAuth 后置，暂不对外提供授权端点）。"""
        return f"http://{self.mcp_host}:{self.mcp_port}"
