package com.xinwei.kurumistock.security;

import com.xinwei.kurumistock.agent.AgentApi;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.oauth2.jose.jws.MacAlgorithm;
import org.springframework.security.oauth2.jwt.JwsHeader;
import org.springframework.security.oauth2.jwt.JwtClaimsSet;
import org.springframework.security.oauth2.jwt.JwtEncoder;
import org.springframework.security.oauth2.jwt.JwtEncoderParameters;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.context.WebApplicationContext;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;

import java.time.Instant;
import java.util.Set;
import java.util.TreeSet;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.contains;
import static org.hamcrest.Matchers.hasSize;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * Agent 内部接口的两层鉴权：服务令牌 + 用户 JWT。用户身份只来自 JWT，
 * 请求里塞 userId、或者用管理员令牌，都只能看到令牌本人的数据。
 */
class AgentApiSecurityIT extends IntegrationTest {

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired JwtEncoder jwtEncoder;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Autowired RequestMappingHandlerMapping handlerMapping;
    @Value("${app.agent.service-token}") String serviceToken;

    MockMvc mvc;
    int alice;
    int bob;
    String aliceToken;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        alice = data.newUser().getUserId();
        bob = data.newUser().getUserId();
        aliceToken = data.delegate(tokenService.issue(alice, "alice", false));
        jdbc.update("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, status) VALUES (?, '000001', 100, 10, 'open')", alice);
        jdbc.update("INSERT INTO user_positions (user_id, symbol, quantity, entry_price, status) VALUES (?, '600519', 10, 1600, 'open')", bob);
    }

    private MockHttpServletRequestBuilder positions(String query) {
        return get(AgentApi.PREFIX + "/positions" + query);
    }

    private MockHttpServletRequestBuilder withService(MockHttpServletRequestBuilder request) {
        return request.header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken);
    }

    private MockHttpServletRequestBuilder withUser(MockHttpServletRequestBuilder request, String token) {
        return request.header("Authorization", "Bearer " + token);
    }

    @Test
    void serviceTokenIsRequired() throws Exception {
        mvc.perform(withUser(positions(""), aliceToken))
                .andExpect(status().isUnauthorized())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.code").value("service_unauthorized"));
        mvc.perform(withUser(positions(""), aliceToken).header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken + "x"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("service_unauthorized"));
        // 未知的 /internal 路径同样先过服务令牌，不暴露路径是否存在
        mvc.perform(withUser(get("/internal/anything"), aliceToken))
                .andExpect(jsonPath("$.code").value("service_unauthorized"));
    }

    @Test
    void userJwtIsRequired() throws Exception {
        mvc.perform(withService(positions("")))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("unauthenticated"));
        mvc.perform(withUser(withService(positions("")), aliceToken + "x"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("unauthenticated"));
        mvc.perform(withUser(withService(positions("")), expiredToken(alice)))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("unauthenticated"));
    }

    @Test
    void serviceTokenAloneIsNotAUserIdentity() throws Exception {
        // 把服务令牌当成 Bearer 令牌也不行
        mvc.perform(withUser(withService(positions("")), serviceToken))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("unauthenticated"));
    }

    @Test
    void userIdInRequestCannotSelectAnotherUser() throws Exception {
        // OwnershipInterceptor 照常拦下与令牌不符的 userId；内部接口本身也不读这些参数
        mvc.perform(withUser(withService(positions("?userId=" + bob)), aliceToken))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.items").doesNotExist());
        mvc.perform(withUser(withService(positions("")), aliceToken).header("token", String.valueOf(bob)))
                .andExpect(status().isForbidden());
        mvc.perform(withUser(withService(positions("")), aliceToken))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items[*].stockNumber", contains("000001")));
    }

    @Test
    void adminTokenStillOnlySeesOwnData() throws Exception {
        String adminToken = data.delegate(tokenService.issue(data.newUser().getUserId(), "admin", true));
        mvc.perform(withUser(withService(positions("")), adminToken))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items", hasSize(0)));
    }

    @Test
    void readEndpointsRejectWrites() throws Exception {
        mvc.perform(withUser(withService(post(AgentApi.PREFIX + "/positions")), aliceToken))
                .andExpect(status().is4xxClientError());
    }

    /**
     * 内部写接口只有记忆写入（P3）、生成待确认记录（P4）和任务授权（ADR 0029）。新增写接口要先过 AGENTS.md 的人工确认，再改这里的清单。
     * 这里**不能出现确认接口**：确认只能由用户在前端发起，Agent 服务调不到（p4-write-plan D3）。
     */
    @Test
    void internalWriteEndpointsAreExactlyMemoryWritePendingActionCreationAndTaskGrants() {
        Set<String> writes = new TreeSet<>();
        handlerMapping.getHandlerMethods().forEach((info, method) -> info.getPathPatternsCondition().getPatternValues()
                .stream().filter(path -> path.startsWith("/internal/"))
                .forEach(path -> info.getMethodsCondition().getMethods().stream()
                        .filter(m -> m != RequestMethod.GET)
                        .forEach(m -> writes.add(m + " " + path))));
        assertThat(writes).containsExactlyInAnyOrder(
                "POST " + AgentApi.PREFIX + "/memories",
                "POST " + AgentApi.PREFIX + "/pending-actions/orders",
                "POST " + AgentApi.PREFIX + "/pending-actions/order-cancellations",
                "POST " + AgentApi.PREFIX + "/pending-actions/watchlist-additions",
                "POST " + AgentApi.PREFIX + "/pending-actions/watchlist-removals",
                // 任务级授权（ADR 0029）：换取、续签、撤销。它们只发令牌和管理授权，本身不读写业务数据
                "POST " + AgentApi.TASK_GRANTS_PATH,
                "POST " + AgentApi.TASK_GRANTS_PATH + "/{grantId}/renew",
                "DELETE " + AgentApi.TASK_GRANTS_PATH + "/{grantId}");
    }

    @Test
    void userFacingChainDoesNotServeInternalPaths() throws Exception {
        // 普通前端请求（只有 JWT、没有服务令牌）进不来
        mvc.perform(withUser(get(AgentApi.PREFIX + "/account"), aliceToken))
                .andExpect(status().isUnauthorized());
    }

    private String expiredToken(int userId) {
        Instant past = Instant.now().minusSeconds(3600);
        JwtClaimsSet claims = JwtClaimsSet.builder()
                .issuer("kurumistock").subject(String.valueOf(userId))
                .issuedAt(past.minusSeconds(60)).expiresAt(past)
                .claim("roles", java.util.List.of("USER"))
                .build();
        return jwtEncoder.encode(JwtEncoderParameters.from(JwsHeader.with(MacAlgorithm.HS256).build(), claims)).getTokenValue();
    }
}
