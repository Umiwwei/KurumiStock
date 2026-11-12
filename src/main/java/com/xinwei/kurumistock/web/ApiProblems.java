package com.xinwei.kurumistock.web;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.MediaType;
import org.springframework.http.ProblemDetail;

import java.io.IOException;
import java.net.URI;
import java.nio.charset.StandardCharsets;

/**
 * {@code /api/**} 的错误响应格式：{@link ApiProblemHandler}（控制器里抛出的异常）和安全链（401、403，没进控制器）共用。
 * <p>
 * 字段：{@code type}（{@code urn:kurumistock:api:<code>}）、{@code title}、{@code status}、{@code detail}、
 * {@code code}，外加 {@code instance}（请求路径）。另有 {@code message}，值和 {@code detail} 相同：
 * 前端读错误提示用的是 {@code response.data.message}，保留它前端就不用改。新代码读 {@code detail}。
 */
public final class ApiProblems {

    /** 套用这套错误格式的路径前缀。要扩大范围只改这里。{@code /internal/agent/**} 有自己的格式，不在其中。 */
    public static final String PATH_PREFIX = "/api/";

    private ApiProblems() {
    }

    public static boolean appliesTo(HttpServletRequest request) {
        return request.getRequestURI().startsWith(PATH_PREFIX);
    }

    /** {@code detail} 为空时用错误码的默认说明。 */
    public static ProblemDetail problem(ApiError error, int status, String detail) {
        String text = detail != null && !detail.isBlank() ? detail : error.title();
        ProblemDetail problem = ProblemDetail.forStatusAndDetail(HttpStatusCode.valueOf(status), text);
        problem.setType(URI.create("urn:kurumistock:api:" + error.code()));
        problem.setTitle(error.title());
        problem.setProperty("code", error.code());
        problem.setProperty("message", text);
        return problem;
    }

    /**
     * 安全过滤器里没有 MVC 的消息转换器，手写 JSON。{@code detail} 只传固定文本；
     * 请求路径做了转义，不会破坏 JSON 结构。
     */
    public static void write(HttpServletRequest request, HttpServletResponse response, ApiError error)
            throws IOException {
        response.setStatus(error.status().value());
        response.setContentType(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        String detail = escape(error.title());
        response.getWriter().write("{\"type\":\"urn:kurumistock:api:%s\",\"title\":\"%s\",\"status\":%d,\"detail\":\"%s\",\"instance\":\"%s\",\"code\":\"%s\",\"message\":\"%s\"}"
                .formatted(error.code(), detail, error.status().value(), detail, escape(request.getRequestURI()),
                        error.code(), detail));
    }

    private static String escape(String text) {
        StringBuilder out = new StringBuilder(text.length());
        for (char c : text.toCharArray()) {
            switch (c) {
                case '"' -> out.append("\\\"");
                case '\\' -> out.append("\\\\");
                default -> {
                    if (c < 0x20) {
                        out.append(String.format("\\u%04x", (int) c));
                    } else {
                        out.append(c);
                    }
                }
            }
        }
        return out.toString();
    }
}
