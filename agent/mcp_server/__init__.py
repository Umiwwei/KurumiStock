"""KurumiStock 的 MCP 只读适配器（独立进程，见 docs/adr/0017-mcp-readonly-adapter.md）。

工具与 Java 内部只读接口一一对应，自身不含业务逻辑；本模块不加载 Agent 服务的模型、RAG、预算等配置，
也不直连业务库。启动方式：`uv run python -m mcp_server`（在 agent/ 目录下，需要 JWT_SECRET、
AGENT_SERVICE_TOKEN、KURUMI_API_URL）。
"""
