# /// script
# requires-python = ">=3.12"
# dependencies = ["confluent-kafka==2.16.1", "psycopg[binary]==3.3.9"]
# ///
"""Paced Kafka ingestion experiment; only use an isolated broker/database.

LOAD_DB_URL=postgresql://... uv run load/kafka_capacity.py --bootstrap-server ... --out report.json
No model calls. Leaves CAP.* rows for inspection; never truncates business tables.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import statistics
import subprocess
import threading
import time
from datetime import UTC, datetime


def slope(points: list[tuple[float, float]]) -> float:
    if len(points) < 2:
        return 0.0
    xbar = statistics.mean(x for x, _ in points)
    ybar = statistics.mean(y for _, y in points)
    denominator = sum((x - xbar) ** 2 for x, _ in points)
    return sum((x - xbar) * (y - ybar) for x, y in points) / denominator if denominator else 0.0


def summarize(samples: list[dict], target: int, acked: int, duration: float) -> dict:
    active = [row for row in samples if row["phase"] == "produce"]
    tail = active[len(active) // 2:]
    trend = slope([(row["elapsed_s"], row["writer_lag"]) for row in tail])
    rate = acked / duration
    last_lag = active[-1]["writer_lag"] if active else None
    return {
        "target_per_s": target, "acked": acked, "produce_seconds": duration,
        "actual_per_s": rate, "producer_kept_up": rate >= target * 0.95,
        "writer_lag_slope_per_s": trend, "writer_lag_at_stop": last_lag,
        "quote_lag_at_stop": active[-1]["quote_lag"] if active else None,
        "ingest_age_p99_max_s": max((row["ingest_age_p99_s"] or 0 for row in active), default=0),
        "accumulating": bool(rate >= target * 0.95 and last_lag is not None
                             and last_lag > target * 2 and trend > max(100, rate * 0.03)),
    }


def run_stage(args, stage: int, rate: int) -> dict:
    import psycopg
    from confluent_kafka import Consumer, Producer, TopicPartition

    prefix = f"CAP.{args.run_id}.{stage}."
    partitions = None
    producer = Producer({"bootstrap.servers": args.bootstrap_server, "acks": "all",
                         "linger.ms": 5, "batch.size": 131072, "compression.type": "lz4",
                         "queue.buffering.max.messages": 100000, "delivery.timeout.ms": 30000})
    metadata = producer.list_topics(args.topic, timeout=10)
    topic = metadata.topics[args.topic]
    if topic.error:
        raise RuntimeError(str(topic.error))
    partitions = [TopicPartition(args.topic, number) for number in topic.partitions]
    probes = [Consumer({"bootstrap.servers": args.bootstrap_server, "group.id": group,
                        "enable.auto.commit": False}) for group in (args.writer_group, args.quote_group)]
    stop = threading.Event()
    samples, sampling_errors, delivery_errors = [], [], []
    acked = 0
    started = time.monotonic()
    producing = True

    def delivered(error, _message):
        nonlocal acked
        if error:
            delivery_errors.append(str(error))
        else:
            acked += 1

    def sample():
        try:
            with psycopg.connect(os.environ["LOAD_DB_URL"], autocommit=True) as connection:
                while not stop.is_set():
                    high = sum(probes[0].get_watermark_offsets(part, timeout=5)[1] for part in partitions)
                    positions = [sum(max(0, part.offset) for part in probe.committed(partitions, timeout=5))
                                 for probe in probes]
                    age = connection.execute("SELECT percentile_cont(0.99) WITHIN GROUP "
                            "(ORDER BY extract(epoch FROM (update_time-ts))) FROM biz.latest_quote "
                            "WHERE symbol LIKE %s", (prefix + "%",)).fetchone()[0]
                    samples.append({"elapsed_s": time.monotonic() - started,
                                    "phase": "produce" if producing else "drain",
                                    "writer_lag": max(0, high - positions[0]),
                                    "quote_lag": max(0, high - positions[1]),
                                    "ingest_age_p99_s": float(age) if age is not None else None})
                    stop.wait(1)
        except Exception as error:
            sampling_errors.append(str(error))

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    sent = 0
    quantum = max(1, rate // 100)
    try:
        while time.monotonic() - started < args.seconds:
            stamp = datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
            for _ in range(quantum):
                symbol = f"{prefix}{sent % args.symbols:03}"
                payload = (f'{{"symbol":"{symbol}","ts":"{stamp}","seq":{sent},'
                           '"price":"10.01","size":"1","side":"B"}')
                while True:
                    try:
                        producer.produce(args.topic, key=symbol, value=payload, on_delivery=delivered)
                        break
                    except BufferError:
                        producer.poll(0.01)
                sent += 1
            producer.poll(0)
            if delivery_errors or sampling_errors:
                raise RuntimeError(str(delivery_errors or sampling_errors))
            wait = started + sent / rate - time.monotonic()
            if wait > 0:
                time.sleep(wait)
        outstanding = producer.flush(30)
        duration = time.monotonic() - started
        producing = False
        if outstanding or delivery_errors or acked != sent:
            raise RuntimeError(f"delivery incomplete: sent={sent}, acked={acked}, pending={outstanding}")
        deadline = time.monotonic() + args.drain_timeout
        while time.monotonic() < deadline:
            if sampling_errors:
                raise RuntimeError(str(sampling_errors))
            if samples and samples[-1]["phase"] == "drain" and samples[-1]["writer_lag"] == 0 and samples[-1]["quote_lag"] == 0:
                break
            time.sleep(0.2)
        else:
            raise RuntimeError("consumer backlog did not drain before timeout")
        with psycopg.connect(os.environ["LOAD_DB_URL"], autocommit=True) as connection:
            rows = connection.execute("SELECT count(*) FROM biz.market_tick WHERE symbol LIKE %s",
                                      (prefix + "%",)).fetchone()[0]
            bars = {table: int(connection.execute(f"SELECT coalesce(sum(trade_count),0) FROM biz.{table} "
                    "WHERE symbol LIKE %s", (prefix + "%",)).fetchone()[0])
                    for table in ("market_bar_1m", "market_bar_1d")}
        if rows != sent or any(count != sent for count in bars.values()):
            raise RuntimeError(f"ledger mismatch: sent={sent}, ticks={rows}, bars={bars}")
        return {**summarize(samples, rate, acked, duration), "symbol_prefix": prefix,
                "verified_ticks": rows, "verified_bar_counts": bars,
                "drain_seconds": time.monotonic() - started - duration, "samples": samples}
    finally:
        producing = False
        stop.set()
        sampler.join(15)
        for probe in probes:
            probe.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bootstrap-server", required=True)
    parser.add_argument("--topic", default="market.tick.v1")
    parser.add_argument("--writer-group", default="kurumi-market-writer")
    parser.add_argument("--quote-group", default="kurumi-market-quotes")
    parser.add_argument("--rates", default="5000,15000,30000,60000")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--symbols", type=int, default=500)
    parser.add_argument("--drain-timeout", type=int, default=180)
    parser.add_argument("--run-id", default=datetime.now(UTC).strftime("%H%M%S"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rates = [int(rate) for rate in args.rates.split(",")]
    if args.seconds < 1 or args.symbols < 1 or any(rate < 1 for rate in rates):
        parser.error("duration, symbols, and rates must be positive")
    if not args.run_id.isalnum() or len(args.run_id) > 10:
        parser.error("run-id must be <=10 alphanumeric characters")
    if not os.environ.get("LOAD_DB_URL"):
        parser.error("set LOAD_DB_URL for an isolated database")
    report = {"revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
              "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "versions": {name: importlib.metadata.version(name) for name in ("confluent-kafka", "psycopg")},
              "seconds_per_stage": args.seconds, "symbols_per_stage": args.symbols,
              "started_at": datetime.now(UTC).isoformat(), "stages": []}
    try:
        for stage, rate in enumerate(rates):
            result = run_stage(args, stage, rate)
            report["stages"].append(result)
            args.out.write_text(json.dumps(report, indent=2, default=int) + "\n")
            print(json.dumps({key: value for key, value in result.items() if key != "samples"}), flush=True)
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        args.out.write_text(json.dumps(report, indent=2, default=int) + "\n")


if __name__ == "__main__":
    main()
