package com.xinwei.kurumistock;

import com.xinwei.kurumistock.support.IntegrationTest;
import org.junit.jupiter.api.Test;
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
 * docs/api/openapi.yaml 必须和代码一致。改了接口后运行
 * {@code OPENAPI_UPDATE=1 ./mvnw verify -Dit.test=OpenApiSpecIT} 重新生成，并把文件一起提交。
 */
class OpenApiSpecIT extends IntegrationTest {

    private static final Path SPEC = Path.of("docs/api/openapi.yaml");

    @Autowired WebApplicationContext context;

    @Test
    void committedSpecMatchesCode() throws Exception {
        MockMvc mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        String generated = mvc.perform(get("/v3/api-docs.yaml"))
                .andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString(StandardCharsets.UTF_8);

        if (System.getenv("OPENAPI_UPDATE") != null) {
            Files.writeString(SPEC, generated);
        }
        assertThat(Files.exists(SPEC)).as("缺少 %s，用 OPENAPI_UPDATE=1 生成", SPEC).isTrue();
        assertThat(Files.readString(SPEC))
                .as("%s 已过期：改了接口后用 OPENAPI_UPDATE=1 ./mvnw verify -Dit.test=OpenApiSpecIT 重新生成", SPEC)
                .isEqualTo(generated);
    }
}
