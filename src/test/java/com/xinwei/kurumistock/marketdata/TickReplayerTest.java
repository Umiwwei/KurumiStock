package com.xinwei.kurumistock.marketdata;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

class TickReplayerTest {

    static final Instant DATA_START = Instant.parse("2026-10-27T13:30:00Z");
    static final Instant WALL_START = Instant.parse("2026-10-30T08:00:00Z");

    @TempDir
    Path dir;
    Path file;
    FakeClock clock;
    TickReplayer replayer;
    List<Tick> out;

    @BeforeEach
    void setUp() throws IOException {
        // 三笔成交：0s、1s、1.5s
        file = Files.writeString(dir.resolve("ticks.csv"), """
                ts,symbol,seq,price,size,side
                2026-10-27T13:30:00Z,AAPL,1,227.50,100,B
                2026-10-27T13:30:01Z,AAPL,2,227.51,200,S
                2026-10-27T13:30:01.500Z,MSFT,3,415.00,10,
                """);
        clock = new FakeClock(WALL_START);
        replayer = new TickReplayer(clock, clock::advance);
        out = new ArrayList<>();
    }

    @Test
    void realTimeShiftsToNowAndKeepsSpacing() throws Exception {
        replayer.replay(file, 1.0, false, out::add, () -> false, new TickReplayer.Progress());

        assertThat(out).extracting(Tick::ts).containsExactly(
                WALL_START, WALL_START.plusSeconds(1), WALL_START.plusMillis(1500));
        assertThat(out).extracting(Tick::seq).containsExactly(1L, 2L, 3L);
        assertThat(clock.instant()).isEqualTo(WALL_START.plusMillis(1500));
    }

    @Test
    void speedCompressesTime() throws Exception {
        replayer.replay(file, 2.0, false, out::add, () -> false, new TickReplayer.Progress());

        assertThat(out).extracting(Tick::ts).containsExactly(
                WALL_START, WALL_START.plusMillis(500), WALL_START.plusMillis(750));
    }

    @Test
    void speedZeroKeepsOriginalTimestampsWithoutWaiting() throws Exception {
        replayer.replay(file, 0, false, out::add, () -> false, new TickReplayer.Progress());

        assertThat(out).extracting(Tick::ts).containsExactly(
                DATA_START, DATA_START.plusSeconds(1), DATA_START.plusMillis(1500));
        assertThat(clock.instant()).isEqualTo(WALL_START);
    }

    @Test
    void loopShiftsEachRoundPastThePrevious() throws Exception {
        TickReplayer.Progress progress = new TickReplayer.Progress();
        replayer.replay(file, 0, true, out::add, () -> out.size() >= 6, progress);

        // 第二轮整体后移「文件时长 1.5s + 1s」
        Instant round2 = DATA_START.plusMillis(2500);
        assertThat(out).extracting(Tick::ts).containsExactly(
                DATA_START, DATA_START.plusSeconds(1), DATA_START.plusMillis(1500),
                round2, round2.plusSeconds(1), round2.plusMillis(1500));
        assertThat(progress.emitted()).isEqualTo(6);
        assertThat(progress.rounds()).isEqualTo(2);
    }

    @Test
    void slowSinkShowsUpAsLag() throws Exception {
        TickReplayer.Progress progress = new TickReplayer.Progress();
        replayer.replay(file, 1.0, false, tick -> {
            out.add(tick);
            clock.advance(Duration.ofSeconds(2)); // 每笔都要写 2 秒
        }, () -> false, progress);

        // 计划时刻不变（ts 仍按原节奏），但实际落后
        assertThat(out).extracting(Tick::ts).containsExactly(
                WALL_START, WALL_START.plusSeconds(1), WALL_START.plusMillis(1500));
        assertThat(progress.lag()).isEqualTo(Duration.ofMillis(4500));
    }

    @Test
    void stopEndsReplay() throws Exception {
        replayer.replay(file, 1.0, true, out::add, () -> out.size() >= 2, new TickReplayer.Progress());
        assertThat(out).hasSize(2);
    }

    static final class FakeClock extends Clock {
        private Instant now;

        FakeClock(Instant now) {
            this.now = now;
        }

        void advance(Duration d) {
            now = now.plus(d);
        }

        @Override
        public Instant instant() {
            return now;
        }

        @Override
        public ZoneId getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return this;
        }
    }
}
