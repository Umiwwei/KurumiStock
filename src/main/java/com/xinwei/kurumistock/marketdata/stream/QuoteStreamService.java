package com.xinwei.kurumistock.marketdata.stream;

import com.xinwei.kurumistock.marketdata.Tick;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.jooq.DSLContext;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import tools.jackson.databind.json.JsonMapper;

import java.time.Duration;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;

import static com.xinwei.kurumistock.jooq.Tables.LATEST_QUOTE;

/**
 * 报价 SSE。Kafka 组只更新有界的连接缓冲，socket 写入交给虚拟线程；慢客户端不阻塞提交 offset。
 * 每连接最多 50 只股票，以 (ts,seq) 合并最新值，每 250ms 最多一帧。不开 Kafka 时每秒批量读库兜底。
 */
@Service
public class QuoteStreamService {
    private static final Logger log = LoggerFactory.getLogger(QuoteStreamService.class);
    private final DSLContext dsl;
    private final JsonMapper json;
    private final boolean kafkaQuotesEnabled;
    private final int perUserLimit;
    private final int totalLimit;
    private final long flushMillis;
    private final Map<Long, Connection> connections = new ConcurrentHashMap<>();
    private final AtomicLong sequence = new AtomicLong();
    private final ScheduledExecutorService scheduler = Executors.newSingleThreadScheduledExecutor(
            Thread.ofPlatform().name("quote-stream-flush").daemon().factory());
    private final ExecutorService writers = Executors.newVirtualThreadPerTaskExecutor();
    private final AtomicBoolean readingDatabase = new AtomicBoolean();
    private volatile long lastDatabaseRead;

    public QuoteStreamService(DSLContext dsl, JsonMapper json,
            @Value("${app.messaging.kafka.enabled:false}") boolean kafkaEnabled,
            @Value("${app.messaging.kafka.consumer-enabled:true}") boolean consumerEnabled,
            @Value("${app.messaging.kafka.quote-consumer-enabled:true}") boolean quoteConsumerEnabled,
            @Value("${app.marketdata.stream.max-connections-per-user:5}") int perUserLimit,
            @Value("${app.marketdata.stream.max-connections:1000}") int totalLimit,
            @Value("${app.marketdata.stream.flush-ms:250}") long flushMillis) {
        if (perUserLimit < 1 || totalLimit < 1 || flushMillis < 10) {
            throw new IllegalArgumentException("报价流连接上限必须为正，flush-ms 至少为 10");
        }
        this.dsl = dsl;
        this.json = json;
        this.kafkaQuotesEnabled = kafkaEnabled && consumerEnabled && quoteConsumerEnabled;
        this.perUserLimit = perUserLimit;
        this.totalLimit = totalLimit;
        this.flushMillis = flushMillis;
    }

    @PostConstruct
    void start() {
        scheduler.scheduleWithFixedDelay(this::flush, flushMillis, flushMillis, TimeUnit.MILLISECONDS);
    }

    @PreDestroy
    void stop() {
        scheduler.shutdownNow();
        connections.values().forEach(this::close);
        writers.shutdownNow();
    }

    public SseEmitter subscribe(int userId, Instant tokenExpiresAt, Collection<String> symbols) {
        Set<String> requested = new HashSet<>(symbols);
        if (requested.isEmpty() || requested.size() > 50 || requested.stream()
                .anyMatch(symbol -> symbol == null || !symbol.matches("[A-Za-z0-9._:/-]{1,32}"))) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "每条报价流订阅 1～50 个合法股票代码");
        }
        Instant now = Instant.now();
        Instant until = now.plus(Duration.ofMinutes(30));
        if (tokenExpiresAt != null && tokenExpiresAt.isBefore(until)) until = tokenExpiresAt;
        long timeout = Duration.between(now, until).toMillis();
        if (timeout <= 0) throw new ResponseStatusException(HttpStatus.UNAUTHORIZED);
        SseEmitter emitter = newEmitter(timeout);
        Connection connection = new Connection(sequence.incrementAndGet(), userId, Set.copyOf(requested), until, emitter);
        synchronized (connections) {
            long count = connections.values().stream().filter(c -> c.userId == userId).count();
            if (count >= perUserLimit || connections.size() >= totalLimit) {
                throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS, "报价流连接数已达上限");
            }
            connections.put(connection.id, connection);
        }
        emitter.onCompletion(() -> close(connection));
        emitter.onError(error -> close(connection));
        emitter.onTimeout(() -> close(connection));
        try {
            // 注册后取快照，Kafka 同时到达的更新按 (ts,seq) 合并，旧库快照不会覆盖新报价。
            connection.offer(snapshot(requested));
            connection.ready = true;
        } catch (RuntimeException error) {
            close(connection);
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "报价快照暂不可用");
        }
        return emitter;
    }

    SseEmitter newEmitter(long timeout) { return new SseEmitter(timeout); }

    /** 调用方是独立 Kafka 报价消费组，只处理内存，不等待任何浏览器。 */
    public void publish(List<Tick> ticks) {
        if (connections.isEmpty()) return;
        Map<String, QuoteUpdate> latest = new HashMap<>();
        for (Tick tick : ticks) {
            QuoteUpdate quote = QuoteUpdate.of(tick);
            latest.merge(tick.symbol(), quote, (old, next) -> next.newerThan(old) ? next : old);
        }
        connections.values().forEach(connection -> connection.offer(latest.values()));
    }

    List<QuoteUpdate> snapshot(Collection<String> symbols) {
        var q = LATEST_QUOTE;
        return dsl.select(q.SYMBOL, q.TS, q.SEQ, q.PRICE, q.SIZE).from(q).where(q.SYMBOL.in(symbols))
                .fetch(row -> new QuoteUpdate(row.value1(), row.value2().toInstant(), row.value3(), row.value4(), row.value5()));
    }

    void flush() {
        long now = System.nanoTime();
        if (!kafkaQuotesEnabled && !connections.isEmpty() && now - lastDatabaseRead >= TimeUnit.SECONDS.toNanos(1)
                && readingDatabase.compareAndSet(false, true)) {
            try {
                // 慢查询不能占住心跳/到期检查；单飞，并从查询结束（含失败）起冷却一秒。
                writers.execute(this::refreshDatabase);
            } catch (RejectedExecutionException error) {
                readingDatabase.set(false);
            }
        }
        for (Connection connection : connections.values()) {
            if (!Instant.now().isBefore(connection.until)) {
                close(connection);
            } else if (connection.ready && connection.writing.compareAndSet(false, true)) {
                try { writers.execute(() -> write(connection)); }
                catch (RejectedExecutionException error) { close(connection); }
            }
        }
    }

    private void refreshDatabase() {
        try {
            Set<String> symbols = new HashSet<>();
            connections.values().forEach(connection -> symbols.addAll(connection.symbols));
            List<QuoteUpdate> snapshot = snapshot(symbols);
            connections.values().forEach(connection -> connection.offer(snapshot));
        } catch (RuntimeException error) {
            log.warn("报价流数据库刷新失败，一秒后重试：{}", error.toString());
        } finally {
            lastDatabaseRead = System.nanoTime();
            readingDatabase.set(false);
        }
    }

    private void write(Connection connection) {
        try {
            if (connection.closed) return;
            List<QuoteUpdate> batch = connection.take();
            if (!batch.isEmpty()) {
                connection.emitter.send(SseEmitter.event().name("quotes").data(json.writeValueAsString(batch)));
                connection.lastWrite = System.nanoTime();
            } else if (System.nanoTime() - connection.lastWrite > TimeUnit.SECONDS.toNanos(20)) {
                connection.emitter.send(SseEmitter.event().comment(" ping"));
                connection.lastWrite = System.nanoTime();
            }
        } catch (Exception error) {
            close(connection);
        } finally {
            connection.writing.set(false);
        }
    }

    private void close(Connection connection) {
        connection.closed = true;
        if (connections.remove(connection.id, connection)) {
            try { connection.emitter.complete(); } catch (RuntimeException ignored) { }
        }
    }

    int connectionCount() { return connections.size(); }

    private static final class Connection {
        final long id;
        final int userId;
        final Set<String> symbols;
        final Instant until;
        final SseEmitter emitter;
        final AtomicBoolean writing = new AtomicBoolean();
        final Map<String, QuoteUpdate> latest = new HashMap<>();
        final Map<String, QuoteUpdate> pending = new HashMap<>();
        // 初始查询期间仍合并 Kafka 更新，但不向尚未交给 MVC 的 emitter 缓存帧。
        volatile boolean ready;
        volatile boolean closed;
        volatile long lastWrite;

        Connection(long id, int userId, Set<String> symbols, Instant until, SseEmitter emitter) {
            this.id = id; this.userId = userId; this.symbols = symbols; this.until = until; this.emitter = emitter;
            lastWrite = System.nanoTime() - TimeUnit.SECONDS.toNanos(21);
        }

        synchronized void offer(Collection<QuoteUpdate> quotes) {
            if (closed) return;
            for (QuoteUpdate quote : quotes) {
                if (symbols.contains(quote.symbol()) && quote.newerThan(latest.get(quote.symbol()))) {
                    latest.put(quote.symbol(), quote);
                    pending.put(quote.symbol(), quote);
                }
            }
        }

        synchronized List<QuoteUpdate> take() {
            List<QuoteUpdate> batch = List.copyOf(pending.values());
            pending.clear();
            return batch;
        }
    }
}
