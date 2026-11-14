package com.xinwei.kurumistock.web;

import org.springframework.web.server.ResponseStatusException;

/**
 * 带专门错误码的业务异常。继承 {@link ResponseStatusException}：捕获 {@code ResponseStatusException} 的老代码照常工作，
 * {@link ApiProblemHandler} 额外按 {@link #error()} 填 {@code code}。{@code reason} 会原样出现在响应的
 * {@code detail} 里，只能写固定的说明，不要拼进请求里的内容。
 */
public class ApiException extends ResponseStatusException {

    private final ApiError error;

    public ApiException(ApiError error, String reason) {
        super(error.status(), reason);
        this.error = error;
    }

    public ApiError error() {
        return error;
    }
}
