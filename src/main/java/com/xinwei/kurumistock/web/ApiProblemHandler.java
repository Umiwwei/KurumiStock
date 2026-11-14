package com.xinwei.kurumistock.web;

import com.xinwei.kurumistock.service.SettlementService;
import com.xinwei.kurumistock.service.TradeOrderService.OrderRejectedException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.TypeMismatchException;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ProblemDetail;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.core.AuthenticationException;
import org.springframework.validation.BindException;
import org.springframework.validation.BindingResult;
import org.springframework.web.ErrorResponse;
import org.springframework.web.HttpMediaTypeNotAcceptableException;
import org.springframework.web.HttpMediaTypeNotSupportedException;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingRequestHeaderException;
import org.springframework.web.bind.MissingServletRequestParameterException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.context.request.async.AsyncRequestNotUsableException;
import org.springframework.web.method.annotation.HandlerMethodValidationException;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.NoHandlerFoundException;
import org.springframework.web.servlet.resource.NoResourceFoundException;

import java.util.stream.Collectors;

/**
 * {@code /api/**} 的错误一律返回 Problem Details（{@code application/problem+json}），{@code code} 是稳定的错误码，
 * 见 {@link ApiError}；字段和约定见 {@link ApiProblems}。
 *
 * <h2>映射规则（按这个顺序匹配）</h2>
 * <ol>
 *     <li>{@link ApiException}：用它自带的错误码，{@code detail} 是它的 reason。</li>
 *     <li>{@link OrderRejectedException}（结算被拒）：422，{@code no_account} / {@code insufficient_balance} /
 *     {@code insufficient_position}。</li>
 *     <li>其他 {@link ResponseStatusException}（{@code CurrentUser.requireOwned} 的 404、归属校验的 403 等）：
 *     状态码不变，{@code code} 按状态码归类（{@link ApiError#forStatus}），{@code detail} 是 reason。
 *     这些 reason 都是代码里写死的固定文本。</li>
 *     <li>参数校验失败、类型不对、缺少必填参数、请求体不是合法 JSON：400 {@code invalid_argument}。
 *     {@code detail} 只写字段名和规则，<b>不回显</b>请求里的值，也不带解析器的原始消息（里面有请求体片段）。</li>
 *     <li>不支持的方法 405、请求体类型 415、响应类型 406、路径不存在 404：固定文本。</li>
 *     <li>Spring MVC 抛的其他带状态码的异常：状态码不变，{@code detail} 用默认说明。</li>
 *     <li>其余未预期的异常：500 {@code internal}，{@code detail} 固定为「服务内部错误」；
 *     异常和堆栈只写日志，响应里没有堆栈、SQL、类名。</li>
 * </ol>
 *
 * <h2>不处理的情况（交还给原来的流程）</h2>
 * <ul>
 *     <li>不在 {@code /api/} 下的路径：维持 Spring Boot 默认的错误响应。</li>
 *     <li>Spring Security 的 {@link AuthenticationException}、{@link AccessDeniedException}：交给安全链，
 *     401、403 由 {@code ApiProblemSecurityHandlers} 写成同样的格式。</li>
 *     <li>响应已经提交（SSE 长连接中途出错）、客户端已断开：不能再往流里写 JSON。</li>
 * </ul>
 * Agent 包里的控制器（待确认操作）有自己的 {@code AgentProblemHandler}，它的顺序更靠前，错误码仍是 {@code AgentError}。
 */
@RestControllerAdvice
@Order(Ordered.LOWEST_PRECEDENCE)
public class ApiProblemHandler {

    private static final Logger log = LoggerFactory.getLogger(ApiProblemHandler.class);

    @ExceptionHandler(Exception.class)
    public ResponseEntity<ProblemDetail> handle(Exception e, HttpServletRequest request, HttpServletResponse response)
            throws Exception {
        if (!ApiProblems.appliesTo(request) || response.isCommitted() || e instanceof AsyncRequestNotUsableException
                || isSecurityException(e)) {
            // 抛回去：Spring 继续用原来的处理器，行为和没有这个类时一样
            throw e;
        }
        if (e instanceof ApiException a) {
            return respond(a.error(), a.getStatusCode().value(), a.getReason(), a.getHeaders());
        }
        if (e instanceof OrderRejectedException r) {
            return respond(rejection(r.result()), r.getStatusCode().value(), r.getReason(), null);
        }
        if (e instanceof ResponseStatusException r) {
            ApiError error = ApiError.forStatus(r.getStatusCode());
            int status = r.getStatusCode().value();
            if (status >= 500) {
                log.warn("{} {} 返回 {}：{}", request.getMethod(), request.getRequestURI(), status, r.getReason());
            }
            // 500 的 reason 可能是内部说明，不外露；503 这类「暂不可用」的 reason 是写给客户端看的固定文本，保留
            return respond(error, status, error == ApiError.INTERNAL ? null : r.getReason(), r.getHeaders());
        }
        if (e instanceof MethodArgumentNotValidException m) {
            return invalid(fieldErrors(m.getBindingResult()));
        }
        if (e instanceof HandlerMethodValidationException h) {
            return invalid(h.getParameterValidationResults().stream()
                    .map(r -> r.getMethodParameter().getParameterName() + ": "
                            + r.getResolvableErrors().stream().map(err -> err.getDefaultMessage())
                            .collect(Collectors.joining("; ")))
                    .collect(Collectors.joining(", ")));
        }
        if (e instanceof BindException b) {
            return invalid(fieldErrors(b.getBindingResult()));
        }
        if (e instanceof TypeMismatchException t) {
            return invalid((t.getPropertyName() != null ? t.getPropertyName() : "参数") + ": 格式不正确");
        }
        if (e instanceof HttpMessageNotReadableException) {
            return invalid("请求体不是合法的 JSON，或字段类型不对");
        }
        if (e instanceof MissingServletRequestParameterException p) {
            return invalid(p.getParameterName() + ": 必填");
        }
        if (e instanceof MissingRequestHeaderException h) {
            return invalid(h.getHeaderName() + ": 必填");
        }
        if (e instanceof HttpMediaTypeNotSupportedException m) {
            return respond(ApiError.UNSUPPORTED_MEDIA_TYPE, 415, "请求体的 Content-Type 不支持，请用 application/json", m.getHeaders());
        }
        if (e instanceof HttpMediaTypeNotAcceptableException m) {
            return respond(ApiError.NOT_ACCEPTABLE, 406, "不支持请求的响应类型（Accept）", m.getHeaders());
        }
        if (e instanceof HttpRequestMethodNotSupportedException m) {
            return respond(ApiError.METHOD_NOT_ALLOWED, 405, "不支持这个请求方法", m.getHeaders());
        }
        if (e instanceof NoResourceFoundException || e instanceof NoHandlerFoundException) {
            return respond(ApiError.NOT_FOUND, 404, "接口不存在", null);
        }
        if (e instanceof ErrorResponse er) {
            // 响应里不用 Spring 自己写的 detail，里面可能带请求里的内容
            return respond(ApiError.forStatus(er.getStatusCode()), er.getStatusCode().value(), null, er.getHeaders());
        }
        log.error("{} 出错", request.getMethod() + " " + request.getRequestURI(), e);
        return respond(ApiError.INTERNAL, 500, null, null);
    }

    private static boolean isSecurityException(Throwable e) {
        for (Throwable t = e; t != null; t = t.getCause() == t ? null : t.getCause()) {
            if (t instanceof AuthenticationException || t instanceof AccessDeniedException) {
                return true;
            }
        }
        return false;
    }

    private static ApiError rejection(SettlementService.Result result) {
        return switch (result) {
            case NO_ACCOUNT -> ApiError.NO_ACCOUNT;
            case INSUFFICIENT_BALANCE -> ApiError.INSUFFICIENT_BALANCE;
            case INSUFFICIENT_POSITION -> ApiError.INSUFFICIENT_POSITION;
            case OK -> throw new IllegalStateException();
        };
    }

    /** 只写字段名和规则。绑定失败（类型转换）的默认消息里有请求里的值，所以不用。 */
    private static String fieldErrors(BindingResult result) {
        return result.getFieldErrors().stream()
                .map(err -> err.getField() + ": " + (err.isBindingFailure() ? "格式不正确" : err.getDefaultMessage()))
                .collect(Collectors.joining(", "));
    }

    private static ResponseEntity<ProblemDetail> invalid(String detail) {
        return respond(ApiError.INVALID_ARGUMENT, 400, detail, null);
    }

    private static ResponseEntity<ProblemDetail> respond(ApiError error, int status, String detail, HttpHeaders headers) {
        ResponseEntity.BodyBuilder builder = ResponseEntity.status(status);
        if (headers != null) {
            builder.headers(headers);
        }
        return builder.contentType(MediaType.APPLICATION_PROBLEM_JSON).body(ApiProblems.problem(error, status, detail));
    }
}
