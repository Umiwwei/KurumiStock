package com.xinwei.kurumistock.marketdata;

import java.io.IOException;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.function.BooleanSupplier;

/**
 * 按原始时间间隔重放逐笔文件。
 * <ul>
 *   <li>speed &gt; 0：第一笔成交对齐到开始回放的时刻，之后按 {@code 原始间隔 / speed} 播放，
 *       输出的 ts 也换成计划播放时刻，看起来就像实时行情（倍速时频率也同比放大）。</li>
 *   <li>speed = 0：不等待，保留原始 ts，用来导入历史数据或测吞吐。</li>
 *   <li>loop：播完从头再来，每一轮的时间整体后移「文件时长 + 1 秒」，保证 ts 递增、主键不冲突。</li>
 * </ul>
 * 下游变慢时 {@link TickSink#accept} 会阻塞，回放随之落后于计划，落后多少见 {@link Progress#lag()}。
 */
public final class TickReplayer {

    static final Duration ROUND_GAP = Duration.ofSeconds(1);
    private static final Duration MAX_SLEEP = Duration.ofMillis(500);
    private static final Duration MIN_SLEEP = Duration.ofMillis(1);

    @FunctionalInterface
    public interface TickSink {
        void accept(Tick tick) throws InterruptedException;
    }

    @FunctionalInterface
    public interface Sleeper {
        void sleep(Duration duration) throws InterruptedException;
    }

    /** 回放进度，可以在其他线程读取。 */
    public static final class Progress {
        private volatile long emitted;
        private volatile int rounds;
        private volatile Duration lag = Duration.ZERO;

        public long emitted() {
            return emitted;
        }

        /** 已经完整播完的轮数。 */
        public int rounds() {
            return rounds;
        }

        /** 最近一笔成交比计划时刻晚了多久；speed = 0 时恒为 0。 */
        public Duration lag() {
            return lag;
        }
    }

    private final Clock clock;
    private final Sleeper sleeper;

    public TickReplayer(Clock clock, Sleeper sleeper) {
        this.clock = clock;
        this.sleeper = sleeper;
    }

    public static TickReplayer systemDefault() {
        return new TickReplayer(Clock.systemUTC(), d -> Thread.sleep(d));
    }

    /** 回放到文件结束（loop 时直到 stop 返回 true），进度写进 progress，其他线程可以随时读取。 */
    public void replay(Path file, double speed, boolean loop, TickSink sink, BooleanSupplier stop, Progress progress)
            throws IOException, InterruptedException {
        if (!(speed >= 0) || Double.isInfinite(speed)) {
            throw new IllegalArgumentException("speed 必须是非负有限数：" + speed);
        }
        Instant wallStart = null;   // 第一笔成交对应的墙上时刻
        Instant dataStart = null;   // 文件里第一笔成交的原始时间
        Duration roundOffset = Duration.ZERO;
        do {
            Instant first = null;
            Instant last = null;
            try (TickFileReader reader = TickFileReader.open(file)) {
                while (reader.hasNext()) {
                    if (stop.getAsBoolean()) {
                        return;
                    }
                    Tick tick = reader.next();
                    if (first == null) {
                        first = tick.ts();
                    }
                    last = tick.ts();
                    if (dataStart == null) {
                        dataStart = tick.ts();
                        wallStart = clock.instant();
                    }
                    Duration dataOffset = Duration.between(dataStart, tick.ts()).plus(roundOffset);
                    if (speed == 0) {
                        sink.accept(tick.shiftedBy(roundOffset));
                    } else {
                        Instant due = wallStart.plusNanos((long) (dataOffset.toNanos() / speed));
                        if (!waitUntil(due, stop)) {
                            return;
                        }
                        sink.accept(tick.withTs(due));
                        progress.lag = positive(Duration.between(due, clock.instant()));
                    }
                    progress.emitted++;
                }
            }
            if (first == null) {
                return; // 空文件
            }
            progress.rounds++;
            roundOffset = roundOffset.plus(Duration.between(first, last)).plus(ROUND_GAP);
        } while (loop && !stop.getAsBoolean());
    }

    /** 等到 due；中途 stop 返回 false。 */
    private boolean waitUntil(Instant due, BooleanSupplier stop) throws InterruptedException {
        while (true) {
            Duration remaining = Duration.between(clock.instant(), due);
            if (remaining.compareTo(MIN_SLEEP) < 0) {
                return true;
            }
            if (stop.getAsBoolean()) {
                return false;
            }
            sleeper.sleep(remaining.compareTo(MAX_SLEEP) > 0 ? MAX_SLEEP : remaining);
        }
    }

    private static Duration positive(Duration d) {
        return d.isNegative() ? Duration.ZERO : d;
    }
}
