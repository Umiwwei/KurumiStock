package com.xinwei.kurumistock.agent;

/**
 * Agent 内部接口（/internal/agent/v1/*）的公共常量。设计见 docs/adr/0003 和 docs/agent/design.md。
 * <p>
 * 这组接口只给 Python Agent 服务调用：要同时带服务令牌（{@link #SERVICE_TOKEN_HEADER}）和用户的 JWT，
 * 见 {@code security.AgentSecurityConfig}。契约生成在 docs/api/agent-internal-v1.yaml，不兼容的变更只能走 v2。
 */
public final class AgentApi {

    public static final String PREFIX = "/internal/agent/v1";
    public static final String SERVICE_TOKEN_HEADER = "X-Service-Token";
    public static final String STOCK_NUMBER = "^\\d{6}$";

    private AgentApi() {
    }
}
