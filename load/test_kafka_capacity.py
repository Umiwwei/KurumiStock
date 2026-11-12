import unittest
from kafka_capacity import summarize


class CapacitySummaryTest(unittest.TestCase):
    def samples(self):
        return [{"phase": "produce", "elapsed_s": second, "writer_lag": 1000 * second,
                 "quote_lag": 0, "ingest_age_p99_s": second / 10} for second in range(60)]

    def test_a_slow_producer_cannot_claim_the_writer_limit(self):
        result = summarize(self.samples(), 10000, 200000, 60)
        self.assertFalse(result["producer_kept_up"])
        self.assertFalse(result["accumulating"])

    def test_sustained_writer_backlog_is_distinguished_from_a_transient_spike(self):
        result = summarize(self.samples(), 10000, 600000, 60)
        self.assertTrue(result["accumulating"])
        self.assertAlmostEqual(result["writer_lag_slope_per_s"], 1000)
        samples = self.samples()
        for row in samples[30:]:
            row["writer_lag"] = 100
        self.assertFalse(summarize(samples, 10000, 600000, 60)["accumulating"])
