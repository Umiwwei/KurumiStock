package com.xinwei.kurumistock.security;

import java.time.Duration;
import java.util.HashMap;
import java.util.Map;
import java.util.function.LongSupplier;

/** 每用户每分钟最多签发 30 次；容量耗尽时拒绝新用户，不淘汰尚有效的额度记录。 */
final class DelegationIssuanceLimiter {
    private static final long WINDOW = Duration.ofMinutes(1).toNanos();
    private static final int CAPACITY = 10_000;
    private record Window(long start, int count) { }
    private final Map<String, Window> windows = new HashMap<>();
    private final LongSupplier clock;
    private final int limit;

    DelegationIssuanceLimiter(LongSupplier clock) { this(clock, 30); }

    DelegationIssuanceLimiter(LongSupplier clock, int limit) {
        if (limit < 1) throw new IllegalArgumentException("委托签发额度必须为正数");
        this.clock = clock;
        this.limit = limit;
    }

    synchronized boolean allow(String user) {
        long now = clock.getAsLong();
        Window window = windows.get(user);
        if (window == null || now - window.start() >= WINDOW) {
            if (window == null && windows.size() >= CAPACITY) {
                windows.values().removeIf(old -> now - old.start() >= WINDOW);
                if (windows.size() >= CAPACITY) return false;
            }
            windows.put(user, new Window(now, 1));
            return true;
        }
        if (window.count() >= limit) return false;
        windows.put(user, new Window(window.start(), window.count() + 1));
        return true;
    }
}
