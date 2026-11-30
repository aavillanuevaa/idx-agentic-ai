#!/usr/bin/env python3
"""Week 5 tests. Helper tests run anywhere; the database tests are skipped
automatically if MySQL isn't reachable.

Run (venv python, so the DB tests run too):
    venv\\Scripts\\python.exe test_market_stats.py
"""
import unittest

import market_stats as ms

try:
    ms.query("SELECT 1 AS ok")
    DB_OK = True
except Exception:  # no MySQL / no .env -> skip the integration tests
    DB_OK = False


class TestHelpers(unittest.TestCase):
    def test_median_ignores_outlier_unlike_mean(self):
        prices = [800_000, 900_000, 1_000_000, 50_000_000]
        self.assertEqual(ms._median(prices), 950_000)
        self.assertGreater(ms._mean(prices), 10_000_000)

    def test_pct(self):
        self.assertEqual(ms._pct(110, 100), 10.0)
        self.assertIsNone(ms._pct(110, None))

    def test_type_aliases(self):
        self.assertEqual(ms._type_value("condo"), "Condominium")
        self.assertEqual(ms._type_value("Single Family"), "SingleFamilyResidence")
        self.assertIsNone(ms._type_value(None))


@unittest.skipUnless(DB_OK, "MySQL not reachable")
class TestAgainstDatabase(unittest.TestCase):
    def test_window_never_uses_future_dates(self):
        _, end, _, last = ms._data_window(12)
        self.assertLess(end, "2030-01-01")  # junk rows like 2072-06-29 are excluded

    def test_city_summary_shape(self):
        r = ms.location_stats("Irvine", 12, None)
        self.assertGreater(r["soldCount"], 100)
        self.assertGreater(r["prices"]["medianPricePerSqft"], 0)
        self.assertTrue(0 < r["negotiation"]["listToClosePct"] < 150)
        self.assertGreater(r["inventory"]["activeListings"], 0)
        self.assertTrue(r["monthlyTrend"])

    def test_zip_lookup(self):
        r = ms.location_stats("92618", 12, None)
        self.assertEqual(r["locationType"], "zip")
        self.assertGreater(r["soldCount"], 0)

    def test_typo_suggests_city(self):
        r = ms.location_stats("Irvin", 12, None)
        self.assertEqual(r["soldCount"], 0)
        self.assertIn("Irvine", r["didYouMean"])

    def test_leaderboard(self):
        r = ms.top_cities(5, "price_per_sqft", 12, None)
        vals = [row["avg_price_per_sqft"] for row in r["leaderboard"]]
        self.assertEqual(vals, sorted(vals, reverse=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
