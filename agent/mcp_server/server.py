"""MCP 只读适配器进程：独立于 Agent 服务，可单独下线（ADR 0003、ADR 0017）。

create_app(settings) 返回 ASGI app，`python -m mcp_server` 用 uvicorn 启动。
启动时不连 Java：httpx.AsyncClient 在 lifespan 里创建，真正收到 tools/call 才发请求；
适配器不直连业务库，也不加载 Agent 服务的模型/RAG/预算配置。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult

from app.kurumi.client import KurumiApiError, KurumiClient

from .auth import JwtTokenVerifier
from .config import McpSettings
from .tools import build_tools, error_result, success_result

log = logging.getLogger(__name__)

SERVER_NAME = "kurumistock-mcp"
SERVER_VERSION = "0.1.0"
INSTRUCTIONS = (
    "KurumiStock 的只读行情与账户数据。所有工具都用调用方自己的登录身份（JWT）读取其有权访问的数据，"
    "没有下单、加自选等写操作。"
)


class _Backend:
    """转发到 Java 内部接口的薄层；KurumiClient 在 lifespan 里建，启动时不会连接 Java。"""

    def __init__(self, settings: McpSettings):
        self._settings = settings
        self._client: KurumiClient | None = None

    @asynccontextmanager
    async def lifespan(self, _server: MCPServer) -> AsyncIterator[None]:
        async with httpx.AsyncClient(
            base_url=self._settings.kurumi_api_url,
            timeout=self._settings.kurumi_api_timeout_s,
        ) as http:
            self._client = KurumiClient(http, self._settings.agent_service_token.get_secret_value())
            try:
                yield
            finally:
                self._client = None

    async def call(self, name: str, args: Any, token: str) -> CallToolResult:
        client = self._client
        if client is None:  # 正常不会发生：工具只会在 lifespan 内被调用
            log.error("MCP 适配器尚未启动完成，拒绝调用工具 %s", name)
            return error_result("adapter_not_ready")
        try:
            result = await client.call(name, args, token)
        except KurumiApiError as e:
            # 只记错误码和状态；KurumiClient 的日志也不含请求头和 token
            log.warning("工具 %s 调用 Java 失败：code=%s status=%s", name, e.code, e.status)
            return error_result(e.code, e.status)
        return success_result(result.raw)


def create_server(settings: McpSettings) -> MCPServer:
    backend = _Backend(settings)
    return MCPServer(
        name=SERVER_NAME,
        version=SERVER_VERSION,
        instructions=INSTRUCTIONS,
        tools=build_tools(backend.call),
        token_verifier=JwtTokenVerifier(settings.jwt_secret.get_secret_value(), settings.jwt_issuer),
        auth=AuthSettings(
            issuer_url=settings.public_url,
            resource_server_url=settings.public_url,
            required_scopes=[],
            # issuer/过期等由 JwtTokenVerifier 自己校验；OAuth 与 scope 后置，暂不按 RFC 8707 的 resource 校验
            validate_token_resource=False,
        ),
        lifespan=backend.lifespan,
    )


def create_app(settings: McpSettings):
    """MCP 的 ASGI app（Streamable HTTP）。host 传给 SDK 用于它默认的 localhost DNS rebinding 保护。"""
    return create_server(settings).streamable_http_app(host=settings.mcp_host)
