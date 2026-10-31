package com.xinwei.kurumistock.security;

import com.xinwei.kurumistock.agent.AgentApi;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

import java.nio.charset.StandardCharsets;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/** 服务令牌的两个边界：没配置时一律拒绝（包括空令牌），配置了但太短时启动失败。集成测试里令牌总是配置好的，覆盖不到。 */
class AgentSecurityConfigTest {

    @Test
    void unconfiguredServiceTokenRejectsEveryRequest() throws Exception {
        var filter = new AgentSecurityConfig.ServiceTokenFilter(new byte[0]);
        for (String presented : new String[]{null, "", "anything-at-all-0123456789-0123456789"}) {
            var request = new MockHttpServletRequest("GET", AgentApi.PREFIX + "/account");
            if (presented != null) {
                request.addHeader(AgentApi.SERVICE_TOKEN_HEADER, presented);
            }
            var response = new MockHttpServletResponse();
            var chain = new MockFilterChain();

            filter.doFilter(request, response, chain);

            assertThat(chain.getRequest()).as("请求不应继续往下走").isNull();
            assertThat(response.getStatus()).isEqualTo(401);
            assertThat(response.getContentAsString(StandardCharsets.UTF_8)).contains("\"code\":\"service_unauthorized\"");
        }
    }

    @Test
    void serviceTokenShorterThan32BytesFailsAtStartup() {
        assertThatThrownBy(() -> new AgentSecurityConfig("too-short"))
                .isInstanceOf(IllegalStateException.class);
    }
}
