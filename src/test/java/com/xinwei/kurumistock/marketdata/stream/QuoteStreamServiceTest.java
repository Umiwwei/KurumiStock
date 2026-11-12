package com.xinwei.kurumistock.marketdata.stream;

import com.xinwei.kurumistock.marketdata.Tick;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import tools.jackson.databind.json.JsonMapper;

import java.io.IOException;
import java.math.BigDecimal;
import java.time.Instant;
import java.util.Collection;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.stream.IntStream;

import static org.assertj.core.api.Assertions.*;

class QuoteStreamServiceTest {
    final LinkedBlockingQueue<String> frames = new LinkedBlockingQueue<>();
    final CountDownLatch entered = new CountDownLatch(1);
    final CountDownLatch release = new CountDownLatch(1);
    volatile boolean blocked;
    volatile boolean blockSnapshot;
    final QuoteStreamService stream = new QuoteStreamService(null, JsonMapper.builder().build(), true, true, true, 2, 3, 20) {
        @Override List<QuoteUpdate> snapshot(Collection<String> symbols) {
            if (blockSnapshot) {
                entered.countDown();
                try { release.await(); } catch (InterruptedException error) { throw new IllegalStateException(error); }
            }
            return List.of();
        }
        @Override SseEmitter newEmitter(long timeout) {
            return new SseEmitter(timeout) {
                @Override public void send(SseEventBuilder builder) throws IOException {
                    if (blocked) {
                        entered.countDown();
                        try { release.await(); } catch (InterruptedException error) { throw new IOException(error); }
                    }
                    String text = builder.build().stream().map(part -> part.getData().toString())
                            .reduce("", String::concat);
                    frames.add(text);
                }
            };
        }
    };

    @AfterEach void close() { release.countDown(); stream.stop(); }

    @Test
    void coalescesNewestSubscribedQuoteAndIgnoresOlderOrOtherSymbols() throws Exception {
        stream.subscribe(1, Instant.now().plusSeconds(30), List.of("AAA"));
        stream.publish(List.of(tick("AAA", 2), tick("BBB", 9), tick("AAA", 1)));
        stream.flush();
        assertThat(frames.poll(2, TimeUnit.SECONDS)).contains("\"symbol\":\"AAA\"", "\"seq\":\"2\"")
                .doesNotContain("BBB", "\"seq\":\"1\"");
    }

    @Test
    void blockedSocketDoesNotBlockKafkaBufferUpdates() throws Exception {
        stream.subscribe(1, Instant.now().plusSeconds(30), List.of("AAA"));
        blocked = true;
        stream.publish(List.of(tick("AAA", 1)));
        stream.flush();
        assertThat(entered.await(2, TimeUnit.SECONDS)).isTrue();
        List<Tick> batch = IntStream.range(2, 10002).mapToObj(i -> tick("AAA", i)).toList();
        var executor = Executors.newSingleThreadExecutor();
        try { executor.submit(() -> stream.publish(batch)).get(1, TimeUnit.SECONDS); }
        finally { executor.shutdownNow(); }
        blocked = false;
        release.countDown();
        stream.start();
        assertThat(frames.poll(2, TimeUnit.SECONDS)).contains("\"seq\":\"1\"");
        stream.flush();
        assertThat(frames.poll(2, TimeUnit.SECONDS)).contains("\"seq\":\"10001\"");
    }

    @Test
    void blockedInitialSnapshotKeepsUpdatesInBoundedBufferUntilControllerCanReturn() throws Exception {
        blockSnapshot = true;
        var executor = Executors.newSingleThreadExecutor();
        try {
            var subscription = executor.submit(() -> stream.subscribe(1, Instant.now().plusSeconds(30), List.of("AAA")));
            assertThat(entered.await(2, TimeUnit.SECONDS)).isTrue();
            stream.publish(IntStream.range(1, 10001).mapToObj(i -> tick("AAA", i)).toList());
            stream.flush();
            assertThat(frames.poll(100, TimeUnit.MILLISECONDS)).isNull();
            release.countDown();
            subscription.get(2, TimeUnit.SECONDS);
            stream.flush();
            assertThat(frames.poll(2, TimeUnit.SECONDS)).contains("\"seq\":\"10000\"");
        } finally { executor.shutdownNow(); }
    }

    @Test
    void subscriptionBoundsAndTokenExpiryAreEnforced() throws Exception {
        assertThatThrownBy(() -> stream.subscribe(1, Instant.now().minusSeconds(1), List.of("AAA")))
                .hasMessageContaining("401");
        assertThatThrownBy(() -> stream.subscribe(1, null, List.of("bad!"))).hasMessageContaining("400");
        stream.subscribe(1, Instant.now().plusMillis(50), List.of("AAA"));
        stream.subscribe(1, null, List.of("AAA"));
        assertThatThrownBy(() -> stream.subscribe(1, null, List.of("AAA"))).hasMessageContaining("429");
        stream.subscribe(2, null, List.of("AAA"));
        assertThatThrownBy(() -> stream.subscribe(3, null, List.of("AAA"))).hasMessageContaining("429");
        Thread.sleep(75);
        stream.flush();
        assertThat(stream.connectionCount()).isEqualTo(2);
    }

    @Test
    void slowDatabaseRefreshIsSingleFlightDoesNotBlockExpiryAndCoolsDownAfterFailure() throws Exception {
        var reads = new AtomicInteger();
        var queryEntered = new CountDownLatch(1);
        var queryRelease = new CountDownLatch(1);
        var queryFinished = new CountDownLatch(1);
        var fallback = new QuoteStreamService(null, JsonMapper.builder().build(), false, true, true, 2, 3, 20) {
            @Override List<QuoteUpdate> snapshot(Collection<String> symbols) {
                if (reads.incrementAndGet() <= 2) return List.of(); // 两条连接的初始快照。
                queryEntered.countDown();
                try { queryRelease.await(); }
                catch (InterruptedException error) { Thread.currentThread().interrupt(); }
                finally { queryFinished.countDown(); }
                throw new IllegalStateException("模拟慢查询失败");
            }
        };
        try {
            fallback.subscribe(1, Instant.now().plusMillis(100), List.of("AAA"));
            fallback.subscribe(2, Instant.now().plusSeconds(30), List.of("AAA"));
            fallback.flush();
            assertThat(queryEntered.await(2, TimeUnit.SECONDS)).isTrue();
            Thread.sleep(150);
            fallback.flush();
            assertThat(fallback.connectionCount()).isEqualTo(1);
            assertThat(reads).hasValue(3);
            Thread.sleep(1000); // 查询总时长超过读库间隔，结束后仍须冷却。
            queryRelease.countDown();
            assertThat(queryFinished.await(2, TimeUnit.SECONDS)).isTrue();
            for (int i = 0; i < 5; i++) {
                Thread.sleep(20);
                fallback.flush();
            }
            assertThat(reads).hasValue(3);
        } finally { queryRelease.countDown(); fallback.stop(); }
    }

    private static Tick tick(String symbol, long seq) {
        return new Tick(symbol, Instant.parse("2026-11-13T00:00:00Z"), seq, BigDecimal.TEN, BigDecimal.ONE, "B");
    }
}
