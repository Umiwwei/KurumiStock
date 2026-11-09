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

    private NotificationStreamService service(boolean enabled, long heartbeatMillis) {
        NotificationStreamService service = new NotificationStreamService(enabled, "30m", heartbeatMillis,
                JsonMapper.builder().build());
        service.startHeartbeat();
        services.add(service);
        return service;
    }
}
