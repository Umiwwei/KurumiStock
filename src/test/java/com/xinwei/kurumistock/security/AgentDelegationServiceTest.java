package com.xinwei.kurumistock.security;

import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtException;
import org.springframework.test.util.ReflectionTestUtils;
import java.security.interfaces.RSAPrivateKey;
import java.time.Instant;
import java.util.Date;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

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

    @Test
    void signedTokenWithoutAudienceFailsAsInvalidJwt() throws Exception {
        var environment = new MockEnvironment();
        environment.setActiveProfiles("test");
        var service = new AgentDelegationService("", "", "kurumistock", environment);
        var claims = new JWTClaimsSet.Builder().issuer("kurumistock").subject("123")
                .issueTime(new Date()).expirationTime(Date.from(Instant.now().plusSeconds(60)))
                .claim("scope", "agent:read").claim("token_use", "agent-delegation").build();
        var token = new SignedJWT(new JWSHeader(JWSAlgorithm.RS256), claims);
        token.sign(new RSASSASigner((RSAPrivateKey) ReflectionTestUtils.getField(service, "privateKey")));
        assertThatThrownBy(() -> service.decoder().decode(token.serialize())).isInstanceOf(JwtException.class);
    }
}
