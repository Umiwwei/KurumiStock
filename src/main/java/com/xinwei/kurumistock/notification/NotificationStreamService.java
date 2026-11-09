package com.xinwei.kurumistock.notification;

import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.convert.DurationStyle;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import tools.jackson.databind.json.JsonMapper;

import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * 站内通知的实时推送通道（ADR 0023）：每个用户一组 SSE 连接，通知落库提交后立刻推，前端轮询退化为断线兜底。
 * <p>
 * 连接只放在本进程内存里（{@code userId -> emitters}），所以：
 * <ul>
 *   <li>同一个用户开多个标签页会各拿一条连接，同一条通知会推给每一条；</li>
 *   <li>一条连接写失败（客户端已经断开）只摘掉这一条，不影响该用户的其它连接，也不影响别的用户；</li>
 *   <li>推送失败只记日志、摘连接，绝不把异常抛给调用方——调用方是 MQ 消费者的事务提交路径；</li>
 *   <li>多实例部署时各实例只推给连在自己身上的连接，见 ADR 0023 的局限说明。</li>
 * </ul>
 * 帧格式（Spring 的 {@code SseEmitter} 生成，已按字节核对）：
 * <pre>
 * id:&lt;eventId&gt;\n          // 前端记下来，重连时可以带 Last-Event-ID
 * event:notification\n     // 事件名，前端 listen("notification")
 * data:&lt;NotificationDto 的 JSON&gt;\n
 * \n                       // 帧结束的空行
 * </pre>
 * 心跳和建连握手都是注释行（{@code :} 开头，SSE 客户端会忽略）：建连发 {@code ": connected"}，
 * 之后每 {@code app.notification.stream.heartbeat-ms} 发一次 {@code ": ping"}，用来穿透中间代理的空闲回收。
 */
@Service
public class NotificationStreamService {

    private static final Logger log = LoggerFactory.getLogger(NotificationStreamService.class);

    /** SSE 事件名，前端按这个名字 listen。 */
    static final String EVENT_NAME = "notification";
    /**
     * 建连后先发的注释行，让前端立刻拿到响应头，也让中间代理不要缓冲这条响应。
     * {@code SseEmitter.comment(v)} 输出的是 {@code ":" + v + "\n"}，所以这里自己带上空格。
     */
    static final String CONNECTED_COMMENT = " connected";
    /** 心跳注释行，语义上就是 {@code : ping}；同样由 {@code comment()} 加前缀冒号。 */
    static final String PING_COMMENT = " ping";

    /**
     * userId -> 这个用户当前活着的连接。用并发集合：订阅/摘除在请求线程、MQ 消费者线程和心跳线程上都会发生。
     * 表里的每个 Set 只在这张 map 的 {@code compute}/{@code computeIfPresent} 里增删，不再单独拿出去改。
     */
    private final Map<Integer, Set<SseEmitter>> connections = new ConcurrentHashMap<>();

    private final JsonMapper json;
    private final boolean enabled;
    private final long timeoutMillis;
    private final long heartbeatMillis;
    private final int maxConnectionsPerUser;
    private final ScheduledExecutorService heartbeat;

    public NotificationStreamService(
            @Value("${app.notification.stream.enabled:true}") boolean enabled,
            @Value("${app.notification.stream.timeout:30m}") String timeout,
            @Value("${app.notification.stream.heartbeat-ms:20000}") long heartbeatMillis,
            @Value("${app.notification.stream.max-connections-per-user:5}") int maxConnectionsPerUser,
            JsonMapper json) {
        this.json = json;
        this.enabled = enabled;
        this.timeoutMillis = DurationStyle.detectAndParse(timeout).toMillis();
        this.heartbeatMillis = heartbeatMillis;
        this.maxConnectionsPerUser = maxConnectionsPerUser;
        this.heartbeat = Executors.newSingleThreadScheduledExecutor(runnable -> {
            Thread thread = new Thread(runnable, "notification-sse-heartbeat");
            thread.setDaemon(true);
            return thread;
        });
    }

    @PostConstruct
    void startHeartbeat() {
        if (!enabled || heartbeatMillis <= 0) {
            return;
        }
        heartbeat.scheduleAtFixedRate(this::pingAll, heartbeatMillis, heartbeatMillis, TimeUnit.MILLISECONDS);
    }

    @PreDestroy
    void stopHeartbeat() {
        heartbeat.shutdownNow();
        for (var emitters : connections.values()) {
            for (SseEmitter emitter : emitters) {
                try {
                    emitter.complete();
                } catch (RuntimeException e) {
                    // 关闭应用时连接可能已经断了，忽略
                }
            }
        }
        connections.clear();
    }

    /**
     * 新建一条 SSE 连接，并把它挂到该用户名下。
     * 每个用户的连接数上限是 {@code app.notification.stream.max-connections-per-user}，超过就拒绝，
     * 免得一个客户端（或一个刷不出来的页面）把服务端线程和内存吃光。
     *
     * @throws ResponseStatusException 503：{@code app.notification.stream.enabled=false}，明确失败而不是返回空流；
     *                                 429：这个用户已经挂了上限条连接
     */
    public SseEmitter subscribe(int userId) {
        if (!enabled) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "站内通知实时推送已关闭");
        }
        SseEmitter emitter = new SseEmitter(timeoutMillis);
        // 注册必须是 map 上的一次原子操作：拆成「先取/建 Set 再 add」两步时，摘除那条连接刚好可以把
        // 还是空的 Set 从表里删掉，接着 add 就把新连接留在一个没人再引用的 Set 里——HTTP 已经返回 200，
        // 但这条连接永远收不到推送，也永远不会被心跳和数据摘除。
        connections.compute(userId, (key, current) -> {
            Set<SseEmitter> live = current == null ? ConcurrentHashMap.newKeySet() : current;
            if (live.size() >= maxConnectionsPerUser) {
                // 上限也在同一次原子操作里判断：否则并发建连可以一起越过上限。
                throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS,
                        "站内通知实时推送的连接数已达上限（" + maxConnectionsPerUser + " 条）");
            }
            live.add(emitter);
            return live;
        });
        // 清理必须显式挂在这三个回调上：Spring 只在真的收到完成/超时/错误通知时才会调它们，
        // 不能指望 complete() 被调过来兜底（客户端直接断开时走的是 onError/onCompletion）。
        emitter.onCompletion(() -> discard(userId, emitter));
        emitter.onTimeout(() -> discard(userId, emitter));
        emitter.onError(error -> discard(userId, emitter));
        try {
            emitter.send(SseEmitter.event().comment(CONNECTED_COMMENT));
        } catch (Exception e) {
            discard(userId, emitter);
            log.warn("用户 {} 建立 SSE 连接失败：{}", userId, e.toString());
            throw new ResponseStatusException(HttpStatus.INTERNAL_SERVER_ERROR, "站内通知推送连接建立失败");
        }
        // 从表里读连接数，不用上面那个局部变量：局部变量只能证明「我们往某个 Set 里加过」，
        // 证明不了这条连接现在还在表里。
        log.debug("用户 {} 新建 SSE 连接，现有 {} 条", userId, connectionCount(userId));
        return emitter;
    }

    /**
     * 推一条通知给某个用户的所有连接。没有连接、功能关闭、序列化失败、某条连接写失败都只是跳过/摘除，
     * 不会抛异常：调用方在 MQ 消费者的事务提交回调里，这里抛出去会被当成消费失败导致消息重投。
     */
    public void publish(int userId, String eventId, NotificationDto notification) {
        if (!enabled || notification == null) {
            return;
        }
        Set<SseEmitter> emitters = connections.get(userId);
        if (emitters == null || emitters.isEmpty()) {
            return;
        }
        String payload;
        try {
            // 序列化成 JSON 字符串再发：帧里就是 data:<json>，不依赖 MVC 的消息转换器选择，
            // 也不会在响应已经提交之后去改 Content-Type。
            payload = json.writeValueAsString(notification);
        } catch (RuntimeException e) {
            log.warn("通知 {} 序列化失败，跳过实时推送：{}", eventId, e.toString());
            return;
        }
        int sent = 0;
        for (SseEmitter emitter : emitters) {
            try {
                emitter.send(frame(eventId, payload));
                sent++;
            } catch (Exception e) {
                log.debug("用户 {} 的一条 SSE 连接写失败，摘掉它：{}", userId, e.toString());
                discard(userId, emitter);
            }
        }
        log.debug("事件 {} 的通知已实时推给用户 {} 的 {} 条连接", eventId, userId, sent);
    }

    /** 当前挂着的连接数，测试和排查用。 */
    int connectionCount(int userId) {
        Set<SseEmitter> emitters = connections.get(userId);
        return emitters == null ? 0 : emitters.size();
    }

    /** 当前挂着的用户数，测试和排查用。 */
    int subscribers() {
        return connections.size();
    }

    private static SseEmitter.SseEventBuilder frame(String eventId, String payload) {
        // 每条连接单独建一个 builder：SseEventBuilderImpl.build() 会复用内部状态，不能跨 send 共享。
        return SseEmitter.event().id(eventId).name(EVENT_NAME).data(payload);
    }

    private void pingAll() {
        for (var entry : connections.entrySet()) {
            for (SseEmitter emitter : entry.getValue()) {
                try {
                    emitter.send(SseEmitter.event().comment(PING_COMMENT));
                } catch (Exception e) {
                    log.debug("用户 {} 的 SSE 心跳写失败，摘掉这条连接：{}", entry.getKey(), e.toString());
                    discard(entry.getKey(), emitter);
                }
            }
        }
    }

    /**
     * 摘掉一条连接，幂等：连接已经摘掉（或用户已经没有连接）时什么都不做。
     * 「摘连接 + Set 空了就删 key」必须在一次 {@code computeIfPresent} 里做完：分成两步时，
     * 中间新注册的连接会跟着被删掉的空 Set 一起从表里消失。
     */
    private void discard(int userId, SseEmitter emitter) {
        connections.computeIfPresent(userId, (key, emitters) -> {
            if (!emitters.remove(emitter)) {
                return emitters;
            }
            if (emitters.isEmpty()) {
                log.debug("用户 {} 摘掉最后一条 SSE 连接", userId);
                return null;
            }
            log.debug("用户 {} 摘掉一条 SSE 连接，剩余 {} 条", userId, emitters.size());
            return emitters;
        });
    }
}
