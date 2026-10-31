package com.xinwei.kurumistock.marketdata;

import java.io.BufferedReader;
import java.io.Closeable;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.UncheckedIOException;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.Iterator;
import java.util.NoSuchElementException;
import java.util.zip.GZIPInputStream;

/**
 * 读取规范化的逐笔文件（格式见 docs/database.md「行情（tick）」）。
 * <p>
 * CSV，第一行是表头 {@code ts,symbol,seq,price,size,side}，文件名以 .gz 结尾时按 gzip 解压。
 * ts 是 ISO-8601 的 UTC 时间（如 {@code 2026-10-27T13:30:00.000123Z}），必须按时间非递减排列。
 * 格式错误时抛 {@link IllegalArgumentException}，消息里带文件名和行号。
 */
public final class TickFileReader implements Iterator<Tick>, Closeable {

    static final String HEADER = "ts,symbol,seq,price,size,side";

    private final String name;
    private final BufferedReader in;
    private long lineNumber = 1;
    private Instant previousTs;
    private Tick next;

    private TickFileReader(String name, BufferedReader in) {
        this.name = name;
        this.in = in;
    }

    public static TickFileReader open(Path file) throws IOException {
        InputStream raw = Files.newInputStream(file);
        try {
            InputStream data = file.getFileName().toString().endsWith(".gz") ? new GZIPInputStream(raw, 1 << 16) : raw;
            BufferedReader in = new BufferedReader(new InputStreamReader(data, StandardCharsets.UTF_8), 1 << 16);
            TickFileReader reader = new TickFileReader(file.getFileName().toString(), in);
            reader.readHeader();
            return reader;
        } catch (IOException | RuntimeException e) {
            raw.close();
            throw e;
        }
    }

    private void readHeader() throws IOException {
        String header = in.readLine();
        if (header != null && header.startsWith("﻿")) {
            header = header.substring(1);
        }
        if (header == null || !header.strip().equals(HEADER)) {
            throw new IllegalArgumentException(name + ":1: 表头必须是 " + HEADER + "，实际是 " + header);
        }
    }

    @Override
    public boolean hasNext() {
        if (next == null) {
            next = readTick();
        }
        return next != null;
    }

    @Override
    public Tick next() {
        if (!hasNext()) {
            throw new NoSuchElementException();
        }
        Tick tick = next;
        next = null;
        return tick;
    }

    private Tick readTick() {
        String line;
        try {
            do {
                line = in.readLine();
                lineNumber++;
            } while (line != null && line.isBlank());
        } catch (IOException e) {
            throw new UncheckedIOException(name + ":" + lineNumber + ": 读取失败", e);
        }
        if (line == null) {
            return null;
        }
        Tick tick = parse(line);
        if (previousTs != null && tick.ts().isBefore(previousTs)) {
            throw error("ts 必须非递减：" + tick.ts() + " 早于上一行的 " + previousTs);
        }
        previousTs = tick.ts();
        return tick;
    }

    private Tick parse(String line) {
        String[] f = line.split(",", -1);
        if (f.length != 6) {
            throw error("应有 6 列，实际 " + f.length + " 列");
        }
        try {
            return new Tick(f[1], Instant.parse(f[0]), Long.parseLong(f[2]),
                    new BigDecimal(f[3]), new BigDecimal(f[4]), f[5].isEmpty() ? null : f[5]);
        } catch (DateTimeParseException e) {
            throw error("ts 不是 ISO-8601 UTC 时间：" + f[0]);
        } catch (NumberFormatException e) {
            throw error("seq、price、size 必须是数字：" + line);
        } catch (IllegalArgumentException e) {
            throw error(e.getMessage());
        }
    }

    private IllegalArgumentException error(String message) {
        return new IllegalArgumentException(name + ":" + lineNumber + ": " + message);
    }

    @Override
    public void close() throws IOException {
        in.close();
    }
}
