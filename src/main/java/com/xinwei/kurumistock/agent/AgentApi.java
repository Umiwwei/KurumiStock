package com.xinwei.kurumistock.agent;

/**
 * Agent 内部接口（/internal/agent/v1/*）的公共常量。设计见 docs/adr/0003 和 docs/agent/design.md。
 * <p>
 * 这组接口只给 Python Agent 服务调用：要同时带服务令牌（{@link #SERVICE_TOKEN_HEADER}）和用户的 JWT，
 * 见 {@code security.AgentSecurityConfig}。契约生成在 docs/api/agent-internal-v1.yaml，不兼容的变更只能走 v2。
 */
public final class AgentApi {

    public static final String PREFIX = "/internal/agent/v1";
    /**
     * 任务级授权（ADR 0029）：只给 Agent 服务调用，不在 v1 前缀下，但和 v1 接口写在同一份契约里。
     * 换取要带委托，续签和撤销只凭服务令牌 + grant_id。
     */
    public static final String TASK_GRANTS_PATH = "/internal/agent/task-grants";
    public static final String SERVICE_TOKEN_HEADER = "X-Service-Token";
    public static final String STOCK_NUMBER = "^\\d{6}$";
    /**
     * 契约里的 operation 扩展：值为 {@code "false"} 的接口只给 Agent 服务自己调用（例如记忆读写），
     * 不是模型工具。Agent 生成类型时把它们放进 SERVICE_OPERATIONS，不进工具表，MCP 也不暴露。
     */
    public static final String TOOL_EXTENSION = "x-agent-tool";
    /**
     * {@link #TOOL_EXTENSION} 的取值：写工具（P4）。只生成待确认记录，进单独的 WRITE_OPERATIONS，MCP 读不到。
     * 请求体字段就是模型的参数，请求头由 Agent 代码填写。
     */
    public static final String TOOL_WRITE = "write";

    public static final String IDEMPOTENCY_KEY_HEADER = "Idempotency-Key";
    public static final String IDEMPOTENCY_KEY = "^[A-Za-z0-9_-]{1,64}$";
    public static final String IDEMPOTENCY_KEY_DESCRIPTION = "幂等键，1–64 位字母、数字、- 或 _。由 Agent 代码生成，不是模型的参数";
    public static final String CONVERSATION_HEADER = "X-Agent-Conversation-Id";
    public static final String CONVERSATION_ID = "^[A-Za-z0-9_-]{1,64}$";
    public static final String CONVERSATION_HEADER_DESCRIPTION = "来自哪个会话，只用于追溯。由 Agent 代码填写，不是模型的参数";
    public static final String PROMPT_HEADER = "X-Agent-Prompt-Ref";
    public static final String PROMPT_REF = "^[A-Za-z0-9_.@-]{1,64}$";
    public static final String PROMPT_HEADER_DESCRIPTION = "当前提示词的「名称@版本」，写进审计日志。由 Agent 代码填写，不是模型的参数";

    private AgentApi() {
    }
}
