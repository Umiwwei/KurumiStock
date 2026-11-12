package com.xinwei.kurumistock.security;

import org.junit.jupiter.api.Test;
import java.time.Duration;
import java.util.concurrent.atomic.AtomicLong;
import static org.assertj.core.api.Assertions.assertThat;

class DelegationIssuanceLimiterTest {
    @Test
    void limitsByUserAndExpiresWithoutExtendingTheWindowOnRejection() {
        var clock = new AtomicLong();
        var limiter = new DelegationIssuanceLimiter(clock::get);
        for (int i = 0; i < 30; i++) assertThat(limiter.allow("alice")).isTrue();
        assertThat(limiter.allow("alice")).isFalse();
        assertThat(limiter.allow("bob")).isTrue();
        clock.set(Duration.ofMinutes(1).toNanos());
        assertThat(limiter.allow("alice")).isTrue();
    }
}
