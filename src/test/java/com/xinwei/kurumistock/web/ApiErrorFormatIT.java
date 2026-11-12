package com.xinwei.kurumistock.web;

import com.xinwei.kurumistock.agent.AgentApi;
import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Import;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.context.WebApplicationContext;
import org.springframework.web.server.ResponseStatusException;

import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.startsWith;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * /api/** 的错误响应格式：Problem Details + 稳定的 code。规则见 {@link ApiProblemHandler}。
 * 同时确认 /api/** 以外的路径、Agent 内部接口和待确认操作的格式没变。
 */
@TestPropertySource(properties = "app.trading.quote-max-age=30s")
@Import(ApiErrorFormatIT.FailingController.class)
class ApiErrorFormatIT extends IntegrationTest {

    private static final String SECRET = "secret-body-marker";

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;

    MockMvc mvc;
    int alice;
    int bob;
    String aliceToken;

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        alice = data.newUser().getUserId();
        bob = data.newUser().getUserId();
        aliceToken = tokenService.issue(alice, "alice", false);
    }

    /** 只在这个测试里注册的控制器：抛带 reason 的 ResponseStatusException。 */
    @RestController
    static class FailingController {
        @GetMapping("/api/test-failures/500")
        String internal() {
            throw new ResponseStatusException(HttpStatus.INTERNAL_SERVER_ERROR, "secret-internal-reason");
        }

        @GetMapping("/api/test-failures/503")
        String unavailable() {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "功能已关闭");
        }
    }

    private MockHttpServletRequestBuilder as(String token, MockHttpServletRequestBuilder request) {
        return request.header("Authorization", "Bearer " + token);
    }

    private MockHttpServletRequestBuilder json(MockHttpServletRequestBuilder request, String body) {
        return as(aliceToken, request).contentType(MediaType.APPLICATION_JSON).content(body);
    }

    private ResultActions problem(ResultActions result, int status, String code) throws Exception {
        return result.andExpect(status().is(status))
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.status").value(status))
                .andExpect(jsonPath("$.code").value(code))
                .andExpect(jsonPath("$.type").value("urn:kurumistock:api:" + code))
                .andExpect(jsonPath("$.title").isString())
                .andExpect(jsonPath("$.instance").value(startsWith("/api/")))
                // message 和 detail 相同：前端读 response.data.message
                .andExpect(jsonPath("$.detail").isString())
                .andExpect(result1 -> assertThat(com.jayway.jsonpath.JsonPath.<String>read(
                        result1.getResponse().getContentAsString(), "$.message"))
                        .isEqualTo(com.jayway.jsonpath.JsonPath.<String>read(
                                result1.getResponse().getContentAsString(), "$.detail")));
    }

    @Test
    void missingOrInvalidTokenIsProblemWithBearerChallenge() throws Exception {
        problem(mvc.perform(get("/api/feedback/user/" + alice)), 401, "unauthenticated")
                .andExpect(header().string("WWW-Authenticate", startsWith("Bearer")))
                .andExpect(jsonPath("$.instance").value("/api/feedback/user/" + alice));

        // 令牌解析失败的原因只在 WWW-Authenticate 头里（和原来一样），响应体里没有
        problem(mvc.perform(as("garbage", get("/api/feedback/user/" + alice))), 401, "unauthenticated")
                .andExpect(header().string("WWW-Authenticate", startsWith("Bearer error=\"invalid_token\"")))
                .andExpect(result -> assertThat(result.getResponse().getContentAsString(java.nio.charset.StandardCharsets.UTF_8))
                        .doesNotContain("Malformed").doesNotContain("decode"));

        // Agent 委托令牌不能调普通接口
        problem(mvc.perform(as(data.delegate(aliceToken), get("/api/feedback/user/" + alice))), 401, "unauthenticated");
    }

    @Test
    void forbiddenFromOwnershipRuleMethodRuleAndPathRule() throws Exception {
        // OwnershipInterceptor：路径里的 userId 不是本人
        problem(mvc.perform(as(aliceToken, get("/api/user_positions/user/" + bob))), 403, "forbidden")
                .andExpect(jsonPath("$.detail").value("不能操作其他用户的数据"));
        // 方法上的 @PreAuthorize
        problem(mvc.perform(as(aliceToken, post("/api/orders/execute/1"))), 403, "forbidden")
                .andExpect(header().string("WWW-Authenticate", startsWith("Bearer")));
        // SecurityConfig 的管理员路径规则
        problem(mvc.perform(as(aliceToken, get("/api/v1/user-management"))), 403, "forbidden");
    }

    @Test
    void notFoundDoesNotTellMissingFromNotYours() throws Exception {
        int theirs = jdbc.queryForObject("INSERT INTO trade_records (user_id, symbol, trade_type, quantity, price, status) "
                + "VALUES (?, '000001', 'buy', 100, 10, 'EXECUTED') RETURNING trade_id", Integer.class, bob);

        String notYours = problem(mvc.perform(as(aliceToken, get("/api/trade-records/" + theirs))), 404, "not_found")
                .andReturn().getResponse().getContentAsString();
        String missing = problem(mvc.perform(as(aliceToken, get("/api/trade-records/2000000000"))), 404, "not_found")
                .andReturn().getResponse().getContentAsString();
        assertThat(notYours.replace("/" + theirs, "")).isEqualTo(missing.replace("/2000000000", ""));

        // 不存在的 /api 路径
        problem(mvc.perform(as(aliceToken, get("/api/no-such-endpoint"))), 404, "not_found")
                .andExpect(jsonPath("$.detail").value("接口不存在"));
    }

    @Test
    void badRequestNamesTheFieldButNeverEchoesTheBody() throws Exception {
        problem(mvc.perform(json(post("/api/orders/market"),
                "{\"symbol\":\"000001\",\"quantity\":1,\"side\":\"" + SECRET + "\"}")), 400, "invalid_argument")
                .andExpect(jsonPath("$.detail").value("side 只能是 buy 或 sell"));

        // 不是合法 JSON：不带解析器的原始消息（里面有请求体片段）
        problem(mvc.perform(json(post("/api/orders/market"), "{\"symbol\":\"" + SECRET + "\",")), 400, "invalid_argument")
                .andExpect(result -> assertThat(result.getResponse().getContentAsString()).doesNotContain(SECRET));

        // 字段类型不对
        problem(mvc.perform(json(post("/api/orders/market"),
                "{\"symbol\":\"000001\",\"quantity\":\"" + SECRET + "\",\"side\":\"buy\"}")), 400, "invalid_argument")
                .andExpect(result -> assertThat(result.getResponse().getContentAsString()).doesNotContain(SECRET));

        // 路径参数类型不对：只报参数名
        problem(mvc.perform(as(aliceToken, get("/api/trade-records/" + SECRET))), 400, "invalid_argument")
                .andExpect(jsonPath("$.detail").value("tradeId: 格式不正确"));

        // @Valid 校验失败：字段名 + 规则
        problem(mvc.perform(json(put("/api/v1/memories/settings"), "{}")), 400, "invalid_argument")
                .andExpect(result -> assertThat(com.jayway.jsonpath.JsonPath.<String>read(
                        result.getResponse().getContentAsString(), "$.detail")).startsWith("enabled: "));
    }

    @Test
    void methodAndMediaTypeErrors() throws Exception {
        problem(mvc.perform(json(put("/api/orders/market"), "{}")), 405, "method_not_allowed")
                .andExpect(header().string("Allow", "POST"));
        problem(mvc.perform(as(aliceToken, post("/api/orders/market")).contentType(MediaType.TEXT_PLAIN).content(SECRET)),
                415, "unsupported_media_type")
                .andExpect(result -> assertThat(result.getResponse().getContentAsString()).doesNotContain(SECRET));
    }

    @Test
    void orderRejectionsHaveTheirOwnCodes() throws Exception {
        // 没有行情：409
        problem(mvc.perform(json(post("/api/orders/market"),
                "{\"symbol\":\"NOQUOTE\",\"quantity\":1,\"side\":\"buy\"}")), 409, "quote_unavailable")
                .andExpect(result -> assertThat(result.getResponse().getContentAsString()).doesNotContain("NOQUOTE"));

        // 行情已过期：409
        data.quote("ERRQ01", "10.00");
        jdbc.update("UPDATE latest_quote SET update_time = now() - interval '5 minutes' WHERE symbol = 'ERRQ01'");
        problem(mvc.perform(json(post("/api/orders/market"),
                "{\"symbol\":\"ERRQ01\",\"quantity\":1,\"side\":\"buy\"}")), 409, "quote_stale");

        // 没有资产账户：422（bob 没有账户；MyBatis 会话缓存了「没有账户」的查询，所以不和下面共用一个用户）
        data.quote("ERRQ02", "10.00");
        problem(mvc.perform(as(tokenService.issue(bob, "bob", false), post("/api/orders/market"))
                .contentType(MediaType.APPLICATION_JSON)
                .content("{\"symbol\":\"ERRQ02\",\"quantity\":1,\"side\":\"buy\"}")), 422, "no_account");

        // 资金不足、持仓不足：422
        data.asset(alice, "100.00");
        problem(mvc.perform(json(post("/api/orders/market"),
                "{\"symbol\":\"ERRQ02\",\"quantity\":100,\"side\":\"buy\"}")), 422, "insufficient_balance");
        problem(mvc.perform(json(post("/api/orders/market"),
                "{\"symbol\":\"ERRQ02\",\"quantity\":1,\"side\":\"sell\"}")), 422, "insufficient_position");
        problem(mvc.perform(json(post("/api/orders/limit"),
                "{\"symbol\":\"ERRQ02\",\"quantity\":100,\"side\":\"buy\",\"expectedPrice\":10}")), 422, "insufficient_balance");
    }

    @Test
    void tooManyRequestsKeepsRetryAfter() throws Exception {
        // AgentDelegationController 的限流：ResponseStatusException(429) 按状态码归类
        String token = tokenService.issue(alice, "alice", false);
        ResultActions last = null;
        for (int i = 0; i < 40; i++) {
            last = mvc.perform(as(token, post("/api/v1/agent/delegations")));
            if (last.andReturn().getResponse().getStatus() == 429) {
                break;
            }
        }
        problem(last, 429, "too_many_requests").andExpect(header().string("Retry-After", "60"));
    }

    @Test
    void reasonOfA500ResponseStatusExceptionIsNotExposed() throws Exception {
        problem(mvc.perform(as(aliceToken, get("/api/test-failures/500"))), 500, "internal")
                .andExpect(jsonPath("$.detail").value("服务内部错误"))
                .andExpect(result -> assertThat(result.getResponse().getContentAsString()).doesNotContain("secret-internal-reason"));
        // 503 的 reason 是写给客户端看的固定文本，保留
        problem(mvc.perform(as(aliceToken, get("/api/test-failures/503"))), 503, "service_unavailable")
                .andExpect(jsonPath("$.detail").value("功能已关闭"));
    }

    /** 放在最后：SQL 出错后测试事务已中止。 */
    @Test
    void unexpectedExceptionIsInternalWithoutDetails() throws Exception {
        problem(mvc.perform(json(post("/api/user_pick_stock"), "{\"userId\":" + alice + "}")), 500, "internal")
                .andExpect(jsonPath("$.detail").value("服务内部错误"))
                .andExpect(result -> assertThat(result.getResponse().getContentAsString())
                        .doesNotContain("stock_number").doesNotContain("PSQL").doesNotContain("constraint")
                        .doesNotContain("Exception").doesNotContain("at com."));
    }

    @Test
    void pathsOutsideApiKeepTheDefaultFormat() throws Exception {
        // 状态码不变，不是 problem+json（MockMvc 不走 /error 转发，所以没有 Boot 默认的 JSON 体）
        mvc.perform(get("/assets/" + bob).header("Authorization", "Bearer " + aliceToken))
                .andExpect(status().isForbidden())
                .andExpect(result -> assertThat(String.valueOf(result.getResponse().getContentType())).doesNotContain("problem"));
        mvc.perform(get("/assets/" + alice))
                .andExpect(status().isUnauthorized())
                .andExpect(header().string("WWW-Authenticate", startsWith("Bearer")))
                .andExpect(result -> assertThat(result.getResponse().getContentAsString()).isEmpty());
        mvc.perform(post("/login").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"email\":\"nobody@test.local\",\"password\":\"x\"}"))
                .andExpect(status().isUnauthorized())
                .andExpect(result -> assertThat(String.valueOf(result.getResponse().getContentType())).doesNotContain("problem"));
    }

    @Test
    void agentFormatsAreUnchanged() throws Exception {
        // 待确认操作在 agent 包里，错误码仍是 AgentError，type 是 urn:kurumistock:agent:*
        mvc.perform(as(aliceToken, get("/api/v1/pending-actions/" + UUID.randomUUID())))
                .andExpect(status().isNotFound())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.code").value("pending_action_not_found"))
                .andExpect(jsonPath("$.type").value("urn:kurumistock:agent:pending_action_not_found"))
                .andExpect(jsonPath("$.message").doesNotExist());
        mvc.perform(as(aliceToken, get("/api/v1/pending-actions/not-a-uuid")))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.type").value("urn:kurumistock:agent:invalid_argument"));

        // 内部接口：没有服务令牌
        mvc.perform(as(data.delegate(aliceToken), get(AgentApi.PREFIX + "/positions")))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("service_unauthorized"))
                .andExpect(jsonPath("$.type").value("urn:kurumistock:agent:service_unauthorized"))
                .andExpect(jsonPath("$.message").doesNotExist());
    }
}
