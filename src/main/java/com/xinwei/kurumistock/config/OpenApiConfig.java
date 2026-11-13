package com.xinwei.kurumistock.config;

import com.xinwei.kurumistock.agent.AgentApi;
import com.xinwei.kurumistock.agent.AgentError;
import io.swagger.v3.oas.models.Components;
import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.media.Content;
import io.swagger.v3.oas.models.media.IntegerSchema;
import io.swagger.v3.oas.models.media.JsonSchema;
import io.swagger.v3.oas.models.media.MediaType;
import io.swagger.v3.oas.models.media.ObjectSchema;
import io.swagger.v3.oas.models.media.Schema;
import io.swagger.v3.oas.models.media.StringSchema;
import io.swagger.v3.oas.models.responses.ApiResponse;
import io.swagger.v3.oas.models.security.SecurityRequirement;
import io.swagger.v3.oas.models.security.SecurityScheme;
import io.swagger.v3.oas.models.servers.Server;
import org.springdoc.core.models.GroupedOpenApi;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * OpenAPI 文档分两组，生成的文件都由 OpenApiSpecIT 检查是否过期：
 * <ul>
 *     <li>public：给前端用的接口，docs/api/openapi.yaml</li>
 *     <li>agent-internal：只给 Agent 服务用的内部接口，docs/api/agent-internal-v1.yaml</li>
 * </ul>
 */
@Configuration
public class OpenApiConfig {

    public static final String PUBLIC_GROUP = "public";
    public static final String AGENT_INTERNAL_GROUP = "agent-internal";

    private static final String BEARER = "bearerAuth";
    private static final String SERVICE_TOKEN = "serviceToken";
    private static final String PROBLEM = "Problem";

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
                .components(new Components().addSecuritySchemes(BEARER, bearerScheme()))
                .addSecurityItem(new SecurityRequirement().addList(BEARER));
    }

    @Bean
    public GroupedOpenApi publicApi() {
        return GroupedOpenApi.builder()
                .group(PUBLIC_GROUP)
                .pathsToExclude("/internal/**")
                .build();
    }

    @Bean
    public GroupedOpenApi agentInternalApi() {
        return GroupedOpenApi.builder()
                .group(AGENT_INTERNAL_GROUP)
                .pathsToMatch(AgentApi.PREFIX + "/**", AgentApi.TASK_GRANTS_PATH, AgentApi.TASK_GRANTS_PATH + "/**")
                .addOperationCustomizer((operation, handler) -> {
                    var source = handler.getMethodAnnotation(com.xinwei.kurumistock.agent.AgentContentSource.class);
                    if (source == null) {
                        source = handler.getBeanType().getAnnotation(com.xinwei.kurumistock.agent.AgentContentSource.class);
                    }
                    if (source == null) {
                        throw new IllegalStateException("Agent 接口必须声明内容来源：" + handler.getMethod().getName());
                    }
                    operation.addExtension("x-agent-content-source", source.value());
                    return operation;
                })
                .addOpenApiCustomizer(openApi -> openApi
                        .info(new Info()
                                .title("KurumiStock Agent 内部接口")
                                .version("v1")
                                .description("只给 Python Agent 服务调用，不对外暴露。每个请求都要同时带服务令牌（"
                                        + AgentApi.SERVICE_TOKEN_HEADER + "）和受限 RSA 委托（或任务级授权换来的任务令牌）；"
                                        + "校验受众与 scope，用户只从 sub 取，接口没有 userId 参数。"
                                        + "任务授权接口（/internal/agent/task-grants）不在 v1 前缀下：换取带委托，续签和撤销只带服务令牌。"
                                        + "错误一律是 RFC 9457 Problem Details，code 字段是机器可读的错误码。"
                                        + "operationId 就是 Agent 的工具名。不兼容的变更只能走 v2。"))
                        .components(new Components()
                                .addSecuritySchemes(BEARER, bearerScheme())
                                .addSecuritySchemes(SERVICE_TOKEN, new SecurityScheme()
                                        .type(SecurityScheme.Type.APIKEY)
                                        .in(SecurityScheme.In.HEADER)
                                        .name(AgentApi.SERVICE_TOKEN_HEADER))
                                .schemas(openApi.getComponents().getSchemas()))
                        .security(List.of(new SecurityRequirement().addList(SERVICE_TOKEN).addList(BEARER))))
                .addOpenApiCustomizer(OpenApiConfig::nullableRefsAsOneOf)
                .addOpenApiCustomizer(OpenApiConfig::addProblemResponses)
                .build();
    }

    /**
     * swagger-core 在 OpenAPI 3.1 下把可空的对象字段（{@code @Schema(nullable = true)}）输出成 {@code $ref} 加
     * {@code type: "null"}，按 JSON Schema 2020-12 没有值能同时满足两者。改写成 {@code oneOf: [$ref, {type: "null"}]}。
     */
    @SuppressWarnings({"rawtypes", "unchecked"})
    private static void nullableRefsAsOneOf(OpenAPI openApi) {
        openApi.getComponents().getSchemas().values().forEach(schema -> {
            Map<String, Schema> properties = schema.getProperties();
            if (properties == null) {
                return;
            }
            properties.replaceAll((name, property) -> {
                Set<String> types = property.getTypes();
                if (property.get$ref() == null || types == null || !types.contains("null")) {
                    return property;
                }
                return new JsonSchema()
                        .description(property.getDescription())
                        .oneOf(List.of(new JsonSchema().$ref(property.get$ref()), new JsonSchema().types(Set.of("null"))));
            });
        });
    }

    /** 错误响应在 AgentProblemHandler 和安全链里统一处理，这里给每个接口补上对应的文档。 */
    private static void addProblemResponses(OpenAPI openApi) {
        Schema<Object> problem = new ObjectSchema()
                .description("RFC 9457 Problem Details")
                .addProperty("type", new StringSchema())
                .addProperty("title", new StringSchema())
                .addProperty("status", new IntegerSchema())
                .addProperty("detail", new StringSchema().description("错误详情，只用于日志和调试，不直接展示给用户"))
                .addProperty("instance", new StringSchema())
                .addProperty("code", new StringSchema()
                        .description("机器可读的错误码")
                        ._enum(Arrays.stream(AgentError.values()).map(AgentError::code).toList()));
        problem.setRequired(List.of("type", "title", "status", "code"));
        openApi.getComponents().addSchemas(PROBLEM, problem);

        Content content = new Content().addMediaType(org.springframework.http.MediaType.APPLICATION_PROBLEM_JSON_VALUE,
                new MediaType().schema(new Schema<>().$ref("#/components/schemas/" + PROBLEM)));
        Map<String, String> responses = Map.of(
                "400", "参数不合法（invalid_argument）",
                "401", "服务令牌或用户令牌缺失、无效（service_unauthorized、unauthenticated）",
                "404", "资源不存在（account_not_found、stock_not_found、quote_not_found）",
                "500", "服务内部错误（internal），读接口可以重试一次");
        openApi.getPaths().values().forEach(path -> path.readOperations().forEach(operation ->
                responses.forEach((status, description) -> operation.getResponses()
                        .addApiResponse(status, new ApiResponse().description(description).content(content)))));
        // 记忆写入另外可能返回 409：开关拒绝写入、幂等键配了不同请求体。按 operationId 挂，
        // 以后别的写接口（P4）有自己的拒绝原因，不能自动继承这两个错误码
        openApi.getPaths().values().forEach(path -> path.readOperations().stream()
                .filter(operation -> "write_memories".equals(operation.getOperationId()))
                .forEach(operation -> operation.getResponses().addApiResponse("409", new ApiResponse()
                        .description("写入被拒绝（memory_disabled、idempotency_key_reused），不要重试").content(content))));
        // 任务授权：换取可能 403（scope 超出委托）和 409（同一委托换给别的任务、授权已撤销）；
        // 续签的 401 是 task_grant_inactive，Agent 据此以 auth_expired 结束任务
        openApi.getPaths().values().forEach(path -> path.readOperations().forEach(operation -> {
            if ("create_task_grant".equals(operation.getOperationId())) {
                operation.getResponses().addApiResponse("403", new ApiResponse()
                        .description("请求的 scope 超出委托范围（forbidden）").content(content));
                operation.getResponses().addApiResponse("409", new ApiResponse()
                        .description("委托已换给另一个任务，或授权已被撤销（task_grant_conflict、task_grant_revoked），不要重试").content(content));
            }
            if ("renew_task_grant".equals(operation.getOperationId())) {
                operation.getResponses().addApiResponse("401", new ApiResponse()
                        .description("授权已撤销、已过期或不存在（task_grant_inactive），不重试，任务以 auth_expired 结束").content(content));
            }
        }));
    }

    private static SecurityScheme bearerScheme() {
        return new SecurityScheme().type(SecurityScheme.Type.HTTP).scheme("bearer").bearerFormat("JWT");
    }
}
