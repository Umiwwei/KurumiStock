package com.xinwei.kurumistock.security;

import com.xinwei.kurumistock.agent.AgentApi;
import com.xinwei.kurumistock.agent.AgentError;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.http.MediaType;
import org.springframework.http.HttpMethod;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationConverter;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.oauth2.server.resource.web.authentication.BearerTokenAuthenticationFilter;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/**
 * /internal/** 的安全链，排在普通接口的链前面。两层鉴权（ADR 0003）：
 * <ol>
 *     <li>服务令牌：请求头 {@code X-Service-Token} 必须等于 {@code app.agent.service-token}（环境变量 AGENT_SERVICE_TOKEN），
 *     证明调用方是 Agent 服务。没配置时整组接口一律拒绝。</li>
 *     <li>用户身份：Agent 转发 Java 签发的短期 RSA 委托，受众、用途和 scope 都由 Java 验证，userId 只从 sub 取。</li>
 * </ol>
 * 所有拒绝都返回 Problem Details，和接口本身的错误格式一致。
 */
@Configuration
public class AgentSecurityConfig {

    private static final Logger log = LoggerFactory.getLogger(AgentSecurityConfig.class);
    private static final int MIN_TOKEN_BYTES = 32;

    private final byte[] serviceToken;

    public AgentSecurityConfig(@Value("${app.agent.service-token:}") String serviceToken) {
        byte[] bytes = serviceToken.getBytes(StandardCharsets.UTF_8);
        if (bytes.length == 0) {
            log.warn("app.agent.service-token（环境变量 AGENT_SERVICE_TOKEN）未配置，Agent 内部接口将拒绝所有请求");
        } else if (bytes.length < MIN_TOKEN_BYTES) {
            throw new IllegalStateException("app.agent.service-token（环境变量 AGENT_SERVICE_TOKEN）短于 32 字节");
        }
        this.serviceToken = bytes;
    }

    @Bean
    @Order(1)
    public SecurityFilterChain agentInternalSecurityFilterChain(HttpSecurity http,
                                                                AgentDelegationService delegations) throws Exception {
        http
                .securityMatcher("/internal/**")
                .csrf(csrf -> csrf.disable())
                .cors(cors -> cors.disable())
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .addFilterBefore(new ServiceTokenFilter(serviceToken), BearerTokenAuthenticationFilter.class)
                .authorizeHttpRequests(auth -> auth
                        .requestMatchers(HttpMethod.GET, AgentApi.PREFIX + "/memories").hasAuthority("SCOPE_agent:memory")
                        .requestMatchers(HttpMethod.GET, AgentApi.PREFIX + "/**").hasAuthority("SCOPE_agent:read")
                        .requestMatchers(HttpMethod.POST, AgentApi.PREFIX + "/memories").hasAuthority("SCOPE_agent:memory")
                        .requestMatchers(HttpMethod.POST, AgentApi.PREFIX + "/pending-actions/**")
                        .hasAuthority("SCOPE_agent:propose")
                        .anyRequest().denyAll())
                .oauth2ResourceServer(rs -> rs
                        .jwt(jwt -> jwt.decoder(delegations.decoder())
                                .jwtAuthenticationConverter(new JwtAuthenticationConverter()))
                        .authenticationEntryPoint((req, res, e) -> writeProblem(res, AgentError.UNAUTHENTICATED)))
                .exceptionHandling(e -> e
                        .authenticationEntryPoint((req, res, ex) -> writeProblem(res, AgentError.UNAUTHENTICATED))
                        .accessDeniedHandler((req, res, ex) -> writeProblem(res, AgentError.FORBIDDEN)));
        return http.build();
    }

    /** 不是 Spring Bean，免得被 Spring Boot 注册成全局的 Servlet 过滤器。 */
    static final class ServiceTokenFilter extends OncePerRequestFilter {

        private final byte[] expected;

        ServiceTokenFilter(byte[] expected) {
            this.expected = expected;
        }

        @Override
        protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
                throws ServletException, IOException {
            String presented = request.getHeader(AgentApi.SERVICE_TOKEN_HEADER);
            boolean ok = expected.length > 0 && presented != null
                    && MessageDigest.isEqual(expected, presented.getBytes(StandardCharsets.UTF_8));
            if (!ok) {
                writeProblem(response, AgentError.SERVICE_UNAUTHORIZED);
                return;
            }
            chain.doFilter(request, response);
        }
    }

    /** 过滤器里没有 MVC 的消息转换器，手写 JSON；字段都是常量，不含请求里的内容。 */
    static void writeProblem(HttpServletResponse response, AgentError error) throws IOException {
        response.setStatus(error.status().value());
        response.setContentType(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        var problem = error.problem(null);
        response.getWriter().write("{\"type\":\"%s\",\"title\":\"%s\",\"status\":%d,\"detail\":\"%s\",\"code\":\"%s\"}"
                .formatted(problem.getType(), problem.getTitle(), problem.getStatus(), problem.getDetail(), error.code()));
    }
}
