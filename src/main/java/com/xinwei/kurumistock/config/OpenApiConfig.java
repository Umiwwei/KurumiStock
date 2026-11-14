package com.xinwei.kurumistock.config;

import com.xinwei.kurumistock.agent.AgentApi;
import com.xinwei.kurumistock.agent.AgentError;
import com.xinwei.kurumistock.web.ApiError;
import com.xinwei.kurumistock.web.ApiProblems;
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
import io.swagger.v3.oas.models.Operation;
import io.swagger.v3.oas.models.parameters.Parameter;
import io.swagger.v3.oas.models.responses.ApiResponse;
import io.swagger.v3.oas.models.security.SecurityRequirement;
import io.swagger.v3.oas.models.security.SecurityScheme;
import io.swagger.v3.oas.models.servers.Server;
import org.springdoc.core.models.GroupedOpenApi;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.util.ArrayList;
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
    private static final String API_PROBLEM = "ProblemDetail";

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
                .addOpenApiCustomizer(OpenApiConfig::addApiProblemResponses)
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

    /**
     * 待确认操作（agent 包里的控制器，路径在 /api/v1 下）的错误码由 AgentProblemHandler 产生，不在 ApiError 里，
     * 但响应格式是同一个 Problem Details，所以这几个码也列进公共 schema 的 code 取值。
     */
    private static final List<AgentError> PENDING_ACTION_ERRORS = List.of(AgentError.PENDING_ACTION_NOT_FOUND,
            AgentError.PENDING_ACTION_NOT_PENDING, AgentError.PENDING_ACTION_EXPIRED, AgentError.ARGS_HASH_MISMATCH,
            AgentError.AGENT_WRITES_DISABLED);

    /**
     * /api/** 的错误响应在 ApiProblemHandler 和安全链里统一处理（见 docs/security.md「错误响应」）。这里按规则批量补文档，
     * 不用每个接口手写：
     * <ul>
     *     <li>401、403、500：每个操作都有；</li>
     *     <li>400：有参数或请求体的操作；</li>
     *     <li>404：有资源 ID 路径参数的操作（只有 userId 的不算，那类请求不匹配时是 403）；</li>
     *     <li>409、422、429、503 等有专门错误码的，由控制器方法上的 @ApiResponse 声明（写 {@code content = @Content}，
     *     这里再补上 problem+json 的响应体）。</li>
     * </ul>
     * 控制器上已经写了的响应只补响应体，不改说明。
     */
    private static void addApiProblemResponses(OpenAPI openApi) {
        List<String> codes = new ArrayList<>(Arrays.stream(ApiError.values()).map(ApiError::code).toList());
        PENDING_ACTION_ERRORS.forEach(error -> codes.add(error.code()));
        StringBuilder table = new StringBuilder("RFC 9457 Problem Details，Content-Type 是 application/problem+json。"
                + "客户端按 code 分支，detail 只给人看；message 和 detail 相同，只是为了兼容老的前端读法，新代码读 detail。"
                + "不会回显请求体，也没有堆栈、SQL。\n\n| code | HTTP | 含义 |\n|---|---|---|\n");
        Arrays.stream(ApiError.values()).forEach(error -> table.append("| %s | %d | %s |\n"
                .formatted(error.code(), error.status().value(), error.title())));
        PENDING_ACTION_ERRORS.forEach(error -> table.append("| %s | %d | %s |\n"
                .formatted(error.code(), error.status().value(), error.problem(null).getTitle())));

        Schema<Object> problem = new ObjectSchema()
                .description(table.toString().stripTrailing())
                .addProperty("type", new StringSchema().description("urn:kurumistock:api:<code>；"
                        + "待确认操作（/api/v1/pending-actions）的错误是 urn:kurumistock:agent:<code>"))
                .addProperty("title", new StringSchema().description("这类错误的简短说明"))
                .addProperty("status", new IntegerSchema().description("HTTP 状态码"))
                .addProperty("detail", new StringSchema().description("这一次错误的说明，给人看，不要拿来做判断"))
                .addProperty("instance", new StringSchema().description("请求路径"))
                .addProperty("code", new StringSchema().description("机器可读的错误码")._enum(codes))
                .addProperty("message", new StringSchema().description("和 detail 相同，兼容老的前端读法").deprecated(true));
        problem.setRequired(List.of("type", "title", "status", "detail", "code"));
        openApi.getComponents().addSchemas(API_PROBLEM, problem);

        Content content = new Content().addMediaType(org.springframework.http.MediaType.APPLICATION_PROBLEM_JSON_VALUE,
                new MediaType().schema(new Schema<>().$ref("#/components/schemas/" + API_PROBLEM)));
        openApi.getPaths().forEach((path, item) -> {
            if (!path.startsWith(ApiProblems.PATH_PREFIX)) {
                return;
            }
            item.readOperations().forEach(operation -> {
                declare(operation, "401", "没有有效的 JWT（unauthenticated）", content);
                declare(operation, "403", "不能访问别人的数据，或需要管理员（forbidden）", content);
                if (hasInput(operation)) {
                    declare(operation, "400", "参数不合法（invalid_argument）", content);
                }
                if (hasResourceId(operation)) {
                    declare(operation, "404", "资源不存在，或不是当前用户的（not_found）", content);
                }
                declare(operation, "500", "服务内部错误（internal）", content);
                // 控制器上用 @ApiResponse 声明的 4xx、5xx（写了说明、没写响应体）也补上 problem+json
                operation.getResponses().forEach((status, response) -> {
                    if ((status.startsWith("4") || status.startsWith("5"))
                            && (response.getContent() == null || response.getContent().isEmpty())) {
                        response.setContent(content);
                    }
                });
            });
        });
    }

    private static void declare(Operation operation, String status, String description, Content content) {
        ApiResponse existing = operation.getResponses().get(status);
        if (existing == null) {
            operation.getResponses().addApiResponse(status, new ApiResponse().description(description).content(content));
        } else if (existing.getContent() == null || existing.getContent().isEmpty()) {
            existing.setContent(content);
        }
    }

    private static boolean hasInput(Operation operation) {
        return operation.getRequestBody() != null
                || (operation.getParameters() != null && !operation.getParameters().isEmpty());
    }

    private static boolean hasResourceId(Operation operation) {
        List<Parameter> parameters = operation.getParameters();
        return parameters != null && parameters.stream()
                .anyMatch(p -> "path".equals(p.getIn()) && !"userId".equals(p.getName()));
    }

    private static SecurityScheme bearerScheme() {
        return new SecurityScheme().type(SecurityScheme.Type.HTTP).scheme("bearer").bearerFormat("JWT");
    }
}
