package com.xinwei.kurumistock.web;

import org.springframework.http.HttpStatus;
import org.springframework.http.HttpStatusCode;

import java.util.Locale;

/**
 * {@code /api/**} 的错误码。响应体是 RFC 9457 Problem Details（{@code application/problem+json}），
 * {@code code} 是稳定的机器可读错误码，客户端按它分支；{@code detail} 是给人看的说明，不要拿来做判断。
 * <p>
 * 名字和 {@code AgentError} 里同义的错误码保持一致（unauthenticated、forbidden、not_found、invalid_argument、
 * insufficient_balance、insufficient_position、internal），前端和 Agent 不用记两套。
 */
public enum ApiError {

    INVALID_ARGUMENT(HttpStatus.BAD_REQUEST, "参数不合法"),
    UNAUTHENTICATED(HttpStatus.UNAUTHORIZED, "未登录，或令牌无效、已过期"),
    FORBIDDEN(HttpStatus.FORBIDDEN, "没有权限"),
    NOT_FOUND(HttpStatus.NOT_FOUND, "资源不存在"),
    METHOD_NOT_ALLOWED(HttpStatus.METHOD_NOT_ALLOWED, "不支持这个请求方法"),
    NOT_ACCEPTABLE(HttpStatus.NOT_ACCEPTABLE, "不支持请求的响应类型"),
    CONFLICT(HttpStatus.CONFLICT, "和资源当前的状态冲突"),
    UNSUPPORTED_MEDIA_TYPE(HttpStatus.UNSUPPORTED_MEDIA_TYPE, "不支持的请求体类型"),
    UNPROCESSABLE(HttpStatus.UNPROCESSABLE_CONTENT, "请求内容无法处理"),
    TOO_MANY_REQUESTS(HttpStatus.TOO_MANY_REQUESTS, "请求太频繁"),
    CLIENT_ERROR(HttpStatus.BAD_REQUEST, "请求有误"),
    SERVICE_UNAVAILABLE(HttpStatus.SERVICE_UNAVAILABLE, "服务暂不可用"),
    INTERNAL(HttpStatus.INTERNAL_SERVER_ERROR, "服务内部错误"),

    /** 下单：这只股票没有行情，不能按市价成交。 */
    QUOTE_UNAVAILABLE(HttpStatus.CONFLICT, "这只股票暂无行情，不能按市价成交"),
    /** 下单：行情已过期，不能按市价成交。 */
    QUOTE_STALE(HttpStatus.CONFLICT, "行情已过期，不能按市价成交"),
    /** 下单：用户没有资产账户。 */
    NO_ACCOUNT(HttpStatus.UNPROCESSABLE_CONTENT, "没有资产账户"),
    INSUFFICIENT_BALANCE(HttpStatus.UNPROCESSABLE_CONTENT, "可用资金不足"),
    INSUFFICIENT_POSITION(HttpStatus.UNPROCESSABLE_CONTENT, "持仓数量不足");

    private final HttpStatus status;
    private final String title;

    ApiError(HttpStatus status, String title) {
        this.status = status;
        this.title = title;
    }

    public HttpStatus status() {
        return status;
    }

    public String title() {
        return title;
    }

    /** 小写下划线形式，例如 insufficient_balance。 */
    public String code() {
        return name().toLowerCase(Locale.ROOT);
    }

    /**
     * 没有专门错误码的异常（{@code ResponseStatusException}、Spring MVC 自己抛的）按状态码归类。
     * 不认识的 4xx 归 {@link #CLIENT_ERROR}，其余 5xx 归 {@link #INTERNAL}。
     */
    public static ApiError forStatus(HttpStatusCode status) {
        return switch (status.value()) {
            case 400 -> INVALID_ARGUMENT;
            case 401 -> UNAUTHENTICATED;
            case 403 -> FORBIDDEN;
            case 404 -> NOT_FOUND;
            case 405 -> METHOD_NOT_ALLOWED;
            case 406 -> NOT_ACCEPTABLE;
            case 409 -> CONFLICT;
            case 415 -> UNSUPPORTED_MEDIA_TYPE;
            case 422 -> UNPROCESSABLE;
            case 429 -> TOO_MANY_REQUESTS;
            case 503 -> SERVICE_UNAVAILABLE;
            default -> status.is4xxClientError() ? CLIENT_ERROR : INTERNAL;
        };
    }
}
