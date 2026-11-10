package com.xinwei.kurumistock.notification;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import tools.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

/**
 * {@link NotificationStreamService} 的连接表行为：多标签页注册、坏连接隔离、开关关闭，
 * 以及写入排进每条连接自己的队列之后的背压和连接间隔离。
 * 帧的真实字节和客户端断连后的清理在 {@link NotificationStreamIT} 里用真容器验。
 */
class NotificationStreamServiceTest {

    /** 这些测试不测队列满，把容量放大到不会丢：写入是异步的，别让「写线程还没跑」变成断言的不确定。 */
    private static final int DEFAULT_QUEUE_CAPACITY = 10_000;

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
    void deadConnectionIsDroppedAndOthersAreUntouched() throws Exception {
        NotificationStreamService service = service(true, 0);
        SseEmitter dead = service.subscribe(7);
        service.subscribe(7);
        service.subscribe(8);
        dead.complete(); // 模拟这条连接已经断掉

        service.publish(7, "order:1:filled", DTO);
        assertThat(service.awaitWritesCompleted(2_000)).as("写入在写线程上，等它跑完再断言").isTrue();

        assertThat(service.connectionCount(7)).as("写失败的那条被摘掉，好的那条还在").isEqualTo(1);
        assertThat(service.connectionCount(8)).as("别的用户完全不受影响").isEqualTo(1);
        assertThat(service.subscribers()).isEqualTo(2);
    }

    @Test
    void lastConnectionOfAUserRemovesTheUserEntry() throws Exception {
        NotificationStreamService service = service(true, 0);
        SseEmitter only = service.subscribe(7);
        only.complete();

        service.publish(7, "order:2:filled", DTO);
        assertThat(service.awaitWritesCompleted(2_000)).isTrue();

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
        assertThat(service.droppedWrites()).as("没人可推不算丢弃").isZero();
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
        // 上限放宽到「可能同时存在的连接总数」：写入改成异步之后，已 complete 的连接由写线程
        // 顺手摘掉，写线程落后时表里会多挂一会儿，这个测试只盯注册竞态，不要让 429 混进来
        // （上限在另一个测试里验）。
        NotificationStreamService service = service(true, 0, threads * rounds + 1);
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
        assertThat(service.awaitWritesCompleted(30_000)).as("先把这一轮入队的写入跑完，后面才算得准").isTrue();
        assertThat(service.droppedWrites()).as("容量放大到不会丢，丢弃说明真的堵住了").isZero();

        SseEmitter last = service.subscribe(7);
        assertThat(service.connectionCount(7)).as("并发结束后新连接照样注册得上").isEqualTo(1);
        assertThat(service.subscribers()).isEqualTo(1);
        last.complete();
        service.publish(7, "order:race:end", DTO);
        assertThat(service.awaitWritesCompleted(2_000)).isTrue();
        assertThat(service.connectionCount(7)).as("并发留下的连接都要能被正常摘干净").isZero();
        assertThat(service.subscribers()).as("没有连接的用户不能留在表里").isZero();
    }

    /**
     * 写入必须离开调用方线程：调用方是 MQ 消费者的事务提交回调，一个读不动的客户端
     * 不能把消费者线程拖住，也不能拖住别的连接——别的用户的，以及同一个用户别的标签页的。
     * 这里用一条卡在闸门上的连接验：发布立刻返回、别的连接照常收到、卡住的连接队列满了只丢它自己的帧并记数。
     */
    @Test
    void aStuckClientBlocksNeitherTheCallerNorOtherConnections() throws Exception {
        SlowEmitterService service = new SlowEmitterService(true, 1);
        services.add(service);
        SlowEmitter stuck = (SlowEmitter) service.subscribe(7);
        SlowEmitter otherUser = (SlowEmitter) service.subscribe(8);
        stuck.block();

        long startedAt = System.nanoTime();
        service.publish(7, "order:slow:filled", DTO);
        long elapsedMillis = (System.nanoTime() - startedAt) / 1_000_000;
        assertThat(elapsedMillis).as("发布不能等慢客户端写完").isLessThan(500);
        assertThat(stuck.awaitBlocked(2_000)).as("写线程确实卡在这条连接上").isTrue();

        // 第一帧卡在 socket 上，队列容量只有 1：第二帧占住队列，第三、四帧只能丢
        service.publish(7, "order:slow2:filled", DTO);
        service.publish(7, "order:slow3:filled", DTO);
        assertThatCode(() -> service.publish(7, "order:slow4:filled", DTO)).doesNotThrowAnyException();
        assertThat(service.droppedWrites()).as("队列满时丢弃并记数，而不是无限排队或抛给调用方").isEqualTo(2);

        service.publish(8, "order:fast:filled", DTO);
        assertThat(otherUser.awaitFrameContaining("order:fast:filled", 2_000))
                .as("卡住一个用户不能拖住别的用户").isTrue();

        // 同一个用户新开一个标签页：卡住的那条不能连累它
        SlowEmitter sibling = (SlowEmitter) service.subscribe(7);
        service.publish(7, "order:sibling:filled", DTO);
        assertThat(sibling.awaitFrameContaining("order:sibling:filled", 2_000))
                .as("卡住一条连接不能拖住同一用户的其它连接").isTrue();
        assertThat(service.droppedWrites()).as("这一帧在卡住的那条上照样丢，只丢那一条的").isEqualTo(3);

        stuck.release();
        assertThat(stuck.awaitFrameContaining("order:slow:filled", 5_000)).as("放行后卡住的那条照常送达").isTrue();
        assertThat(stuck.awaitFrameContaining("order:slow2:filled", 5_000)).as("排在队列里的那帧也送达").isTrue();
        assertThat(service.awaitWritesCompleted(5_000)).isTrue();
        assertThat(stuck.contains("order:slow3:filled")).as("丢掉的帧不会补发").isFalse();
        assertThat(service.connectionCount(7)).as("慢连接恢复后依然是活的").isEqualTo(2);
        assertThat(service.connectionCount(8)).isEqualTo(1);
    }

    /** 鉴权只在建连时做一次：连接最多活到令牌过期，和配置的超时取小。 */
    @Test
    void connectionNeverOutlivesTheTokenItWasOpenedWith() {
        NotificationStreamService service = service(true, 0);

        SseEmitter soon = service.subscribe(7, Instant.now().plusSeconds(60));
        SseEmitter later = service.subscribe(7, Instant.now().plus(Duration.ofHours(12)));
        SseEmitter expired = service.subscribe(7, Instant.now().minusSeconds(5));
        SseEmitter unknown = service.subscribe(7, null);

        assertThat(soon.getTimeout()).as("令牌一分钟后过期，连接也只能活一分钟")
                .isBetween(55_000L, 60_000L);
        assertThat(later.getTimeout()).as("令牌比配置活得久，按配置的 30 分钟").isEqualTo(30 * 60_000L);
        assertThat(expired.getTimeout()).as("已过期也给一个很短的下限，不能是 0（0 等于容器默认超时）")
                .isEqualTo(NotificationStreamService.MIN_TIMEOUT_MILLIS);
        assertThat(unknown.getTimeout()).isEqualTo(30 * 60_000L);
    }

    /** 超过每用户上限的连接要明确拒绝（429），而不是挂一条收不到推送的空流。 */
    @Test
    void connectionsBeyondThePerUserLimitAreRejected() throws Exception {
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
        assertThat(service.awaitWritesCompleted(2_000)).isTrue();
        assertThat(service.connectionCount(9)).as("摘掉一条后重新有余量").isEqualTo(1);
        service.subscribe(9);
        assertThat(service.connectionCount(9)).isEqualTo(2);
        assertThat(service.connectionCount(10)).isEqualTo(1);
    }

    @Test
    void refusesANonPositiveTimeoutOrConnectionLimit() {
        JsonMapper json = JsonMapper.builder().build();
        assertThatThrownBy(() -> new NotificationStreamService(true, "0s", 0, 5, DEFAULT_QUEUE_CAPACITY, json))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("app.notification.stream.timeout");
        assertThatThrownBy(() -> new NotificationStreamService(true, "-1m", 0, 5, DEFAULT_QUEUE_CAPACITY, json))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("app.notification.stream.timeout");
        assertThatThrownBy(() -> new NotificationStreamService(true, "30m", 0, 0, DEFAULT_QUEUE_CAPACITY, json))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("max-connections-per-user");
    }

    private NotificationStreamService service(boolean enabled, long heartbeatMillis) {
        return service(enabled, heartbeatMillis, 5);
    }

    private NotificationStreamService service(boolean enabled, long heartbeatMillis, int maxConnectionsPerUser) {
        return service(enabled, heartbeatMillis, maxConnectionsPerUser, DEFAULT_QUEUE_CAPACITY);
    }

    private NotificationStreamService service(boolean enabled, long heartbeatMillis, int maxConnectionsPerUser,
                                              int queueCapacity) {
        NotificationStreamService service = new NotificationStreamService(enabled, "30m", heartbeatMillis,
                maxConnectionsPerUser, queueCapacity, JsonMapper.builder().build());
        service.startHeartbeat();
        services.add(service);
        return service;
    }

    /** 一个会卡住的连接：写到它身上就停在闸门上，直到测试放行；同时记下收到过的帧。 */
    private static final class SlowEmitter extends SseEmitter {

        private final CountDownLatch gate = new CountDownLatch(1);
        private final CountDownLatch blocked = new CountDownLatch(1);
        private final List<String> frames = new CopyOnWriteArrayList<>();
        private volatile boolean block;

        private SlowEmitter() {
            super(30_000L);
        }

        private void block() {
            this.block = true;
        }

        private void release() {
            this.gate.countDown();
        }

        private boolean awaitBlocked(long millis) throws InterruptedException {
            return this.blocked.await(millis, TimeUnit.MILLISECONDS);
        }

        private boolean awaitFrameContaining(String eventId, long millis) throws InterruptedException {
            long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(millis);
            while (!contains(eventId)) {
                if (System.nanoTime() > deadline) {
                    return false;
                }
                Thread.sleep(5);
            }
            return true;
        }

        private boolean contains(String eventId) {
            return frames.stream().anyMatch(frame -> frame.contains(eventId));
        }

        @Override
        public void send(SseEventBuilder builder) throws IOException {
            // 帧文本要自己拼：SseEventBuilderImpl.build() 返回的是 DataWithMediaType 集合，它没有
            // toString()（打出来只是对象地址），而且 build() 不是幂等的——每调一次都会再追加一个换行帧。
            // 所以这里只 build 一次、把各段数据拼成完整的帧文本，再把这个集合交给 ResponseBodyEmitter
            // 的写出方法：既走真实语义（连接已完成就抛 IllegalStateException，没初始化就先缓冲），
            // 又不会像 super.send(Object) 那样回头再调一次本方法而递归。
            var data = builder.build();
            StringBuilder rendered = new StringBuilder();
            for (var entry : data) {
                rendered.append(entry.getData());
            }
            String frame = rendered.toString();
            if (block) {
                blocked.countDown();
                try {
                    if (!gate.await(10, TimeUnit.SECONDS)) {
                        throw new IOException("测试没有放行这条连接");
                    }
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new IOException("等放行时被中断", e);
                }
            }
            super.send(data);
            frames.add(frame);
        }
    }

    /** 用会卡住的连接替换默认 emitter；只为测背压和用户之间的隔离，不进生产。 */
    private static final class SlowEmitterService extends NotificationStreamService {

        private SlowEmitterService(boolean enabled, int queueCapacity) {
            super(enabled, "30m", 0, 5, queueCapacity, JsonMapper.builder().build());
        }

        @Override
        SseEmitter newEmitter(long timeoutMillis) {
            return new SlowEmitter();
        }
    }
}
