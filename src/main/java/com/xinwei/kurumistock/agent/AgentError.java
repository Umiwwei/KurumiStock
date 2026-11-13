package com.xinwei.kurumistock.agent;

import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;

import java.net.URI;

/**
 * Agent 内部接口的错误码。响应体是 RFC 9457 Problem Details，{@code code} 字段给 Agent 判断怎么处理
 * （比如股票不存在时让模型改用 search_stocks），{@code detail} 只用于日志和调试，不直接展示给用户。
 */
public enum AgentError {

    SERVICE_UNAUTHORIZED(HttpStatus.UNAUTHORIZED, "服务令牌缺失或无效"),
    UNAUTHENTICATED(HttpStatus.UNAUTHORIZED, "用户令牌缺失、无效或已过期"),
    FORBIDDEN(HttpStatus.FORBIDDEN, "没有权限"),
    INVALID_ARGUMENT(HttpStatus.BAD_REQUEST, "参数不合法"),
    ACCOUNT_NOT_FOUND(HttpStatus.NOT_FOUND, "当前用户没有资金账户"),
    STOCK_NOT_FOUND(HttpStatus.NOT_FOUND, "股票代码不存在"),
    QUOTE_NOT_FOUND(HttpStatus.NOT_FOUND, "这只股票暂无行情数据"),
    NOT_FOUND(HttpStatus.NOT_FOUND, "接口不存在"),
    MEMORY_DISABLED(HttpStatus.CONFLICT, "用户关闭了记忆，或还没看过记忆说明"),
    IDEMPOTENCY_KEY_REUSED(HttpStatus.CONFLICT, "同一个 Idempotency-Key 已经用于另一个请求体"),
    TASK_GRANT_CONFLICT(HttpStatus.CONFLICT, "这个委托已经换给了另一个任务，或请求的 scope 与已有授权不一致"),
    TASK_GRANT_REVOKED(HttpStatus.CONFLICT, "这个委托换取的授权已被撤销，请用新的委托重新换取"),
    TASK_GRANT_INACTIVE(HttpStatus.UNAUTHORIZED, "任务授权已撤销、已过期或不存在"),
    INSUFFICIENT_BALANCE(HttpStatus.UNPROCESSABLE_CONTENT, "可用资金不足"),
    INSUFFICIENT_POSITION(HttpStatus.UNPROCESSABLE_CONTENT, "持仓数量不足"),
    ORDER_NOT_FOUND(HttpStatus.NOT_FOUND, "没有这张挂单中的订单"),
    ALREADY_IN_WATCHLIST(HttpStatus.CONFLICT, "这只股票已经在自选里"),
    NOT_IN_WATCHLIST(HttpStatus.CONFLICT, "这只股票不在自选里"),
    TOO_MANY_PENDING_ACTIONS(HttpStatus.CONFLICT, "待确认的操作太多，请先处理已有的"),
    AGENT_WRITES_DISABLED(HttpStatus.SERVICE_UNAVAILABLE, "助手的写操作已关闭"),
    PENDING_ACTION_NOT_FOUND(HttpStatus.NOT_FOUND, "没有这条待确认操作"),
    PENDING_ACTION_NOT_PENDING(HttpStatus.CONFLICT, "这条操作已经处理过了"),
    PENDING_ACTION_EXPIRED(HttpStatus.CONFLICT, "这条操作已经过期"),
    ARGS_HASH_MISMATCH(HttpStatus.CONFLICT, "确认的内容和记录不一致"),
    INTERNAL(HttpStatus.INTERNAL_SERVER_ERROR, "服务内部错误");

    private final HttpStatus status;
    private final String title;

    AgentError(HttpStatus status, String title) {
        this.status = status;
        this.title = title;
    }

    public HttpStatus status() {
        return status;
    }

    /** 小写下划线形式，例如 stock_not_found。 */
    public String code() {
        return name().toLowerCase();
    }

    public ProblemDetail problem(String detail) {
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(status, detail != null ? detail : title);
        problem.setType(URI.create("urn:kurumistock:agent:" + code()));
        problem.setTitle(title);
        problem.setProperty("code", code());
        return problem;
    }
}
