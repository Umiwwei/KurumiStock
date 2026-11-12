package com.xinwei.kurumistock.security;

import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.security.oauth2.jwt.Jwt;
import java.time.Instant;
import static org.assertj.core.api.Assertions.assertThat;

class AgentDelegationServiceTest {
    @Test
    void customIssuerIsUsedForSigningAndVerification() throws Exception {
        var environment = new MockEnvironment();
        environment.setActiveProfiles("test");
        var service = new AgentDelegationService("", "", "custom-issuer", environment);
        var login = Jwt.withTokenValue("login").header("alg", "HS256").subject("123")
                .issuedAt(Instant.now()).expiresAt(Instant.now().plusSeconds(3600)).build();
        var delegated = service.decoder().decode(service.issue(login).token());
        assertThat(delegated.getClaimAsString("iss")).isEqualTo("custom-issuer");
    }
}
