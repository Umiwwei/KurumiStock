package com.xinwei.kurumistock.agent;

import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 紧急停止（p4-write-plan D15）：关闭时创建接口一律 503，不留记录。固定配置，不受环境变量 AGENT_WRITES_ENABLED 影响。 */
@TestPropertySource(properties = "app.agent.writes.enabled=false")
class PendingActionDisabledIT extends IntegrationTest {

    @Autowired WebApplicationContext context;
    @Autowired TokenService tokenService;
    @Autowired TestData data;
    @Autowired JdbcTemplate jdbc;
    @Value("${app.agent.service-token}") String serviceToken;

    @Test
    void creationIsRefusedByDefault() throws Exception {
        int user = data.newUser().getUserId();
        var mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        mvc.perform(post(AgentApi.PREFIX + "/pending-actions/watchlist-additions")
                        .header(AgentApi.SERVICE_TOKEN_HEADER, serviceToken)
                        .header("Authorization", "Bearer " + data.delegate(tokenService.issue(user, "u", false)))
                        .header("Idempotency-Key", "k")
                        .contentType(MediaType.APPLICATION_JSON).content("{\"stockNumber\":\"000001\"}"))
                .andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.code").value("agent_writes_disabled"));
        assertThat(jdbc.queryForObject("SELECT count(*) FROM agent_pending_action WHERE user_id = ?", Integer.class, user)).isZero();
    }

    @Test
    void confirmIsRefusedButRejectStillWorks() throws Exception {
        int user = data.newUser().getUserId();
        String token = tokenService.issue(user, "u", false);
        java.util.UUID id = jdbc.queryForObject("INSERT INTO agent_pending_action (user_id, action_type, args, args_hash, "
                + "idempotency_key, expires_at) VALUES (?, 'add_to_watchlist', '{\"stockNumber\":\"000001\"}', ?, 'k', "
                + "clock_timestamp() + interval '1 minute') RETURNING id", java.util.UUID.class, user, "a".repeat(64));
        var mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();

        mvc.perform(post("/api/v1/pending-actions/" + id + "/confirm").header("Authorization", "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON).content("{\"argsHash\":\"" + "a".repeat(64) + "\"}"))
                .andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.code").value("agent_writes_disabled"));
        assertThat(jdbc.queryForObject("SELECT status FROM agent_pending_action WHERE id = ?", String.class, id)).isEqualTo("pending");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM user_pick_stock WHERE user_id = ?", Integer.class, user)).isZero();

        mvc.perform(post("/api/v1/pending-actions/" + id + "/reject").header("Authorization", "Bearer " + token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("rejected"));
    }
}
