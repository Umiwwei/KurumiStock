package com.xinwei.kurumistock.notification;

import com.xinwei.kurumistock.messaging.BusinessEvent;
import com.xinwei.kurumistock.security.TokenService;
import com.xinwei.kurumistock.support.IntegrationTest;
import com.xinwei.kurumistock.support.TestData;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.math.BigDecimal;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.function.Predicate;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * 真实端口上的 SSE 端点（ADR 0023）：JWT 鉴权、帧格式（id/event/data + 注释心跳）、
 * 多标签页扇出、以及客户端断开后连接真的从注册表里摘掉。
 * <p>
 * 通知只在事务提交后才推，测试类自己的事务里看不到效果，所以写数据的部分都放 REQUIRES_NEW 单独提交，
 * 用户也在那个事务里建好（内层事务看不到外层未提交的用户行）。
 * 心跳调成 200ms 让「断开被及时发现」这件事在几秒内就能观察到。
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "app.notification.stream.heartbeat-ms=200")
class NotificationStreamIT extends IntegrationTest {

    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @Value("${local.server.port}") int port;
    @Autowired TokenService tokenService;
    @Autowired NotificationService notificationService;
    @Autowired NotificationStreamService streamService;
    @Autowired TestData data;
    @Autowired PlatformTransactionManager transactionManager;

    private final HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();

    int userId;
    String token;

    @BeforeEach
    void setUp() {
        committed(() -> {
            userId = data.newUser().getUserId();
            token = tokenService.issue(userId, "trader", false);
        });
    }

    @Test
    void withoutJwtTheStreamIsRejected() throws Exception {
        HttpResponse<String> response = client.send(request(null).GET().build(),
                HttpResponse.BodyHandlers.ofString());

        assertThat(response.statusCode()).as("SSE 端点必须走 JWT，不能进 permitAll").isEqualTo(401);
        // 401 由 Spring Security 直接返回，没有 content-type；有也绝不能是事件流
        assertThat(response.headers().firstValue("content-type").orElse("")).doesNotContain("text/event-stream");
    }

    @Test
    void everyConnectionOfTheUserReceivesTheNotificationAfterCommit() throws Exception {
        try (SseClient first = open(); SseClient second = open()) {
            assertThat(first.statusCode()).isEqualTo(200);
            assertThat(first.contentType()).as("连上就是一条 text/event-stream").startsWith("text/event-stream");
            assertThat(first.nextLine()).as("连上先发一条注释行").isEqualTo(": connected");
            assertThat(second.nextLine()).isEqualTo(": connected");
            assertThat(streamService.connectionCount(userId)).as("两个标签页注册两条连接").isEqualTo(2);

            String eventId = "it:sse:" + UUID.randomUUID();
            committed(() -> notificationService.handle(filledEvent(eventId)));

            assertThat(first.awaitLine(line -> line.startsWith("id:")))
                    .as("id 就是 eventId，客户端重连时可以带 Last-Event-ID").isEqualTo("id:" + eventId);
            assertThat(first.nextLine()).isEqualTo("event:notification");
            assertThat(first.nextLine()).as("data 行是 NotificationDto 的 JSON").startsWith("data:")
                    .contains("\"notificationId\":").contains("\"title\":\"成交提醒\"");
            assertThat(first.nextLine()).as("SSE 帧以空行结束").isEmpty();

            assertThat(second.awaitLine(line -> line.startsWith("id:")))
                    .as("同一用户的其他连接也要收到同一条").isEqualTo("id:" + eventId);
        }
    }

    @Test
    void heartbeatKeepsTheConnectionOpenWithCommentFrames() throws Exception {
        try (SseClient client = open()) {
            assertThat(client.nextLine()).isEqualTo(": connected");

            assertThat(client.awaitLine(line -> line.equals(": ping"))).as("每隔 heartbeat-ms 发一次心跳")
                    .isEqualTo(": ping");
        }
    }

    @Test
    void closedClientConnectionIsReleasedFromTheRegistry() throws Exception {
        SseClient client = open();
        try {
            assertThat(client.nextLine()).isEqualTo(": connected");
        } finally {
            client.close();
        }

        long deadline = System.nanoTime() + TIMEOUT.toNanos();
        while (streamService.connectionCount(userId) > 0 && System.nanoTime() < deadline) {
            Thread.sleep(50);
        }

        assertThat(streamService.connectionCount(userId)).as("断开后连接不能留在内存里").isZero();
    }

    /**
     * 每个用户的连接数有上限（默认 5）：第 6 条要明确失败，而不是挂一条收不到任何东西的空流。
     * 这里走真实端口，验的是「服务端抛出的 429 真的变成了 HTTP 状态码」这件事。
     */
    @Test
    void connectionsBeyondThePerUserLimitAreRejected() throws Exception {
        int limit = 5;
        SseClient[] clients = new SseClient[limit];
        try {
            for (int i = 0; i < limit; i++) {
                clients[i] = open();
                assertThat(clients[i].statusCode()).as("第 %d 条连接在上限内", i + 1).isEqualTo(200);
                assertThat(clients[i].nextLine()).isEqualTo(": connected");
            }
            assertThat(streamService.connectionCount(userId)).isEqualTo(limit);

            HttpResponse<String> rejected = client.send(request(token).GET().build(),
                    HttpResponse.BodyHandlers.ofString());

            assertThat(rejected.statusCode()).as("超出上限要 429").isEqualTo(429);
            assertThat(rejected.headers().firstValue("content-type").orElse(""))
                    .as("被拒绝的请求不能返回事件流").doesNotContain("text/event-stream");
            assertThat(streamService.connectionCount(userId)).as("被拒绝的连接不能占住位置").isEqualTo(limit);
        } finally {
            for (SseClient client : clients) {
                if (client != null) {
                    client.close();
                }
            }
        }
    }

    private SseClient open() throws Exception {
        HttpResponse<InputStream> response = client.send(request(token).GET().build(),
                HttpResponse.BodyHandlers.ofInputStream());
        return new SseClient(response);
    }

    private HttpRequest.Builder request(String bearer) {
        HttpRequest.Builder builder = HttpRequest.newBuilder(
                        URI.create("http://127.0.0.1:" + port + "/api/notifications/stream"))
                .timeout(Duration.ofSeconds(30))
                .header("Accept", "text/event-stream")
                .GET();
        if (bearer != null) {
            builder.header("Authorization", "Bearer " + bearer);
        }
        return builder;
    }

    private void committed(Runnable body) {
        TransactionTemplate template = new TransactionTemplate(transactionManager);
        template.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        template.executeWithoutResult(status -> body.run());
    }

    private BusinessEvent filledEvent(String eventId) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("orderId", 10);
        payload.put("pendingOrderId", null);
        payload.put("userId", userId);
        payload.put("symbol", "000001");
        payload.put("side", "buy");
        payload.put("orderType", "market");
        payload.put("quantity", 10);
        payload.put("price", new BigDecimal("12.340"));
        return new BusinessEvent(eventId, BusinessEvent.ORDER_FILLED, BusinessEvent.AGGREGATE_TYPE_ORDER, "10",
                Instant.now(), 1, payload);
    }

    /** 一个真的开着不关的 SSE 客户端：后台线程按行读，测试方法带超时地取行。 */
    private static final class SseClient implements AutoCloseable {

        private final HttpResponse<InputStream> response;
        private final BlockingQueue<String> lines = new LinkedBlockingQueue<>();
        private final Thread reader;

        private SseClient(HttpResponse<InputStream> response) {
            this.response = response;
            this.reader = new Thread(() -> {
                try (BufferedReader in = new BufferedReader(
                        new InputStreamReader(response.body(), StandardCharsets.UTF_8))) {
                    String line;
                    while ((line = in.readLine()) != null) {
                        lines.add(line);
                    }
                } catch (Exception ignored) {
                    // 客户端主动断开、连接被服务端关掉，都走这里，测试不关心
                }
            }, "sse-it-reader");
            this.reader.setDaemon(true);
            this.reader.start();
        }

        private int statusCode() {
            return response.statusCode();
        }

        private String contentType() {
            return response.headers().firstValue("content-type").orElse("");
        }

        private String nextLine() throws InterruptedException {
            String line = lines.poll(TIMEOUT.toSeconds(), TimeUnit.SECONDS);
            assertThat(line).as("10 秒内应该收到下一行 SSE").isNotNull();
            return line;
        }

        /** 跳过注释心跳行，等到第一条满足条件的行（帧的各行之间不会被心跳插进来，一次 send 是一个整体）。 */
        private String awaitLine(Predicate<String> match) throws InterruptedException {
            long deadline = System.nanoTime() + TIMEOUT.toNanos();
            while (System.nanoTime() < deadline) {
                String line = lines.poll(200, TimeUnit.MILLISECONDS);
                if (line != null && match.test(line)) {
                    return line;
                }
            }
            throw new AssertionError("10 秒内没有等到匹配的 SSE 行");
        }

        @Override
        public void close() {
            try {
                response.body().close();
            } catch (Exception ignored) {
                // 已经断了就无所谓
            }
            reader.interrupt();
        }
    }
}
