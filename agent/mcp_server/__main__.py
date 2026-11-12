"""启动 MCP 只读适配器：`uv run python -m mcp_server`（在 agent/ 目录下）。

监听地址走 MCP_HOST / MCP_PORT（默认 127.0.0.1:19000）。配置缺失或非法时给可读错误并以 2 退出；
错误信息只有字段名和 pydantic 的说明，不回显环境变量里的值（可能是密钥）。
"""

from __future__ import annotations

import sys

import uvicorn
from pydantic import ValidationError

from app.auth import assert_runtime_environment

from .config import McpSettings
from .server import create_app

CONFIG_HINT = "需要配置 AGENT_SERVICE_TOKEN、KURUMI_API_URL；只接收 Java 签发的 MCP 委托凭据"


def describe_config_error(error: ValidationError) -> str:
    problems = []
    for item in error.errors():
        field = ".".join(str(part) for part in item["loc"]) or "配置"
        # 只取字段名和说明；不用 str(error)，那里面可能带出用户填的值（密钥）
        problems.append(f"{field}: {item['msg']}")
    return "；".join(problems)


def main() -> None:
    try:
        assert_runtime_environment()
        settings = McpSettings()
    except ValidationError as error:
        print(f"MCP 适配器配置错误：{describe_config_error(error)}", file=sys.stderr)
        print(CONFIG_HINT, file=sys.stderr)
        raise SystemExit(2) from None
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2) from None
    uvicorn.run(create_app(settings), host=settings.mcp_host, port=settings.mcp_port, log_level="info")


if __name__ == "__main__":
    main()
