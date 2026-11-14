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
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

import java.time.Duration;
import java.time.Instant;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 任务级授权（ADR 0029 第 2 条、F1 验收条件）：换取幂等、续签不延长 not_after、撤销 5 秒内生效、令牌不落库。 */
class AgentTaskGrantIT extends IntegrationTest {
    static final String TASK = "a".repeat(32);

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokens;
    @Autowired JwtDecoder loginDecoder;
    @Autowired AgentDelegationService delegations;
    @Autowired AgentTaskGrantService grants;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Value("${app.agent.service-token}") String serviceToken;
    MockMvc mvc;
    JsonMapper json = JsonMapper.builder().build();
    int user;
    String login;

    @BeforeEach
    void setup() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        user = data.newUser().getUserId();
        data.asset(user, "1000.00");
        login = tokens.issue(user, "alice", false);
    }

    private String delegation(boolean mcp) throws Exception {
        String body = mvc.perform(post("/api/v1/agent/delegations" + (mcp ? "?purpose=mcp" : ""))
                        .header("Authorization", "Bearer " + login))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        return json.readTree(body).get("token").asString();
    }

    private MockHttpServletRequestBuilder service(MockHttpServletRequestBuilder request) {
        return request.header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken);
    }

    private JsonNode exchange(String bearer, String task, String scopes, int expected) throws Exception {
        MvcResult result = mvc.perform(service(post(AgentApi.TASK_GRANTS_PATH))
                        .header("Authorization", "Bearer " + bearer).contentType(MediaType.APPLICATION_JSON)
                        .content("{\"taskId\":\"" + task + "\",\"scopes\":" + scopes + "}"))
                .andExpect(status().is(expected)).andReturn();
        return json.readTree(result.getResponse().getContentAsString());
    }

    private int account(String taskToken) throws Exception {
        return mvc.perform(service(get(AgentApi.PREFIX + "/account")).header("Authorization", "Bearer " + taskToken))
                .andReturn().getResponse().getStatus();
    }

    @Test
    void delegationCarriesLoginExpiryAndJti() throws Exception {
        var jwt = delegations.decoder().decode(delegation(false));
        assertThat(jwt.getId()).isNotBlank();
        assertThat(((Number) jwt.getClaim("lexp")).longValue())
                .isEqualTo(loginDecoder.decode(login).getExpiresAt().getEpochSecond());
    }

    @Test
    void exchangeIsIdempotentPerDelegationAndTask() throws Exception {
        String delegation = delegation(false);
        JsonNode first = exchange(delegation, TASK, "[\"read\",\"memory\"]", 200);
        JsonNode again = exchange(delegation, TASK, "[\"memory\",\"read\"]", 200);
        assertThat(again.get("grantId").asString()).isEqualTo(first.get("grantId").asString());
        assertThat(jdbc.queryForObject("SELECT count(*) FROM agent_task_grant WHERE user_id = ?", Integer.class, user))
                .isEqualTo(1);
        // 同一个委托换给另一个任务、另一组 scope：409
        exchange(delegation, "b".repeat(32), "[\"read\",\"memory\"]", 409);
        exchange(delegation, TASK, "[\"read\"]", 409);
        // 另一个委托换同一个任务是另一条授权（任务创建回滚、撤销孤儿授权之后重试走的就是这条路）
        JsonNode other = exchange(delegation(false), TASK, "[\"read\",\"memory\"]", 200);
        assertThat(other.get("grantId").asString()).isNotEqualTo(first.get("grantId").asString());
    }

    @Test
    void taskTokenIsReadOnlyShortLivedAndNeverOutlivesLogin() throws Exception {
        JsonNode grant = exchange(delegation(false), TASK, "[\"read\",\"memory\"]", 200);
        var jwt = delegations.taskDecoder().decode(grant.get("token").asString());
        Instant loginExpiry = loginDecoder.decode(login).getExpiresAt();
        assertThat(jwt.getAudience()).containsExactly("agent-task");
        assertThat(jwt.getSubject()).isEqualTo(String.valueOf(user));
        assertThat(jwt.getClaimAsString("task_id")).isEqualTo(TASK);
        assertThat(jwt.getClaimAsString("grant_id")).isEqualTo(grant.get("grantId").asString());
        assertThat(jwt.getClaimAsString("scope")).isEqualTo("agent:memory agent:read");
        assertThat(Duration.between(jwt.getIssuedAt(), jwt.getExpiresAt())).isLessThanOrEqualTo(Duration.ofMinutes(30));
        assertThat(jwt.getExpiresAt()).isBeforeOrEqualTo(loginExpiry);
        assertThat(grant.get("notAfter").asLong()).isEqualTo(loginExpiry.getEpochSecond());
        // 令牌不是委托，也验不过委托的解码器
        org.junit.jupiter.api.Assertions.assertThrows(org.springframework.security.oauth2.jwt.JwtException.class,
                () -> delegations.decoder().decode(grant.get("token").asString()));
    }

    @Test
    void exchangeRequiresADelegationWithEnoughScope() throws Exception {
        // 登录 JWT、服务令牌当用户令牌都不行
        exchange(login, TASK, "[\"read\"]", 401);
        exchange(serviceToken, TASK, "[\"read\"]", 401);
        // 只读的 MCP 委托换不到 memory
        exchange(delegation(true), TASK, "[\"read\",\"memory\"]", 403);
        exchange(delegation(true), TASK, "[\"read\"]", 200);
        // 没有 read、propose、空列表都被拒绝（propose 连枚举值都不存在）
        exchange(delegation(false), TASK, "[\"memory\"]", 403);
        exchange(delegation(false), TASK, "[\"propose\"]", 400);
        exchange(delegation(false), TASK, "[]", 400);
        // 任务令牌不能换授权
        String taskToken = data.taskGrant(login, "c".repeat(32)).token();
        exchange(taskToken, TASK, "[\"read\"]", 403);
    }

    @Test
    void renewDoesNotExtendNotAfterAndFailsAfterRevoke() throws Exception {
        JsonNode grant = exchange(delegation(false), TASK, "[\"read\",\"memory\"]", 200);
        String id = grant.get("grantId").asString();
        MvcResult renewed = mvc.perform(service(post(AgentApi.TASK_GRANTS_PATH + "/" + id + "/renew")))
                .andExpect(status().isOk()).andExpect(jsonPath("$.grantId").value(id)).andReturn();
        JsonNode body = json.readTree(renewed.getResponse().getContentAsString());
        assertThat(body.get("notAfter").asLong()).isEqualTo(grant.get("notAfter").asLong());
        assertThat(body.get("expiresAt").asLong()).isLessThanOrEqualTo(body.get("notAfter").asLong());
        assertThat(account(body.get("token").asString())).isNotEqualTo(401);

        mvc.perform(service(delete(AgentApi.TASK_GRANTS_PATH + "/" + id)))
                .andExpect(status().isOk()).andExpect(jsonPath("$.revoked").value(true));
        mvc.perform(service(post(AgentApi.TASK_GRANTS_PATH + "/" + id + "/renew")))
                .andExpect(status().isUnauthorized()).andExpect(jsonPath("$.code").value("task_grant_inactive"));
        // 撤销幂等；不存在的授权同样成功，不让调用方借此探测
        mvc.perform(service(delete(AgentApi.TASK_GRANTS_PATH + "/" + id))).andExpect(status().isOk());
        mvc.perform(service(delete(AgentApi.TASK_GRANTS_PATH + "/" + UUID.randomUUID()))).andExpect(status().isOk());
        mvc.perform(service(post(AgentApi.TASK_GRANTS_PATH + "/" + UUID.randomUUID() + "/renew")))
                .andExpect(status().isUnauthorized()).andExpect(jsonPath("$.code").value("task_grant_inactive"));
    }

    @Test
    void renewAndRevokeNeedTheServiceToken() throws Exception {
        String id = exchange(delegation(false), TASK, "[\"read\"]", 200).get("grantId").asString();
        mvc.perform(post(AgentApi.TASK_GRANTS_PATH + "/" + id + "/renew")).andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("service_unauthorized"));
        mvc.perform(delete(AgentApi.TASK_GRANTS_PATH + "/" + id)).andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("service_unauthorized"));
        assertThat(jdbc.queryForObject("SELECT revoked_at IS NULL FROM agent_task_grant WHERE grant_id = ?::uuid",
                Boolean.class, id)).isTrue();
    }

    @Test
    void revokedOrExpiredGrantRejectsTheTokenAndNotAfterIsEnforced() throws Exception {
        JsonNode grant = exchange(delegation(false), TASK, "[\"read\",\"memory\"]", 200);
        String id = grant.get("grantId").asString();
        String token = grant.get("token").asString();
        assertThat(account(token)).isNotEqualTo(401);
        // 本实例撤销立即生效
        mvc.perform(service(delete(AgentApi.TASK_GRANTS_PATH + "/" + id))).andExpect(status().isOk());
        assertThat(account(token)).isEqualTo(401);

        // 授权过期：库里把 not_after 改到过去（另一个实例上发生的变化也走同样的库）
        JsonNode second = exchange(delegation(false), TASK, "[\"read\"]", 200);
        jdbc.update("UPDATE agent_task_grant SET not_after = now() - interval '1 second' WHERE grant_id = ?::uuid",
                second.get("grantId").asString());
        grants.purgeExpired();
        assertThat(account(second.get("token").asString())).isEqualTo(401);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM agent_task_grant WHERE grant_id = ?::uuid", Integer.class,
                second.get("grantId").asString())).isZero();
    }

    /** 撤销发生在别的实例（直接改库）时，本实例最迟 5 秒后生效：缓存上限就是 5 秒。 */
    @Test
    void revocationMadeElsewhereTakesEffectWithinFiveSeconds() throws Exception {
        JsonNode grant = exchange(delegation(false), TASK, "[\"read\"]", 200);
        String token = grant.get("token").asString();
        assertThat(account(token)).isNotEqualTo(401);
        jdbc.update("UPDATE agent_task_grant SET revoked_at = now() WHERE grant_id = ?::uuid", grant.get("grantId").asString());
        long deadline = System.nanoTime() + Duration.ofMillis(5_500).toNanos();
        int last = account(token);
        while (last != 401 && System.nanoTime() < deadline) {
            Thread.sleep(200);
            last = account(token);
        }
        assertThat(last).as("撤销后 5 秒内内部接口应开始返回 401").isEqualTo(401);
    }

    @Test
    void revokeAllForUserOnlyTouchesThatUser() throws Exception {
        int other = data.newUser().getUserId();
        String otherLogin = tokens.issue(other, "bob", false);
        var mine = data.taskGrant(login, "d".repeat(32));
        var mine2 = data.taskGrant(login, "e".repeat(32));
        var theirs = data.taskGrant(otherLogin, "f".repeat(32));
        assertThat(account(mine.token())).isNotEqualTo(401);
        assertThat(grants.revokeAllForUser(user)).isEqualTo(2);
        assertThat(account(mine.token())).isEqualTo(401);
        assertThat(account(mine2.token())).isEqualTo(401);
        assertThat(account(theirs.token())).isNotEqualTo(401);
    }

    @Test
    void databaseNeverHoldsTokens() throws Exception {
        JsonNode grant = exchange(delegation(false), TASK, "[\"read\",\"memory\"]", 200);
        String token = grant.get("token").asString();
        String row = jdbc.queryForObject("SELECT row_to_json(g)::text FROM agent_task_grant g WHERE grant_id = ?::uuid",
                String.class, grant.get("grantId").asString());
        assertThat(row).doesNotContain(token).doesNotContain("eyJ");
    }

    /**
     * 占位（ADR 0029 第 2 条）：登录目前是无状态 JWT，服务端没有登出、改密使旧 JWT 失效的机制，授权的上限
     * （lexp）因此和登录 JWT 本身的暴露窗口一致。以后登录增加服务端失效机制时，必须同步调用
     * {@link AgentTaskGrantService#revokeAllForUser(int)}，并在这里写真正的断言、去掉 @Disabled。
     */
    @org.junit.jupiter.api.Disabled("登录没有服务端失效机制；加入后须触发按用户撤销")
    @Test
    void loginInvalidationRevokesTheUsersGrants() {
    }
}
