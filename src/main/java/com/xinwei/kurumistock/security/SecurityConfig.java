package com.xinwei.kurumistock.security;

import com.nimbusds.jose.jwk.source.ImmutableSecret;
import com.xinwei.kurumistock.config.TraceContextFilter;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.annotation.method.configuration.EnableMethodSecurity;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.security.oauth2.jose.jws.MacAlgorithm;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.JwtEncoder;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;
import org.springframework.security.oauth2.jwt.NimbusJwtEncoder;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationConverter;
import org.springframework.security.oauth2.server.resource.authentication.JwtGrantedAuthoritiesConverter;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.web.cors.CorsConfiguration;
import org.springframework.web.cors.CorsConfigurationSource;
import org.springframework.web.cors.UrlBasedCorsConfigurationSource;

import javax.crypto.SecretKey;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.util.List;

/**
 * 无状态 JWT 认证：登录接口签发 HS256 令牌，其余接口都要求携带 {@code Authorization: Bearer <token>}。
 * 令牌里的 sub 是 userId，roles 是角色（USER / ADMIN）。
 * <p>
 * 管理员接口以处理方法上的 {@code @PreAuthorize("hasRole('ADMIN')")} 为准，不受请求方法和路径写法影响；
 * 这里的路径规则只是第二道防线，所以不按 HTTP 方法区分。
 */
@Configuration
@EnableMethodSecurity
public class SecurityConfig {

    /**
     * 只给管理员的路径。这是第二道防线：这些路径下的处理方法本身也都要标 {@code @PreAuthorize}，
     * {@code AccessControlIT.handlersBehindAdminPathRulesAreAnnotated} 按这个列表扫描检查。
     */
    static final String[] ADMIN_PATHS = {
            "/api/v1/user-management/**", "/api/v1/user-role/**", "/users", "/users/", "/users/query"};

    private final SecretKey jwtKey;
    private final List<String> allowedOrigins;

    public SecurityConfig(@Value("${app.jwt.secret:}") String secret,
                          @Value("${app.cors.allowed-origins:http://localhost:5173}") List<String> allowedOrigins) {
        if (secret.getBytes(StandardCharsets.UTF_8).length < 32) {
            throw new IllegalStateException("app.jwt.secret（环境变量 JWT_SECRET）未配置或短于 32 字节");
        }
        this.jwtKey = new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256");
        this.allowedOrigins = allowedOrigins;
    }

    @Bean
    public SecurityFilterChain securityFilterChain(HttpSecurity http) throws Exception {
        http
                .csrf(csrf -> csrf.disable())
                .cors(cors -> cors.configurationSource(corsConfigurationSource()))
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(auth -> auth
                        .requestMatchers(HttpMethod.OPTIONS, "/**").permitAll()
                        .requestMatchers(HttpMethod.POST, "/login", "/register", "/wx/users/login", "/wx/users/register").permitAll()
                        .requestMatchers("/error").permitAll()
                        .requestMatchers(HttpMethod.GET, "/.well-known/agent-jwks.json").permitAll()
                        // 只在 dev / test 打开（springdoc.api-docs.enabled），其他环境这个路径不存在
                        .requestMatchers("/v3/api-docs", "/v3/api-docs/**", "/v3/api-docs.yaml", "/v3/api-docs.yaml/**").permitAll()
                        .requestMatchers(ADMIN_PATHS).hasRole("ADMIN")
                        .anyRequest().authenticated())
                // 401、403 在这里（没进控制器）：/api/** 返回 Problem Details，其他路径保持原样
                .oauth2ResourceServer(rs -> rs
                        .jwt(jwt -> jwt.decoder(jwtDecoder()).jwtAuthenticationConverter(jwtAuthenticationConverter()))
                        .authenticationEntryPoint(ApiProblemSecurityHandlers.entryPoint())
                        .accessDeniedHandler(ApiProblemSecurityHandlers.accessDeniedHandler()));
        return http.build();
    }

    @Bean
    public JwtEncoder jwtEncoder() {
        return new NimbusJwtEncoder(new ImmutableSecret<>(jwtKey));
    }

    @Bean
    public JwtDecoder jwtDecoder() {
        return NimbusJwtDecoder.withSecretKey(jwtKey).macAlgorithm(MacAlgorithm.HS256).build();
    }

    @Bean
    public PasswordEncoder passwordEncoder() {
        return new BCryptPasswordEncoder();
    }

    /** 令牌里的 roles 声明映射成 ROLE_USER / ROLE_ADMIN。Agent 内部接口的安全链也用它。 */
    static JwtAuthenticationConverter jwtAuthenticationConverter() {
        JwtGrantedAuthoritiesConverter authorities = new JwtGrantedAuthoritiesConverter();
        authorities.setAuthoritiesClaimName("roles");
        authorities.setAuthorityPrefix("ROLE_");
        JwtAuthenticationConverter converter = new JwtAuthenticationConverter();
        converter.setJwtGrantedAuthoritiesConverter(authorities);
        return converter;
    }

    private CorsConfigurationSource corsConfigurationSource() {
        CorsConfiguration config = new CorsConfiguration();
        config.setAllowedOrigins(allowedOrigins);
        config.setAllowedMethods(List.of("GET", "POST", "PUT", "DELETE", "OPTIONS"));
        config.setAllowedHeaders(List.of("*"));
        config.setExposedHeaders(List.of(TraceContextFilter.TRACE_ID_HEADER));
        UrlBasedCorsConfigurationSource source = new UrlBasedCorsConfigurationSource();
        source.registerCorsConfiguration("/**", config);
        return source;
    }
}
