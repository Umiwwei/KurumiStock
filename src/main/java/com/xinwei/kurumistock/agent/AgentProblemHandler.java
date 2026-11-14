package com.xinwei.kurumistock.agent;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.MediaType;
import org.springframework.http.ProblemDetail;
import org.springframework.http.ResponseEntity;
import org.springframework.web.ErrorResponse;
import org.springframework.web.ErrorResponseException;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.HttpMediaTypeNotSupportedException;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingRequestHeaderException;
import org.springframework.web.bind.MissingServletRequestParameterException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.HandlerMethodValidationException;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;

import java.util.stream.Collectors;

/**
 * 只作用于 agent 包里的控制器（内部接口和待确认操作）：所有错误都返回 Problem Details（application/problem+json）。
 * 顺序最靠前，先于通用的 {@code web.ApiProblemHandler}（它管 /api/** 的其他控制器），错误码仍是 {@link AgentError}。
 */
@RestControllerAdvice(basePackageClasses = AgentProblemHandler.class)
@Order(Ordered.HIGHEST_PRECEDENCE)
public class AgentProblemHandler {

    private static final Logger log = LoggerFactory.getLogger(AgentProblemHandler.class);

    @ExceptionHandler(AgentApiException.class)
    public ResponseEntity<ProblemDetail> handle(AgentApiException e) {
        return respond(e.error(), e.getMessage());
    }

    @ExceptionHandler(HandlerMethodValidationException.class)
    public ResponseEntity<ProblemDetail> handle(HandlerMethodValidationException e) {
        String detail = e.getParameterValidationResults().stream()
                .map(r -> r.getMethodParameter().getParameterName() + ": "
                        + r.getResolvableErrors().stream()
                        .map(err -> err.getDefaultMessage())
                        .collect(Collectors.joining("; ")))
                .collect(Collectors.joining(", "));
        return respond(AgentError.INVALID_ARGUMENT, detail);
    }

    @ExceptionHandler(MethodArgumentTypeMismatchException.class)
    public ResponseEntity<ProblemDetail> handle(MethodArgumentTypeMismatchException e) {
        return respond(AgentError.INVALID_ARGUMENT, e.getName() + ": 格式不正确");
    }

    @ExceptionHandler(MissingServletRequestParameterException.class)
    public ResponseEntity<ProblemDetail> handle(MissingServletRequestParameterException e) {
        return respond(AgentError.INVALID_ARGUMENT, e.getParameterName() + ": 必填");
    }

    @ExceptionHandler(MissingRequestHeaderException.class)
    public ResponseEntity<ProblemDetail> handle(MissingRequestHeaderException e) {
        return respond(AgentError.INVALID_ARGUMENT, e.getHeaderName() + ": 必填");
    }

    /** 请求体字段校验失败（@Valid）。只报字段名和规则，不回显字段值（可能是用户说的话）。 */
    @ExceptionHandler(MethodArgumentNotValidException.class)
    public ResponseEntity<ProblemDetail> handle(MethodArgumentNotValidException e) {
        String detail = e.getBindingResult().getFieldErrors().stream()
                .map(err -> err.getField() + ": " + err.getDefaultMessage())
                .collect(Collectors.joining(", "));
        return respond(AgentError.INVALID_ARGUMENT, detail);
    }

    /** 请求体不是合法 JSON 或类型不对。不带解析器的原始消息：里面可能有请求体片段。 */
    @ExceptionHandler(HttpMessageNotReadableException.class)
    public ResponseEntity<ProblemDetail> handle(HttpMessageNotReadableException e) {
        return respond(AgentError.INVALID_ARGUMENT, "请求体不是合法的 JSON，或字段类型不对");
    }

    @ExceptionHandler(HttpMediaTypeNotSupportedException.class)
    public ResponseEntity<ProblemDetail> handle(HttpMediaTypeNotSupportedException e) {
        return respond(AgentError.INVALID_ARGUMENT, "请求体要用 application/json");
    }

    /** 带状态码的 Spring 异常，比如 OwnershipInterceptor 的 403、不支持的请求方法。 */
    @ExceptionHandler({ErrorResponseException.class, HttpRequestMethodNotSupportedException.class})
    public ResponseEntity<ProblemDetail> handleStatus(Exception exception) {
        ErrorResponse e = (ErrorResponse) exception;
        AgentError error = switch (e.getStatusCode().value()) {
            case 400 -> AgentError.INVALID_ARGUMENT;
            case 401 -> AgentError.UNAUTHENTICATED;
            case 403 -> AgentError.FORBIDDEN;
            case 404, 405 -> AgentError.NOT_FOUND;
            default -> AgentError.INTERNAL;
        };
        return respond(error, e.getBody().getDetail());
    }

    @ExceptionHandler(Exception.class)
    public ResponseEntity<ProblemDetail> handle(Exception e) {
        log.error("Agent 内部接口出错", e);
        return respond(AgentError.INTERNAL, null);
    }

    private static ResponseEntity<ProblemDetail> respond(AgentError error, String detail) {
        return ResponseEntity.status(error.status())
                .contentType(MediaType.APPLICATION_PROBLEM_JSON)
                .body(error.problem(detail));
    }
}
