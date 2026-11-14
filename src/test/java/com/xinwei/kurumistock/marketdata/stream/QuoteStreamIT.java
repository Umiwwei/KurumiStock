package com.xinwei.kurumistock.marketdata.stream;

import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.TestInstance;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;

/** 真 HTTP SSE 验证：默认无 Kafka 时读库推送、初始快照、序号精度和鉴权。 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "app.marketdata.stream.flush-ms=20")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class QuoteStreamIT extends IntegrationTest {
    @Value("${local.server.port}") int port;
    @Autowired QuoteStreamService stream;
    @Autowired TestData data;
    @Autowired TokenService tokens;
    @Autowired JdbcTemplate jdbc;
    @Autowired PlatformTransactionManager transactions;
    String token;
    final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();

    @AfterAll
    void closeStreams() { stream.stop(); }

    @BeforeEach
    void fixture() {
        committed(() -> {
            int user = data.newUser().getUserId();
            token = tokens.issue(user, "trader", false);
            data.quote("SSESTREAM", "12.34");
            jdbc.update("UPDATE latest_quote SET seq = 9223372036854775806 WHERE symbol = 'SSESTREAM'");
        });
    }

    @Test
    void noKafkaStillPushesDatabaseChangesAndReconnectGetsCurrentSnapshot() throws Exception {
        try (var body = http.send(request(token, "SSESTREAM"), HttpResponse.BodyHandlers.ofInputStream()).body()) {
            var reader = new BufferedReader(new InputStreamReader(body));
            assertThat(nextData(reader)).contains("\"price\":12.34", "\"seq\":\"9223372036854775806\"");
            committed(() -> jdbc.update("UPDATE latest_quote SET price=13.57, ts=clock_timestamp(), "
                    + "seq=9223372036854775807 WHERE symbol='SSESTREAM'"));
            assertThat(nextData(reader)).contains("\"price\":13.57", "\"seq\":\"9223372036854775807\"");
        }
        try (var body = http.send(request(token, "SSESTREAM"), HttpResponse.BodyHandlers.ofInputStream()).body()) {
            assertThat(nextData(new BufferedReader(new InputStreamReader(body)))).contains("\"price\":13.57");
        }
    }

    @Test
    void absentJwtAndInvalidSubscriptionAreRejected() throws Exception {
        assertThat(http.send(request(null, "SSESTREAM"), HttpResponse.BodyHandlers.ofString()).statusCode()).isEqualTo(401);
        assertThat(http.send(request(token, "bad!"), HttpResponse.BodyHandlers.ofString()).statusCode()).isEqualTo(400);
    }

    private HttpRequest request(String auth, String symbols) {
        var builder = HttpRequest.newBuilder(URI.create("http://localhost:" + port
                + "/api/market/quotes/stream?symbols=" + symbols)).timeout(Duration.ofSeconds(5));
        if (auth != null) builder.header("Authorization", "Bearer " + auth);
        return builder.GET().build();
    }

    private String nextData(BufferedReader reader) throws Exception {
        return CompletableFuture.supplyAsync(() -> {
            try {
                for (String line; (line = reader.readLine()) != null;) if (line.startsWith("data:")) return line;
                throw new IllegalStateException("报价流提前关闭");
            } catch (java.io.IOException error) { throw new java.io.UncheckedIOException(error); }
        }).get(6, TimeUnit.SECONDS);
    }

    private void committed(Runnable action) {
        var tx = new TransactionTemplate(transactions);
        tx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        tx.executeWithoutResult(status -> action.run());
    }
}
