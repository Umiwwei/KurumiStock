package com.xinwei.kurumistock.security;

import com.xinwei.kurumistock.web.ApiError;
import com.xinwei.kurumistock.web.ApiProblems;
import org.springframework.security.oauth2.server.resource.web.BearerTokenAuthenticationEntryPoint;
import org.springframework.security.oauth2.server.resource.web.access.BearerTokenAccessDeniedHandler;
import org.springframework.security.web.AuthenticationEntryPoint;
import org.springframework.security.web.access.AccessDeniedHandler;

/**
 * 普通安全链的 401、403（还没进控制器，{@code ApiProblemHandler} 管不到）。
 * 先交给 Spring Security 自带的 Bearer 处理器：状态码和 {@code WWW-Authenticate} 头和原来一样；
 * {@code /api/**} 再补上 Problem Details 响应体。其他路径只有原来的状态码和头，没有响应体。
 * 响应体里的文字都是固定的，不带令牌解析失败的原因（那段原因只在 {@code WWW-Authenticate} 头里，和原来一样）。
 */
final class ApiProblemSecurityHandlers {

    private ApiProblemSecurityHandlers() {
    }

    static AuthenticationEntryPoint entryPoint() {
        BearerTokenAuthenticationEntryPoint bearer = new BearerTokenAuthenticationEntryPoint();
        return (request, response, exception) -> {
            bearer.commence(request, response, exception);
            if (ApiProblems.appliesTo(request)) {
                ApiProblems.write(request, response, ApiError.UNAUTHENTICATED);
            }
        };
    }

    static AccessDeniedHandler accessDeniedHandler() {
        BearerTokenAccessDeniedHandler bearer = new BearerTokenAccessDeniedHandler();
        return (request, response, exception) -> {
            bearer.handle(request, response, exception);
            if (ApiProblems.appliesTo(request)) {
                ApiProblems.write(request, response, ApiError.FORBIDDEN);
            }
        };
    }
}
