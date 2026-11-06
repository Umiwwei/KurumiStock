package com.xinwei.kurumistock.security;

import com.zaxxer.hikari.HikariDataSource;
import com.xinwei.kurumistock.support.IntegrationTest;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.availability.AvailabilityChangeEvent;
import org.springframework.boot.availability.ReadinessState;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.ApplicationContext;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;

import javax.sql.DataSource;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.sql.SQLTransientConnectionException;
import java.time.Duration;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.doCallRealMethod;
import static org.mockito.Mockito.doThrow;

/** 真实双端口 HTTP 测试，数据库故障只注入本测试上下文，不停止共享 PostgreSQL。 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "management.server.port=0")
class HealthProbeIT extends IntegrationTest {

    @Value("${local.server.port}") int applicationPort;
    @Value("${local.management.port}") int managementPort;
    @Autowired ApplicationContext context;
    @Autowired TokenService tokenService;
    @MockitoSpyBean DataSource dataSource;

    private final HttpClient client = HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(3)).build();

    private HttpResponse<String> get(int port, String path, String token) throws Exception {
        HttpRequest.Builder request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .timeout(Duration.ofSeconds(5));
        if (token != null) {
            request.header("Authorization", "Bearer " + token);
        }
        return client.send(request.GET().build(), HttpResponse.BodyHandlers.ofString());
    }

    private void assertProbe(String probe, int status, String health) throws Exception {
        HttpResponse<String> response = get(managementPort, "/actuator/health/" + probe, null);
        assertThat(response.statusCode()).isEqualTo(status);
        assertThat(response.body()).isEqualTo("{\"status\":\"" + health + "\"}");
    }

    @Test
    void databaseFailureMakesOnlyReadinessFailAndRecoveryIsAutomatic() throws Exception {
        assertProbe("readiness", 200, "UP");
        // 绕过 JDBC 观测代理，在实际连接池上注入故障，保留真实请求中的观测链路。
        HikariDataSource pool = dataSource.unwrap(HikariDataSource.class);
        doThrow(new SQLTransientConnectionException("simulated database outage"))
                .when(pool).getConnection();
        try {
            assertProbe("readiness", 503, "DOWN");
            assertProbe("liveness", 200, "UP");
        } finally {
            doCallRealMethod().when(pool).getConnection();
        }
        assertProbe("readiness", 200, "UP");
    }

    @Test
    void applicationMustAcceptTrafficBeforeBecomingReady() throws Exception {
        AvailabilityChangeEvent.publish(context, ReadinessState.REFUSING_TRAFFIC);
        try {
            assertProbe("readiness", 503, "OUT_OF_SERVICE");
            assertProbe("liveness", 200, "UP");
        } finally {
            AvailabilityChangeEvent.publish(context, ReadinessState.ACCEPTING_TRAFFIC);
        }
        assertProbe("readiness", 200, "UP");
    }

    @Test
    void probesAreUnavailableOnApplicationPortEvenForAdmin() throws Exception {
        String admin = tokenService.issue(1, "probe-test", true);
        for (String path : new String[]{"/actuator/health/readiness", "/actuator/health/liveness"}) {
            assertThat(get(applicationPort, path, null).statusCode()).isEqualTo(401);
            assertThat(get(applicationPort, path, admin).statusCode()).isEqualTo(404);
        }
    }

    @Test
    void managementPortExposesOnlyProbeStatus() throws Exception {
        assertProbe("liveness", 200, "UP");
        assertProbe("readiness", 200, "UP");
        assertThat(get(managementPort, "/actuator/health", null).statusCode()).isEqualTo(403);
        assertThat(get(managementPort, "/actuator/health/readiness/db", null).statusCode()).isEqualTo(403);
        String admin = tokenService.issue(1, "probe-test", true);
        for (String path : new String[]{"/actuator/env", "/actuator/metrics", "/actuator/flyway"}) {
            assertThat(get(managementPort, path, admin).statusCode()).isEqualTo(404);
        }
    }
}
