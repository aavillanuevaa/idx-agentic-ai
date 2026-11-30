#!/usr/bin/env python3
"""Week 7 tests. Scoring/comp-math tests need nothing; end-to-end tests need
MySQL and use the offline stand-in embedder + a temporary index folder.

Run (venv python, from the idx folder):
    venv\\Scripts\\python.exe skills\\recommendations\\scripts\\test_recommend.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
os.environ["IDX_FAKE_EMBEDDINGS"] = "1"
os.environ["IDX_EMBED_DIR"] = tempfile.mkdtemp()

import recommend as rec  # noqa: E402
import comps  # noqa: E402

try:
    comps.query("SELECT 1 AS ok")
    DB_OK = True
except Exception:
    DB_OK = False

BASE = {"L_SystemPrice": 1_000_000, "L_Keyword2": 3, "L_City": "Pasadena", "LM_Int2_3": 1500}


class TestHandbookScoring(unittest.TestCase):
    def test_identical_structure_gets_all_60(self):
        self.assertEqual(sum(rec.structured_score(BASE, dict(BASE)).values()), 60)

    def test_price_tiers(self):
        for gap, pts in [(49_999, 20), (149_999, 12), (299_999, 5), (300_000, 0)]:
            c = dict(BASE, L_SystemPrice=BASE["L_SystemPrice"] + gap)
            self.assertEqual(rec.structured_score(BASE, c)["price"], pts, gap)

    def test_sqft_tiers(self):
        for gap, pts in [(299, 10), (699, 5), (700, 0)]:
            c = dict(BASE, LM_Int2_3=BASE["LM_Int2_3"] + gap)
            self.assertEqual(rec.structured_score(BASE, c)["sqft"], pts, gap)

    def test_beds_and_city_are_exact_matches(self):
        c = dict(BASE, L_Keyword2=4, L_City="Altadena")
        s = rec.structured_score(BASE, c)
        self.assertEqual((s["beds"], s["city"]), (0, 0))

    def test_semantic_adds_up_to_40(self):
        score, parts = rec.total_score({"price": 20, "beds": 15, "city": 15, "sqft": 10}, 1.0)
        self.assertEqual(score, 100)
        self.assertEqual(parts["semantic"], 40)

    def test_structured_only_rescales_to_100(self):
        score, parts = rec.total_score({"price": 20, "beds": 15, "city": 15, "sqft": 10}, None)
        self.assertEqual(score, 100)
        self.assertNotIn("semantic", parts)

    def test_missing_fields_score_zero_not_crash(self):
        s = rec.structured_score(BASE, {"L_City": "Pasadena"})
        self.assertEqual(s, {"price": 0, "beds": 0, "city": 15, "sqft": 0})


class TestCompLabels(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(comps.delta_label(8.0), "above comps")
        self.assertEqual(comps.delta_label(-8.0), "below comps")
        self.assertEqual(comps.delta_label(3.0), "in line with comps")

    def test_missing_sqft(self):
        self.assertEqual(comps.validate_with_comps("Pasadena", None, 900_000)["status"], "no_data")


@unittest.skipUnless(DB_OK, "MySQL not reachable")
class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script("semantic-search/scripts/build_index.py", "--cities", "Pasadena", "--pause", "0", "--rebuild")
        cls.script("property-search/scripts/search_properties.py",
                "3 bed single family in Pasadena under 1.5M", "--session", "unittest7")

    @staticmethod
    def script(rel, *args):
        r = subprocess.run([sys.executable, str(SKILLS / rel), *args],
                           capture_output=True, text=True, env=os.environ.copy())
        if r.returncode != 0:
            raise AssertionError(r.stderr or r.stdout)
        return r.stdout

    def recommend(self, *args):
        return json.loads(self.script("recommendations/scripts/recommend.py", *args))

    def test_more_like_rank_from_session(self):
        d = self.recommend("more like #2", "--session", "unittest7")
        self.assertEqual(d["status"], "ok")
        self.assertEqual(d["mode"], "hybrid")
        recs = d["recommendations"]
        self.assertTrue(1 <= len(recs) <= 5)
        self.assertNotIn(d["target"]["L_ListingID"], [r["L_ListingID"] for r in recs])
        self.assertEqual([r["score"] for r in recs], sorted((r["score"] for r in recs), reverse=True))
        for r in recs:
            self.assertEqual(r["type"], d["target"]["type"])
            self.assertLessEqual(r["score"], 100)
            self.assertIn(r["priceCheck"]["status"], ("ok", "insufficient_comps", "no_data"))

    def test_comp_window_ignores_future_dates(self):
        start, end = comps.comp_window()
        self.assertLess(end, "2030-01-01")

    def test_unindexed_city_uses_structured_only(self):
        d = self.recommend("--address", "4174 El Dorado", "--top", "3")
        self.assertEqual(d["mode"], "structured_only")
        self.assertTrue(d["notes"])

    def test_bad_rank_asks_for_info(self):
        d = self.recommend("--rank", "99", "--session", "unittest7")
        self.assertEqual(d["status"], "need_info")


if __name__ == "__main__":
    unittest.main(verbosity=2)
