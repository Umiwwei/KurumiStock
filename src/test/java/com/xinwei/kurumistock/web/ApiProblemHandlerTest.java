package com.xinwei.kurumistock.web;

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ProblemDetail;
import org.springframework.http.ResponseEntity;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.web.server.ResponseStatusException;

import java.nio.charset.StandardCharsets;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/** 不起 Spring：处理器的映射规则和「交还给原流程」的几种情况。 */
class ApiProblemHandlerTest {

    private final ApiProblemHandler handler = new ApiProblemHandler();

    private static MockHttpServletRequest request(String path) {
        return new MockHttpServletRequest("GET", path);
    }

    @Test
    void reasonOfA500ResponseStatusExceptionIsNotExposed() throws Exception {
        ResponseEntity<ProblemDetail> response = handler.handle(
                new ResponseStatusException(HttpStatus.INTERNAL_SERVER_ERROR, "secret-internal-reason"),
                request("/api/x"), new MockHttpServletResponse());

        assertThat(response.getStatusCode().value()).isEqualTo(500);
        assertThat(response.getHeaders().getContentType()).isEqualTo(MediaType.APPLICATION_PROBLEM_JSON);
        ProblemDetail body = response.getBody();
        assertThat(body.getDetail()).isEqualTo("服务内部错误");
        assertThat(body.getProperties()).containsEntry("code", "internal").containsEntry("message", "服务内部错误");
        assertThat(body.toString()).doesNotContain("secret-internal-reason");
    }

    @Test
    void reasonOfA503IsKeptBecauseItIsWrittenForTheClient() throws Exception {
        ProblemDetail body = handler.handle(new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "功能已关闭"),
                request("/api/x"), new MockHttpServletResponse()).getBody();

        assertThat(body.getDetail()).isEqualTo("功能已关闭");
        assertThat(body.getProperties()).containsEntry("code", "service_unavailable");
    }

    @Test
    void apiExceptionCarriesItsOwnCode() throws Exception {
        ResponseEntity<ProblemDetail> response = handler.handle(new ApiException(ApiError.QUOTE_STALE, "行情已过期"),
                request("/api/x"), new MockHttpServletResponse());

        assertThat(response.getStatusCode().value()).isEqualTo(409);
        assertThat(response.getBody().getProperties()).containsEntry("code", "quote_stale");
    }

    @Test
    void errorsAreHandedBackWhenTheProblemFormatDoesNotApply() {
        RuntimeException failure = new IllegalStateException("boom");

        // 不在 /api/ 下：交还给 Spring 原来的处理
        assertThatThrownBy(() -> handler.handle(failure, request("/assets/1"), new MockHttpServletResponse()))
                .isSameAs(failure);
        assertThatThrownBy(() -> handler.handle(failure, request("/internal/agent/v1/x"), new MockHttpServletResponse()))
                .isSameAs(failure);
        // 响应已提交（SSE 流已经开始）：不能再往流里写 JSON
        MockHttpServletResponse committed = new MockHttpServletResponse();
        committed.setCommitted(true);
        assertThatThrownBy(() -> handler.handle(failure, request("/api/x"), committed)).isSameAs(failure);
        // Spring Security 的异常交给安全链，由它写 401、403
        AccessDeniedException denied = new AccessDeniedException("no");
        assertThatThrownBy(() -> handler.handle(denied, request("/api/x"), new MockHttpServletResponse()))
                .isSameAs(denied);
    }

    @Test
    void securityResponseBodyEscapesThePath() throws Exception {
        MockHttpServletResponse response = new MockHttpServletResponse();
        ApiProblems.write(request("/api/a\"b\\c"), response, ApiError.UNAUTHENTICATED);

        assertThat(response.getStatus()).isEqualTo(401);
        assertThat(response.getContentType()).startsWith("application/problem+json");
        assertThat(response.getContentAsString(StandardCharsets.UTF_8))
                .contains("\"instance\":\"/api/a\\\"b\\\\c\"").contains("\"code\":\"unauthenticated\"")
                .contains("\"type\":\"urn:kurumistock:api:unauthenticated\"");
    }
}
