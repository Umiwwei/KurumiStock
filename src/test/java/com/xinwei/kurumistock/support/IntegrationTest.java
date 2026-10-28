package com.xinwei.kurumistock.support;

import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.transaction.annotation.Transactional;
import org.testcontainers.postgresql.PostgreSQLContainer;

/**
 * 集成测试基类：真实 PostgreSQL + Flyway 迁移，每个测试方法在事务里执行并回滚。
 * <p>
 * 默认用 Testcontainers 启动 PostgreSQL（需要 Docker）。没有 Docker 的环境可以设置
 * TEST_DB_URL / TEST_DB_USERNAME / TEST_DB_PASSWORD 指向一个空库，例如
 * {@code TEST_DB_URL=jdbc:postgresql://localhost:5432/kurumi_test}。
 */
@SpringBootTest
@ActiveProfiles("test")
@Transactional
public abstract class IntegrationTest {

    private static final String CONNECTION_OPTIONS = "currentSchema=biz&stringtype=unspecified";
    private static PostgreSQLContainer postgres;

    @DynamicPropertySource
    static void database(DynamicPropertyRegistry registry) {
        String externalUrl = System.getenv("TEST_DB_URL");
        if (externalUrl != null && !externalUrl.isBlank()) {
            registry.add("spring.datasource.url", () -> withOptions(externalUrl));
            registry.add("spring.datasource.username", () -> System.getenv().getOrDefault("TEST_DB_USERNAME", "kurumi"));
            registry.add("spring.datasource.password", () -> System.getenv().getOrDefault("TEST_DB_PASSWORD", "kurumi"));
            return;
        }
        if (postgres == null) {
            postgres = new PostgreSQLContainer("postgres:16-alpine");
            postgres.start();
        }
        registry.add("spring.datasource.url", () -> withOptions(postgres.getJdbcUrl()));
        registry.add("spring.datasource.username", postgres::getUsername);
        registry.add("spring.datasource.password", postgres::getPassword);
    }

    private static String withOptions(String url) {
        return url + (url.contains("?") ? "&" : "?") + CONNECTION_OPTIONS;
    }
}
