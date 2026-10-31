package com.xinwei.kurumistock.marketdata;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.io.IOException;
import java.io.OutputStream;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.zip.GZIPOutputStream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class TickFileReaderTest {

    @TempDir
    Path dir;

    @Test
    void readsPlainAndGzip() throws IOException {
        String content = """
                ts,symbol,seq,price,size,side
                2026-10-27T13:30:00.000123Z,AAPL,1,227.5,100,B

                2026-10-27T13:30:00.000123Z,MSFT,2,415.12345678,0.5,
                """;
        Path plain = Files.writeString(dir.resolve("ticks.csv"), content);
        Path gz = dir.resolve("ticks.csv.gz");
        try (OutputStream out = new GZIPOutputStream(Files.newOutputStream(gz))) {
            out.write(content.getBytes(StandardCharsets.UTF_8));
        }

        for (Path file : List.of(plain, gz)) {
            List<Tick> ticks = readAll(file);
            assertThat(ticks).containsExactly(
                    new Tick("AAPL", Instant.parse("2026-10-27T13:30:00.000123Z"), 1, new BigDecimal("227.5"), new BigDecimal("100"), "B"),
                    new Tick("MSFT", Instant.parse("2026-10-27T13:30:00.000123Z"), 2, new BigDecimal("415.12345678"), new BigDecimal("0.5"), null));
        }
    }

    @Test
    void rejectsWrongHeader() throws IOException {
        Path file = Files.writeString(dir.resolve("bad.csv"), "time,symbol,price\n");
        assertThatThrownBy(() -> TickFileReader.open(file))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("bad.csv:1").hasMessageContaining(TickFileReader.HEADER);
    }

    @Test
    void rejectsOutOfOrderTimestampsWithLineNumber() throws IOException {
        Path file = Files.writeString(dir.resolve("order.csv"), """
                ts,symbol,seq,price,size,side
                2026-10-27T13:30:01Z,AAPL,1,227.5,100,B
                2026-10-27T13:30:00Z,AAPL,2,227.5,100,S
                """);
        assertThatThrownBy(() -> readAll(file))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("order.csv:3").hasMessageContaining("非递减");
    }

    @Test
    void rejectsInvalidFields() throws IOException {
        assertInvalid("2026-10-27 13:30:00,AAPL,1,227.5,100,B", "ISO-8601");
        assertInvalid("2026-10-27T13:30:00Z,AAPL,x,227.5,100,B", "必须是数字");
        assertInvalid("2026-10-27T13:30:00Z,AAPL,1,0,100,B", "price 必须大于 0");
        assertInvalid("2026-10-27T13:30:00Z,AAPL,1,1.123456789,100,B", "最多 8 位小数");
        assertInvalid("2026-10-27T13:30:00Z,AAPL,1,1234567890123,100,B", "price 整数部分最多 12 位");
        assertInvalid("2026-10-27T13:30:00Z,AAPL,1,227.5,12345678901234567,B", "size 整数部分最多 16 位");
        assertInvalid("2026-10-27T13:30:00Z,AAPL,1,227.5,100,X", "side");
        assertInvalid("2026-10-27T13:30:00Z,AA\"PL,1,227.5,100,B", "symbol");
        assertInvalid("2026-10-27T13:30:00Z,AAPL,1,227.5", "6 列");
    }

    private void assertInvalid(String row, String message) throws IOException {
        Path file = Files.writeString(dir.resolve("invalid.csv"), TickFileReader.HEADER + "\n" + row + "\n");
        assertThatThrownBy(() -> readAll(file))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("invalid.csv:2").hasMessageContaining(message);
    }

    private static List<Tick> readAll(Path file) throws IOException {
        List<Tick> ticks = new ArrayList<>();
        try (TickFileReader reader = TickFileReader.open(file)) {
            reader.forEachRemaining(ticks::add);
        }
        return ticks;
    }
}
