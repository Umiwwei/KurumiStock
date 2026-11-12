package com.xinwei.kurumistock.security;

import com.xinwei.kurumistock.agent.AgentApi;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import java.time.Duration;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

class AgentDelegationIT extends IntegrationTest {
    @Autowired WebApplicationContext context;
    @Autowired TokenService tokens;
    @Autowired JwtDecoder loginDecoder;
    @Autowired AgentDelegationService delegations;
    @Autowired TestData data;
    @Value("${app.agent.service-token}") String serviceToken;
    MockMvc mvc;
    String login;

    @BeforeEach
    void setup() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        int user = data.newUser().getUserId();
        data.asset(user, "1000.00");
        login = tokens.issue(user, "alice", false);
    }

    @Test
    void publicKeysContainNoPrivateKey() throws Exception {
        mvc.perform(get("/.well-known/agent-jwks.json"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.keys[0].kty").value("RSA"))
                .andExpect(jsonPath("$.keys[0].d").doesNotExist());
        assertThat(delegations.publicKeys().toString()).doesNotContain("privateKey", "PRIVATE KEY");
    }

    @Test
    void excessiveIssuanceReturns429() throws Exception {
        for (int i = 0; i < 30; i++) {
            mvc.perform(post("/api/v1/agent/delegations").header("Authorization", "Bearer " + login))
                    .andExpect(status().isOk());
        }
        mvc.perform(post("/api/v1/agent/delegations").header("Authorization", "Bearer " + login))
                .andExpect(status().isTooManyRequests())
                .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.header()
                        .string("Retry-After", "60"));
    }

    @Test
    void delegationIsShortLivedAndIdentityComesOnlyFromLogin() throws Exception {
        String response = mvc.perform(post("/api/v1/agent/delegations")
                        .header("Authorization", "Bearer " + login))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        Map<?, ?> body = tools.jackson.databind.json.JsonMapper.builder().build().readValue(response, Map.class);
        var jwt = delegations.decoder().decode((String) body.get("token"));
        assertThat(jwt.getSubject()).isEqualTo(loginDecoder.decode(login).getSubject());
        assertThat(jwt.getAudience()).containsExactlyInAnyOrderElementsOf(AgentDelegationService.AUDIENCES);
        assertThat(Duration.between(jwt.getIssuedAt(), jwt.getExpiresAt()).toSeconds()).isLessThanOrEqualTo(600);
        assertThat(jwt.getExpiresAt()).isBeforeOrEqualTo(loginDecoder.decode(login).getExpiresAt());
    }

    @Test
    void loginJwtCannotBeUsedAsAnInternalDelegation() throws Exception {
        mvc.perform(get(AgentApi.PREFIX + "/account").header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                        .header("Authorization", "Bearer " + login))
                .andExpect(status().isUnauthorized());
    }

    @Test
    void mcpScopeCannotCreateMemoriesOrProposals() throws Exception {
        String delegated = delegations.issue(loginDecoder.decode(login), true).token();
        mvc.perform(get(AgentApi.PREFIX + "/account").header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                        .header("Authorization", "Bearer " + delegated)).andExpect(status().isOk());
        mvc.perform(get(AgentApi.PREFIX + "/memories").header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                        .header("Authorization", "Bearer " + delegated)).andExpect(status().isForbidden());
        for (String path : new String[]{"/memories", "/pending-actions/orders"}) {
            mvc.perform(post(AgentApi.PREFIX + path).header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                            .header("Authorization", "Bearer " + delegated))
                    .andExpect(status().isForbidden());
        }
    }
}
