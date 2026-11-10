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

import java.time.Duration;
import java.time.Instant;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;

/**
 * 站内通知的实时推送通道（ADR 0023）：每个用户一组 SSE 连接，通知落库提交后立刻推，前端轮询退化为断线兜底。
 * <p>
 * 连接只放在本进程内存里（{@code userId -> emitters}），所以：
 * <ul>
 *   <li>同一个用户开多个标签页会各拿一条连接，同一条通知会推给每一条；</li>
 *   <li>一条连接写失败（客户端已经断开）只摘掉这一条，不影响该用户的其它连接，也不影响别的用户；</li>
 *   <li>推送失败只记日志、摘连接，绝不把异常抛给调用方——调用方是 MQ 消费者的事务提交路径；</li>
 *   <li>写 socket 这件事不发生在调用方线程上：每条连接一个有界待写队列，由虚拟线程按顺序把帧写出去。
 *       调用方（MQ 消费者线程、心跳线程）只做入队；一个读不动的客户端只会卡住它自己那条连接的虚拟线程、
 *       填满它自己的队列，不会拖住消费者组，也不会拖住别的连接（包括同一个用户的其它标签页）；</li>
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
    /** 按令牌剩余寿命截短超时时的下限，见 {@link #connectionTimeoutMillis}。 */
    static final long MIN_TIMEOUT_MILLIS = 1_000;

    /**
     * userId -> 这个用户当前活着的连接。用并发集合：订阅/摘除在请求线程、MQ 消费者线程和心跳线程上都会发生。
     * 表里的每个 Set 只在这张 map 的 {@code compute}/{@code computeIfPresent} 里增删，不再单独拿出去改。
     */
    private final Map<Integer, Set<Connection>> connections = new ConcurrentHashMap<>();

    private final JsonMapper json;
    private final boolean enabled;
    private final long timeoutMillis;
    private final long heartbeatMillis;
    private final int maxConnectionsPerUser;
    private final ScheduledExecutorService heartbeat;
    /** 每条连接的待写队列长度；队列满就丢弃这一帧（见 {@link #enqueue}）。 */
    private final int queueCapacity;
    /**
     * 写帧用的虚拟线程：每条连接同一时刻最多一个在跑（{@link Connection#draining}），保证同一条连接上的帧按入队顺序发、
     * 不会两个线程同时写一个 emitter；不同连接互不等待。卡在慢 socket 上的只是一个虚拟线程，不占平台线程池。
     */
    private final ExecutorService writers;
    /** 因为连接的待写队列满（或应用正在关停）而丢弃的帧数；只看日志很难判断到底丢了多少。 */
    private final AtomicLong droppedWrites = new AtomicLong();
    /** 已入队 / 已跑完的写入次数，测试用来等异步写入落地。 */
    private final AtomicLong submittedWrites = new AtomicLong();
    private final AtomicLong completedWrites = new AtomicLong();

    public NotificationStreamService(
            @Value("${app.notification.stream.enabled:true}") boolean enabled,
            @Value("${app.notification.stream.timeout:30m}") String timeout,
            @Value("${app.notification.stream.heartbeat-ms:20000}") long heartbeatMillis,
            @Value("${app.notification.stream.max-connections-per-user:5}") int maxConnectionsPerUser,
            @Value("${app.notification.stream.queue-capacity:100}") int queueCapacity,
            JsonMapper json) {
        this.json = json;
        this.enabled = enabled;
        this.timeoutMillis = DurationStyle.detectAndParse(timeout).toMillis();
        // 这两个写错了不会在启动时露出来，而是运行期才表现成「连接一秒就断」或「所有人都 429」，所以直接拒绝
        if (timeoutMillis <= 0) {
            throw new IllegalArgumentException("app.notification.stream.timeout 必须是正的时长：" + timeout);
        }
        if (maxConnectionsPerUser < 1) {
            throw new IllegalArgumentException("app.notification.stream.max-connections-per-user 至少为 1："
                    + maxConnectionsPerUser + "；不需要实时推送时设置 app.notification.stream.enabled=false");
        }
        this.heartbeatMillis = heartbeatMillis;
        this.maxConnectionsPerUser = maxConnectionsPerUser;
        this.heartbeat = Executors.newSingleThreadScheduledExecutor(runnable -> {
            Thread thread = new Thread(runnable, "notification-sse-heartbeat");
            thread.setDaemon(true);
            return thread;
        });
        // 配置写成 0 或负数就当 1 用：这个值只影响背压深度，不值得为此让应用起不来。
        this.queueCapacity = Math.max(1, queueCapacity);
        this.writers = Executors.newThreadPerTaskExecutor(
                Thread.ofVirtual().name("notification-sse-writer-", 0).factory());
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
        writers.shutdownNow();
        for (var live : connections.values()) {
            for (Connection connection : live) {
                try {
                    connection.emitter.complete();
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
        return subscribe(userId, null);
    }

    /**
     * 同 {@link #subscribe(int)}，但连接最多活到 {@code tokenExpiresAt}：鉴权只在建连时做一次，
     * 令牌过期之后这条连接不能继续推。到点由 SseEmitter 超时关掉，前端带着新令牌重连。
     *
     * @param tokenExpiresAt 建连所用令牌的过期时间；{@code null} 表示不限制，只按配置的超时
     */
    public SseEmitter subscribe(int userId, Instant tokenExpiresAt) {
        if (!enabled) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "站内通知实时推送已关闭");
        }
        SseEmitter emitter = newEmitter(connectionTimeoutMillis(tokenExpiresAt));
        // 握手写在这里、而且要在入表之前写完：入表之后写线程随时可能往这条连接上写，
        // 两个线程同时写同一个 emitter 会把帧切碎。先写完握手再入表，写线程就只会往后排。
        try {
            emitter.send(SseEmitter.event().comment(CONNECTED_COMMENT));
        } catch (Exception e) {
            log.warn("用户 {} 建立 SSE 连接失败：{}", userId, e.toString());
            throw new ResponseStatusException(HttpStatus.INTERNAL_SERVER_ERROR, "站内通知推送连接建立失败");
        }
        // 注册必须是 map 上的一次原子操作：拆成「先取/建 Set 再 add」两步时，摘除那条连接刚好可以把
        // 还是空的 Set 从表里删掉，接着 add 就把新连接留在一个没人再引用的 Set 里——HTTP 已经返回 200，
        // 但这条连接永远收不到推送，也永远不会被心跳和数据摘除。
        Connection connection = new Connection(userId, emitter, queueCapacity);
        connections.compute(userId, (key, current) -> {
            Set<Connection> live = current == null ? ConcurrentHashMap.newKeySet() : current;
            if (live.size() >= maxConnectionsPerUser) {
                // 上限也在同一次原子操作里判断：否则并发建连可以一起越过上限。
                throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS,
                        "站内通知实时推送的连接数已达上限（" + maxConnectionsPerUser + " 条）");
            }
            live.add(connection);
            return live;
        });
        // 清理必须显式挂在这三个回调上：Spring 只在真的收到完成/超时/错误通知时才会调它们，
        // 不能指望 complete() 被调过来兜底（客户端直接断开时走的是 onError/onCompletion）。
        emitter.onCompletion(() -> discard(connection));
        emitter.onTimeout(() -> discard(connection));
        emitter.onError(error -> discard(connection));
        // 从表里读连接数，不用上面那个局部变量：局部变量只能证明「我们往某个 Set 里加过」，
        // 证明不了这条连接现在还在表里。
        log.debug("用户 {} 新建 SSE 连接，现有 {} 条", userId, connectionCount(userId));
        return emitter;
    }

    /** 建连用的 emitter；单独留一个方法是为了让测试能塞一条会卡住的连接进来（见 ADR 0023）。 */
    SseEmitter newEmitter(long timeoutMillis) {
        return new SseEmitter(timeoutMillis);
    }

    /**
     * 配置的超时和令牌剩余寿命取小。令牌已经过期（时钟误差、请求刚好卡在边界上）时也给一个很短的下限，
     * 而不是 0——SseEmitter 的 0 表示「用容器默认超时」，反而活得更久。
     */
    long connectionTimeoutMillis(Instant tokenExpiresAt) {
        if (tokenExpiresAt == null) {
            return timeoutMillis;
        }
        long remaining = Duration.between(Instant.now(), tokenExpiresAt).toMillis();
        return Math.max(MIN_TIMEOUT_MILLIS, Math.min(timeoutMillis, remaining));
    }

    /**
     * 推一条通知给某个用户的所有连接。没有连接、功能关闭、序列化失败都只是跳过，
     * 真正的写入排进每条连接自己的待写队列——这个方法在调用方线程上只做入队，不碰 socket：
     * 调用方是 MQ 消费者的事务提交回调，一个读不动的客户端不能把消费者组拖住。
     * 入队也不抛异常：这里抛出去会被当成消费失败导致消息重投。
     */
    public void publish(int userId, String eventId, NotificationDto notification) {
        if (!enabled || notification == null) {
            return;
        }
        Set<Connection> live = connections.get(userId);
        if (live == null || live.isEmpty()) {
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
        for (Connection connection : live) {
            // 每条连接单独建一个 builder：SseEventBuilderImpl.build() 会复用内部状态，不能跨 send 共享。
            enqueue(connection, SseEmitter.event().id(eventId).name(EVENT_NAME).data(payload));
        }
        log.debug("事件 {} 的通知已排进用户 {} 的 {} 条连接", eventId, userId, live.size());
    }

    /**
     * 把一帧排进这条连接的待写队列，必要时起一个虚拟线程去写。队列满（客户端读不动）时丢掉这一帧并记一条日志：
     * 通知已经落库，前端轮询会兜底，丢一帧比让调用方等着强。
     *
     * @return 是否入队成功
     */
    private boolean enqueue(Connection connection, SseEmitter.SseEventBuilder frame) {
        if (connection.closed) {
            // 连接刚被摘掉、调用方拿到的还是旧快照：没有人在等这一帧，不算丢弃
            return false;
        }
        if (!connection.pending.offer(frame)) {
            droppedWrites.incrementAndGet();
            log.warn("SSE 推送队列已满（客户端读不动），丢弃这一帧（用户 {}）：通知已经落库，前端轮询会兜底",
                    connection.userId);
            return false;
        }
        submittedWrites.incrementAndGet();
        schedule(connection);
        return true;
    }

    /** 这条连接没有虚拟线程在写就起一个；已经有了就由它顺带写完新入队的帧。 */
    private void schedule(Connection connection) {
        if (!connection.draining.compareAndSet(false, true)) {
            return;
        }
        try {
            writers.execute(() -> drain(connection));
        } catch (RejectedExecutionException e) {
            // 应用正在关停：队列里剩下的帧都写不出去了
            connection.draining.set(false);
            int dropped = connection.clear();
            droppedWrites.addAndGet(dropped);
            completedWrites.addAndGet(dropped);
            log.warn("应用正在关停，丢弃用户 {} 一条连接上待写的 {} 帧", connection.userId, dropped);
        }
    }

    /**
     * 把这条连接的待写队列写空。同一条连接同一时刻只有一个 drain 在跑，所以帧按入队顺序写出、不会并发写一个 emitter。
     * 写失败（客户端已经断开）就摘掉这条连接，剩下的帧直接丢掉。
     */
    private void drain(Connection connection) {
        for (;;) {
            SseEmitter.SseEventBuilder frame;
            while ((frame = connection.pending.poll()) != null) {
                try {
                    if (!connection.closed) {
                        connection.emitter.send(frame);
                    }
                } catch (Exception e) {
                    log.debug("用户 {} 的一条 SSE 连接写失败，摘掉它：{}", connection.userId, e.toString());
                    discard(connection);
                } finally {
                    completedWrites.incrementAndGet();
                }
            }
            connection.draining.set(false);
            // 放下标记之后再看一眼：放下之前刚好有帧入队、而入队方看到标记还在就没起线程，这一帧要由我们接着写
            if (connection.pending.isEmpty() || !connection.draining.compareAndSet(false, true)) {
                return;
            }
        }
    }

    /** 当前挂着的连接数，测试和排查用。 */
    int connectionCount(int userId) {
        Set<Connection> live = connections.get(userId);
        return live == null ? 0 : live.size();
    }

    /** 当前挂着的用户数，测试和排查用。 */
    int subscribers() {
        return connections.size();
    }

    /** 因为队列满/已关停而丢弃的帧数，测试和排查用。 */
    long droppedWrites() {
        return droppedWrites.get();
    }

    /**
     * 等所有已入队的写入跑完，测试用：写入在写线程上是异步的，{@code publish} 返回只代表入了队。
     *
     * @return {@code true} 表示等到了（超时返回 {@code false}）
     */
    boolean awaitWritesCompleted(long millis) throws InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(millis);
        while (completedWrites.get() < submittedWrites.get()) {
            if (System.nanoTime() > deadline) {
                return false;
            }
            Thread.sleep(5);
        }
        return true;
    }

    private void pingAll() {
        // 心跳也排进每条连接自己的队列：一条卡住的连接不能连带把别人的心跳也卡住。
        // 队列里已经有待写的帧就不再加心跳——那些帧写出去本身就能保活，也免得一条卡住的连接被心跳塞满。
        for (Set<Connection> live : connections.values()) {
            for (Connection connection : live) {
                if (connection.pending.isEmpty()) {
                    enqueue(connection, SseEmitter.event().comment(PING_COMMENT));
                }
            }
        }
    }

    /**
     * 摘掉一条连接，幂等：连接已经摘掉（或用户已经没有连接）时什么都不做。
     * 「摘连接 + Set 空了就删 key」必须在一次 {@code computeIfPresent} 里做完：分成两步时，
     * 中间新注册的连接会跟着被删掉的空 Set 一起从表里消失。
     */
    private void discard(Connection connection) {
        connection.closed = true;
        int userId = connection.userId;
        connections.computeIfPresent(userId, (key, live) -> {
            if (!live.remove(connection)) {
                return live;
            }
            if (live.isEmpty()) {
                log.debug("用户 {} 摘掉最后一条 SSE 连接", userId);
                return null;
            }
            log.debug("用户 {} 摘掉一条 SSE 连接，剩余 {} 条", userId, live.size());
            return live;
        });
    }

    /** 一条 SSE 连接和它自己的待写队列。 */
    private static final class Connection {

        private final int userId;
        private final SseEmitter emitter;
        private final ArrayBlockingQueue<SseEmitter.SseEventBuilder> pending;
        /** 有没有虚拟线程正在写这条连接；同一时刻最多一个。 */
        private final AtomicBoolean draining = new AtomicBoolean();
        /** 已经摘掉：不再入队，写线程把剩下的帧丢掉。 */
        private volatile boolean closed;

        private Connection(int userId, SseEmitter emitter, int queueCapacity) {
            this.userId = userId;
            this.emitter = emitter;
            this.pending = new ArrayBlockingQueue<>(queueCapacity);
        }

        /** 清空待写队列，返回清掉的帧数。 */
        private int clear() {
            int cleared = 0;
            while (pending.poll() != null) {
                cleared++;
            }
            return cleared;
        }
    }
}
