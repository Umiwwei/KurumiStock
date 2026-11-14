package com.xinwei.kurumistock.security;

import com.nimbusds.jose.JOSEObjectType;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jose.jwk.JWKSet;
import com.nimbusds.jose.jwk.RSAKey;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;
import org.springframework.security.oauth2.core.DelegatingOAuth2TokenValidator;
import org.springframework.security.oauth2.core.OAuth2Error;
import org.springframework.security.oauth2.core.OAuth2TokenValidator;
import org.springframework.security.oauth2.core.OAuth2TokenValidatorResult;
import org.springframework.security.oauth2.jose.jws.SignatureAlgorithm;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.JwtValidators;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;
import org.springframework.stereotype.Service;

import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyFactory;
import java.security.KeyPairGenerator;
import java.security.interfaces.RSAPrivateCrtKey;
import java.security.interfaces.RSAPublicKey;
import java.security.spec.PKCS8EncodedKeySpec;
import java.security.spec.RSAPublicKeySpec;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.Date;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

/** 登录凭据只到 Java；Python 仅收到限定受众、能力和寿命的委托，不持有任何签名私钥。 */
@Service
public class AgentDelegationService {
    public static final List<String> AUDIENCES = List.of("kurumistock-agent", "kurumistock-internal");
    public static final List<String> MCP_AUDIENCES = List.of("kurumistock-mcp", "kurumistock-internal");
    public static final String SCOPES = "agent:read agent:memory agent:propose";
    /** 任务令牌（ADR 0029）：专用受众，内部接口按 scope 接受，换取、签发委托、交易、确认、propose 一律拒绝。 */
    public static final List<String> TASK_AUDIENCES = List.of("agent-task");
    public static final String TASK_TOKEN_USE = "agent-task";
    public static final Set<String> TASK_SCOPES = Set.of("agent:read", "agent:memory");
    public static final Duration TASK_TOKEN_MAX_TTL = Duration.ofMinutes(30);
    private final RSAPrivateCrtKey privateKey;
    private final RSAPublicKey publicKey;
    private final String keyId;
    private final JwtDecoder decoder;
    private final JwtDecoder taskDecoder;
    private final String issuer;

    public AgentDelegationService(@Value("${app.agent.delegation.private-key-file:}") String keyFile,
                                  @Value("${app.agent.delegation.private-key-base64:}") String encodedKey,
                                  @Value("${app.jwt.issuer:kurumistock}") String issuer,
                                  Environment environment) throws Exception {
        this.issuer = issuer;
        if (!encodedKey.isBlank()) {
            if (!keyFile.isBlank()) throw new IllegalStateException("委托私钥只能选择文件或 Base64 一种配置");
            privateKey = (RSAPrivateCrtKey) KeyFactory.getInstance("RSA")
                    .generatePrivate(new PKCS8EncodedKeySpec(Base64.getDecoder().decode(encodedKey)));
        } else if (keyFile.isBlank()) {
            if (!environment.acceptsProfiles(Profiles.of("dev", "test", "eval"))) {
                throw new IllegalStateException("生产环境必须配置 Java 专用的委托 RSA 私钥（文件或 Base64）");
            }
            var generator = KeyPairGenerator.getInstance("RSA");
            generator.initialize(2048);
            privateKey = (RSAPrivateCrtKey) generator.generateKeyPair().getPrivate();
        } else {
            String pem = Files.readString(Path.of(keyFile)).replace("-----BEGIN PRIVATE KEY-----", "")
                    .replace("-----END PRIVATE KEY-----", "").replaceAll("\\s", "");
            privateKey = (RSAPrivateCrtKey) KeyFactory.getInstance("RSA")
                    .generatePrivate(new PKCS8EncodedKeySpec(Base64.getDecoder().decode(pem)));
        }
        if (privateKey.getModulus().bitLength() < 2048) {
            throw new IllegalStateException("Agent 委托 RSA 密钥至少需要 2048 位");
        }
        publicKey = (RSAPublicKey) KeyFactory.getInstance("RSA")
                .generatePublic(new RSAPublicKeySpec(privateKey.getModulus(), privateKey.getPublicExponent()));
        keyId = new RSAKey.Builder(publicKey).build().computeThumbprint().toString();
        NimbusJwtDecoder verifier = NimbusJwtDecoder.withPublicKey(publicKey)
                .signatureAlgorithm(SignatureAlgorithm.RS256).build();
        OAuth2TokenValidator<Jwt> boundary = jwt -> {
            String scope = jwt.getClaimAsString("scope");
            Set<String> scopes = scope == null ? Set.of() : Set.copyOf(List.of(scope.split("\\s+")));
            List<String> audiences = jwt.getAudience();
            Set<String> audienceSet = audiences == null ? Set.of() : Set.copyOf(audiences);
            boolean mcp = audienceSet.equals(Set.copyOf(MCP_AUDIENCES));
            boolean valid = audiences != null && audiences.size() == 2
                    && (audienceSet.equals(Set.copyOf(AUDIENCES)) || mcp)
                    && "agent-delegation".equals(jwt.getClaimAsString("token_use"))
                    && Set.of("agent:read", "agent:memory", "agent:propose").containsAll(scopes)
                    && scopes.contains("agent:read") && (!mcp || scopes.equals(Set.of("agent:read")))
                    && jwt.getExpiresAt() != null && jwt.getIssuedAt() != null
                    && !jwt.getIssuedAt().isAfter(Instant.now())
                    && jwt.getExpiresAt().isAfter(Instant.now())
                    && !jwt.getExpiresAt().isAfter(Instant.now().plusSeconds(600))
                    && !jwt.getExpiresAt().isAfter(jwt.getIssuedAt().plusSeconds(600));
            return valid ? OAuth2TokenValidatorResult.success()
                    : OAuth2TokenValidatorResult.failure(new OAuth2Error("invalid_token"));
        };
        verifier.setJwtValidator(new DelegatingOAuth2TokenValidator<>(
                JwtValidators.createDefaultWithIssuer(issuer), boundary));
        decoder = verifier;
        NimbusJwtDecoder taskVerifier = NimbusJwtDecoder.withPublicKey(publicKey)
                .signatureAlgorithm(SignatureAlgorithm.RS256).build();
        OAuth2TokenValidator<Jwt> taskBoundary = jwt -> {
            String scope = jwt.getClaimAsString("scope");
            Set<String> scopes = scope == null ? Set.of() : Set.copyOf(List.of(scope.split("\\s+")));
            Instant now = Instant.now();
            boolean valid = TASK_AUDIENCES.equals(jwt.getAudience())
                    && TASK_TOKEN_USE.equals(jwt.getClaimAsString("token_use"))
                    && TASK_SCOPES.containsAll(scopes) && scopes.contains("agent:read")
                    && notBlank(jwt.getClaimAsString("task_id")) && notBlank(jwt.getClaimAsString("grant_id"))
                    && notBlank(jwt.getSubject())
                    && jwt.getExpiresAt() != null && jwt.getIssuedAt() != null
                    && !jwt.getIssuedAt().isAfter(now) && jwt.getExpiresAt().isAfter(now)
                    && !jwt.getExpiresAt().isAfter(jwt.getIssuedAt().plus(TASK_TOKEN_MAX_TTL));
            return valid ? OAuth2TokenValidatorResult.success()
                    : OAuth2TokenValidatorResult.failure(new OAuth2Error("invalid_token"));
        };
        taskVerifier.setJwtValidator(new DelegatingOAuth2TokenValidator<>(
                JwtValidators.createDefaultWithIssuer(issuer), taskBoundary));
        taskDecoder = taskVerifier;
    }

    private static boolean notBlank(String value) {
        return value != null && !value.isBlank();
    }

    public record Delegation(String token, long expiresAt) { }

    public Delegation issue(Jwt login) {
        return issue(login, false);
    }

    public Delegation issue(Jwt login, boolean readOnlyMcp) {
        Instant now = Instant.now();
        Instant expiry = now.plusSeconds(600);
        if (login.getExpiresAt() == null || !login.getExpiresAt().isAfter(now)) {
            throw new IllegalArgumentException("登录凭据已过期");
        }
        if (login.getExpiresAt().isBefore(expiry)) expiry = login.getExpiresAt();
        try {
            var claims = new JWTClaimsSet.Builder().issuer(issuer).subject(login.getSubject())
                    .audience(readOnlyMcp ? MCP_AUDIENCES : AUDIENCES)
                    .issueTime(Date.from(now)).expirationTime(Date.from(expiry))
                    .jwtID(UUID.randomUUID().toString()).claim("token_use", "agent-delegation")
                    .claim("scope", readOnlyMcp ? "agent:read" : SCOPES)
                    .claim("username", login.getClaimAsString("username"))
                    .claim("roles", login.getClaimAsStringList("roles"))
                    // 签发时登录 JWT 的到期时间：任务级授权的 not_after 取它，所以任务令牌不会比登录活得更久
                    .claim("lexp", login.getExpiresAt().getEpochSecond()).build();
            var jwt = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.RS256)
                    .type(JOSEObjectType.JWT).keyID(keyId).build(), claims);
            jwt.sign(new RSASSASigner(privateKey));
            return new Delegation(jwt.serialize(), expiry.getEpochSecond());
        } catch (com.nimbusds.jose.JOSEException exception) {
            throw new IllegalStateException("无法签发 Agent 委托令牌");
        }
    }

    public record TaskToken(String token, Instant expiresAt) { }

    /** 签发任务令牌：exp = min(now + 30 分钟, notAfter)。调用方保证授权有效且 notAfter 在未来。 */
    public TaskToken issueTask(int userId, String taskId, UUID grantId, Set<String> scopes, Instant notAfter) {
        Instant now = Instant.now();
        Instant expiry = now.plus(TASK_TOKEN_MAX_TTL);
        if (notAfter.isBefore(expiry)) expiry = notAfter;
        if (!expiry.isAfter(now)) throw new IllegalArgumentException("授权已过期");
        try {
            var claims = new JWTClaimsSet.Builder().issuer(issuer).subject(String.valueOf(userId))
                    .audience(TASK_AUDIENCES).issueTime(Date.from(now)).expirationTime(Date.from(expiry))
                    .jwtID(UUID.randomUUID().toString()).claim("token_use", TASK_TOKEN_USE)
                    .claim("scope", String.join(" ", new java.util.TreeSet<>(scopes)))
                    .claim("task_id", taskId).claim("grant_id", grantId.toString()).build();
            var jwt = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.RS256)
                    .type(JOSEObjectType.JWT).keyID(keyId).build(), claims);
            jwt.sign(new RSASSASigner(privateKey));
            return new TaskToken(jwt.serialize(), expiry);
        } catch (com.nimbusds.jose.JOSEException exception) {
            throw new IllegalStateException("无法签发 Agent 任务令牌");
        }
    }

    public Map<String, Object> publicKeys() {
        return new JWKSet(new RSAKey.Builder(publicKey).keyID(keyId).algorithm(JWSAlgorithm.RS256).build()).toJSONObject();
    }

    /** 只验委托（换取任务授权时要求调用方持有的就是委托）。 */
    public JwtDecoder decoder() { return decoder; }

    /** 只验任务令牌的签名和边界；授权是否被撤销由 {@link AgentTaskGrantService} 查。 */
    public JwtDecoder taskDecoder() { return taskDecoder; }
}
