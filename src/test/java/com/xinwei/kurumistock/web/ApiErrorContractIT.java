package com.xinwei.kurumistock.web;

import com.jayway.jsonpath.JsonPath;
import com.xinwei.kurumistock.agent.AgentError;
import com.xinwei.kurumistock.support.IntegrationTest;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 契约里的错误响应：/api/** 的每个操作都声明 problem+json，code 取值和代码里的错误码一致。 */
class ApiErrorContractIT extends IntegrationTest {

    private static final String PROBLEM_JSON = "application/problem+json";

    @Autowired WebApplicationContext context;

    private String spec(String group) throws Exception {
        MockMvc mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        return mvc.perform(get("/v3/api-docs/" + group)).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8);
    }

    @Test
    void everyApiOperationDeclaresTheCommonErrors() throws Exception {
        String json = spec("public");
        Map<String, Map<String, Object>> paths = JsonPath.read(json, "$.paths");
        int checked = 0;
        for (var path : paths.entrySet()) {
            if (!path.getKey().startsWith("/api/")) {
                continue;
            }
            for (var operation : path.getValue().entrySet()) {
                @SuppressWarnings("unchecked")
                Map<String, Map<String, Object>> responses =
                        (Map<String, Map<String, Object>>) ((Map<String, Object>) operation.getValue()).get("responses");
                String where = operation.getKey() + " " + path.getKey();
                for (String status : List.of("401", "403", "500")) {
                    assertThat(responses).as(where).containsKey(status);
                }
                responses.forEach((status, response) -> {
                    if (status.startsWith("4") || status.startsWith("5")) {
                        assertThat(JsonPath.<String>read(response, "$.content['" + PROBLEM_JSON + "'].schema.$ref"))
                                .as(where + " " + status).isEqualTo("#/components/schemas/ProblemDetail");
                    }
                });
                checked++;
            }
        }
        assertThat(checked).isGreaterThan(50);
    }

    @Test
    void operationsOutsideApiAreNotTouched() throws Exception {
        String json = spec("public");
        Map<String, Object> responses = JsonPath.read(json, "$.paths['/assets/{userId}'].get.responses");
        assertThat(responses.keySet()).containsExactly("200");
    }

    @Test
    void specificErrorsAreDeclaredWhereTheyHappen() throws Exception {
        String json = spec("public");
        for (String order : List.of("market", "limit")) {
            Map<String, Object> responses = JsonPath.read(json, "$.paths['/api/orders/" + order + "'].post.responses");
            assertThat(responses.keySet()).contains("200", "400", "401", "403", "422", "500");
        }
        assertThat(JsonPath.<Map<String, Object>>read(json, "$.paths['/api/orders/market'].post.responses").keySet())
                .contains("409");
        assertThat(JsonPath.<String>read(json, "$.paths['/api/orders/market'].post.responses['200'].content['*/*'].schema.$ref"))
                .isEqualTo("#/components/schemas/OrderResponse");
        assertThat(JsonPath.<Map<String, Object>>read(json, "$.paths['/api/v1/agent/delegations'].post.responses").keySet())
                .contains("429");
        assertThat(JsonPath.<Map<String, Object>>read(json, "$.paths['/api/v1/pending-actions/{id}/confirm'].post.responses").keySet())
                .contains("404", "409", "503");
        // 已有的 @ApiResponse 保留说明，只补响应体
        assertThat(JsonPath.<String>read(json, "$.paths['/api/notifications/stream'].get.responses['503'].description"))
                .contains("app.notification.stream.enabled");
    }

    /** 控制器上写了 @ApiResponse 就不会再自动生成成功响应，所以这几个接口的 200 要显式声明（DeepSeek 审阅发现过丢失）。 */
    @Test
    void operationsWithDeclaredErrorsStillDescribeTheirSuccessResponse() throws Exception {
        String json = spec("public");
        assertThat(JsonPath.<String>read(json,
                "$.paths['/api/v1/agent/delegations'].post.responses['200'].content['*/*'].schema.$ref"))
                .isEqualTo("#/components/schemas/Delegation");
        for (String operation : List.of("get", "post")) {
            String path = operation.equals("get") ? "/api/v1/pending-actions/{id}" : "/api/v1/pending-actions/{id}/confirm";
            assertThat(JsonPath.<String>read(json, "$.paths['" + path + "']." + operation
                    + ".responses['200'].content['application/json'].schema.$ref")).isEqualTo("#/components/schemas/PendingActionView");
        }
        assertThat(JsonPath.<String>read(json,
                "$.paths['/api/v1/pending-actions/{id}/reject'].post.responses['200'].content['application/json'].schema.$ref"))
                .isEqualTo("#/components/schemas/PendingActionView");
    }

    @Test
    void codeEnumMatchesTheErrorCodesInCode() throws Exception {
        String json = spec("public");
        List<String> codes = JsonPath.read(json, "$.components.schemas.ProblemDetail.properties.code.enum");
        for (ApiError error : ApiError.values()) {
            assertThat(codes).contains(error.code());
        }
        assertThat(codes).contains(AgentError.PENDING_ACTION_NOT_FOUND.code(), AgentError.AGENT_WRITES_DISABLED.code());
        assertThat(codes).doesNotHaveDuplicates();
    }

    @Test
    void internalContractHasNoPublicProblemSchema() throws Exception {
        assertThat(JsonPath.<Map<String, Object>>read(spec("agent-internal"), "$.components.schemas"))
                .containsKey("Problem").doesNotContainKey("ProblemDetail");
    }
}
