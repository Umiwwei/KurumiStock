package com.xinwei.kurumistock.notification;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import tools.jackson.databind.json.JsonMapper;

import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * {@link NotificationStreamService} 的连接表行为：多标签页注册、坏连接隔离、开关关闭。
 * 帧的真实字节和客户端断连后的清理在 {@link NotificationStreamIT} 里用真容器验。
 */
class NotificationStreamServiceTest {

    private static final NotificationDto DTO = new NotificationDto(1L, "ORDER_FILLED", "成交提醒",
            "成交提醒：买入 000001 10 股 @ 12.340", false, OffsetDateTime.now());

    private final List<NotificationStreamService> services = new ArrayList<>();

    @AfterEach
    void stopHeartbeats() {
        services.forEach(NotificationStreamService::stopHeartbeat);
    }

    @Test
    void everyConnectionOfTheSameUserIsRegistered() {
        NotificationStreamService service = service(true, 0);

        service.subscribe(7);
        service.subscribe(7);
        service.subscribe(8);

        assertThat(service.connectionCount(7)).as("同一用户开两个标签页就有两条连接").isEqualTo(2);
        assertThat(service.connectionCount(8)).isEqualTo(1);
        assertThat(service.subscribers()).as("按用户去重").isEqualTo(2);
    }

    @Test
    void deadConnectionIsDroppedAndOthersAreUntouched() {
        NotificationStreamService service = service(true, 0);
        SseEmitter dead = service.subscribe(7);
        service.subscribe(7);
        service.subscribe(8);
        dead.complete(); // 模拟这条连接已经断掉

        service.publish(7, "order:1:filled", DTO);

        assertThat(service.connectionCount(7)).as("写失败的那条被摘掉，好的那条还在").isEqualTo(1);
        assertThat(service.connectionCount(8)).as("别的用户完全不受影响").isEqualTo(1);
        assertThat(service.subscribers()).isEqualTo(2);
    }

    @Test
    void lastConnectionOfAUserRemovesTheUserEntry() {
        NotificationStreamService service = service(true, 0);
        SseEmitter only = service.subscribe(7);
        only.complete();

        service.publish(7, "order:2:filled", DTO);

        assertThat(service.connectionCount(7)).isZero();
        assertThat(service.subscribers()).as("没有连接的用户不能留在表里").isZero();
    }

    @Test
    void publishingWithoutConnectionsOrNotificationIsANoOp() {
        NotificationStreamService service = service(true, 0);
        service.subscribe(7);

        assertThatCode(() -> service.publish(99, "order:3:filled", DTO)).doesNotThrowAnyException();
        assertThatCode(() -> service.publish(7, "order:4:filled", null)).doesNotThrowAnyException();

        assertThat(service.connectionCount(7)).as("空推送不能摘掉正常连接").isEqualTo(1);
    }

    @Test
    void disabledSwitchRejectsSubscribeAndSkipsPublishing() {
        NotificationStreamService service = service(false, 0);

        assertThatThrownBy(() -> service.subscribe(7))
                .isInstanceOf(ResponseStatusException.class)
                .satisfies(e -> assertThat(((ResponseStatusException) e).getStatusCode())
                        .as("关闭时要明确失败，不能返回一条永远不推的空流").isEqualTo(HttpStatus.SERVICE_UNAVAILABLE))
                .hasMessageContaining("实时推送已关闭");
        assertThat(service.subscribers()).isZero();
        assertThatCode(() -> service.publish(7, "order:5:filled", DTO)).doesNotThrowAnyException();
    }

    @Test
    void heartbeatKeepsLiveConnections() throws Exception {
        NotificationStreamService service = service(true, 20);
        service.subscribe(7);

        Thread.sleep(150);

        assertThat(service.connectionCount(7)).as("心跳发不出去才摘连接，能发就不能摘").isEqualTo(1);
    }

    /**
     * 注册和摘除都只在这张表上做一次原子操作，所以并发下不会丢连接。
     * 老写法（先 {@code computeIfAbsent} 取 Set、再 {@code add}；摘除时先 {@code get}、再
     * {@code remove}、「空了就删 key」）中间有窗口：新连接会留在已经从表里删掉的 Set 里，
     * HTTP 返回 200 却永远收不到推送。断言放在每轮 {@code subscribe} 之后，把这个症状直接测出来。
     */
    @Test
    void concurrentSubscribeAndDiscardNeverLoseAConnection() throws Exception {
        int threads = 8;
        int rounds = 400;
        // 上限放宽到线程数的两倍：这个测试只盯注册竞态，不要让 429 混进来（上限在另一个测试里验）
        NotificationStreamService service = service(true, 0, threads * 2);
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch start = new CountDownLatch(1);
        List<Future<?>> jobs = new ArrayList<>();
        for (int i = 0; i < threads; i++) {
            jobs.add(pool.submit(() -> {
                start.await();
                for (int round = 0; round < rounds; round++) {
                    SseEmitter emitter = service.subscribe(7);
                    assertThat(service.connectionCount(7))
                            .as("第 %d 轮：subscribe 返回后这条连接必须已经在表里", round).isPositive();
                    emitter.complete(); // 模拟这条连接断掉，随后的 publish 会把它摘掉
                    service.publish(7, "order:race:filled", DTO);
                }
                return null;
            }));
        }
        start.countDown();
        for (Future<?> job : jobs) {
            job.get(30, TimeUnit.SECONDS);
        }
        pool.shutdownNow();

        SseEmitter last = service.subscribe(7);
        assertThat(service.connectionCount(7)).as("并发结束后新连接照样注册得上").isEqualTo(1);
        assertThat(service.subscribers()).isEqualTo(1);
        last.complete();
        service.publish(7, "order:race:end", DTO);
        assertThat(service.connectionCount(7)).as("并发留下的连接都要能被正常摘干净").isZero();
        assertThat(service.subscribers()).as("没有连接的用户不能留在表里").isZero();
    }

    /** 超过每用户上限的连接要明确拒绝（429），而不是挂一条收不到推送的空流。 */
    @Test
    void connectionsBeyondThePerUserLimitAreRejected() {
        NotificationStreamService service = service(true, 0, 2);
        SseEmitter first = service.subscribe(9);
        service.subscribe(9);

        assertThatThrownBy(() -> service.subscribe(9))
                .isInstanceOf(ResponseStatusException.class)
                .hasMessageContaining("2 条")
                .extracting(e -> ((ResponseStatusException) e).getStatusCode())
                .isEqualTo(HttpStatus.TOO_MANY_REQUESTS);
        assertThat(service.connectionCount(9)).as("被拒绝的连接不能占住位置").isEqualTo(2);

        // 别的用户不受影响，超出上限的用户腾出位置后还能再连
        service.subscribe(10);
        first.complete();
        service.publish(9, "order:limit:filled", DTO);
        assertThat(service.connectionCount(9)).as("摘掉一条后重新有余量").isEqualTo(1);
        service.subscribe(9);
        assertThat(service.connectionCount(9)).isEqualTo(2);
        assertThat(service.connectionCount(10)).isEqualTo(1);
    }

    private NotificationStreamService service(boolean enabled, long heartbeatMillis) {
        return service(enabled, heartbeatMillis, 5);
    }

    private NotificationStreamService service(boolean enabled, long heartbeatMillis, int maxConnectionsPerUser) {
        NotificationStreamService service = new NotificationStreamService(enabled, "30m", heartbeatMillis,
                maxConnectionsPerUser, JsonMapper.builder().build());
        service.startHeartbeat();
        services.add(service);
        return service;
    }
}
