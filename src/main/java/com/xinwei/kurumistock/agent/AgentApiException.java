package com.xinwei.kurumistock.agent;

/** Agent 内部接口里的业务错误，由 {@link AgentProblemHandler} 转成 Problem Details。 */
public class AgentApiException extends RuntimeException {

    private final AgentError error;

    public AgentApiException(AgentError error, String detail) {
        super(detail);
        this.error = error;
    }

    public AgentError error() {
        return error;
    }
}
