package com.xinwei.kurumistock;

import com.xinwei.kurumistock.config.OpenApiConfig;
import com.xinwei.kurumistock.support.IntegrationTest;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * docs/api/ 下的接口文档必须和代码一致。改了接口后运行
 * {@code OPENAPI_UPDATE=1 ./mvnw verify -Dit.test=OpenApiSpecIT} 重新生成，并把文件一起提交。
 */
class OpenApiSpecIT extends IntegrationTest {

    @Autowired WebApplicationContext context;

    @ParameterizedTest
    @CsvSource({
            OpenApiConfig.PUBLIC_GROUP + ", docs/api/openapi.yaml",
            OpenApiConfig.AGENT_INTERNAL_GROUP + ", docs/api/agent-internal-v1.yaml",
    })
    void committedSpecMatchesCode(String group, Path spec) throws Exception {
        MockMvc mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        String generated = mvc.perform(get("/v3/api-docs.yaml/" + group))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8);

        if (System.getenv("OPENAPI_UPDATE") != null) {
            Files.writeString(spec, generated);
        }
        assertThat(Files.exists(spec)).as("缺少 %s，用 OPENAPI_UPDATE=1 生成", spec).isTrue();
        assertThat(Files.readString(spec))
                .as("%s 已过期：改了接口后用 OPENAPI_UPDATE=1 ./mvnw verify -Dit.test=OpenApiSpecIT 重新生成", spec)
                .isEqualTo(generated);
    }
}
