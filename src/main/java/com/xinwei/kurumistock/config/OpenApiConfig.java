package com.xinwei.kurumistock.config;

import io.swagger.v3.oas.models.Components;
import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.security.SecurityRequirement;
import io.swagger.v3.oas.models.security.SecurityScheme;
import io.swagger.v3.oas.models.servers.Server;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.util.List;

/** OpenAPI 文档的元信息。生成的文档提交在 docs/api/openapi.yaml，由 OpenApiSpecIT 检查是否过期。 */
@Configuration
public class OpenApiConfig {

    private static final String BEARER = "bearerAuth";

    @Bean
    public OpenAPI kurumiOpenApi() {
        return new OpenAPI()
                .info(new Info()
                        .title("KurumiStock API")
                        .version("v1")
                        .description("除 /login、/register 外，所有接口都需要 Authorization: Bearer <JWT>。"
                                + "访问控制约定见 docs/security.md。"))
                // 固定 server，避免生成结果随请求地址变化
                .servers(List.of(new Server().url("/")))
                .components(new Components().addSecuritySchemes(BEARER, new SecurityScheme()
                        .type(SecurityScheme.Type.HTTP).scheme("bearer").bearerFormat("JWT")))
                .addSecurityItem(new SecurityRequirement().addList(BEARER));
    }
}
