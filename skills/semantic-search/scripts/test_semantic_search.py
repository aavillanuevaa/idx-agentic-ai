#!/usr/bin/env python3
"""Week 6 tests. Uses the offline stand-in embedder and a temporary index
folder, so they never call Gemini or touch your real index.

Run (venv python, from the idx folder):
    venv\\Scripts\\python.exe skills\\semantic-search\\scripts\\test_semantic_search.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TMP = tempfile.mkdtemp()
os.environ["IDX_FAKE_EMBEDDINGS"] = "1"
os.environ["IDX_EMBED_DIR"] = TMP

import numpy as np  # noqa: E402

import embeddings as emb  # noqa: E402

try:
    emb.load_env()
    from db import query
    query("SELECT 1 AS ok")
    DB_OK = True
except Exception:
    DB_OK = False


class TestEmbeddingHelpers(unittest.TestCase):
    def test_listing_text_has_key_facts(self):
        t = emb.build_listing_text({
            "L_Type_": "SingleFamilyResidence", "L_City": "Pasadena", "L_Keyword2": 3,
            "LM_Dec_3": 2.0, "LM_Int2_3": 1650, "YearBuilt": 1922, "L_SystemPrice": 1350000,
            "ArchitecturalStyle": "Craftsman", "View": "Mountains", "PoolPrivateYN": "1",
            "L_Remarks": "Original   woodwork\nand a deep porch.",
        })
        for piece in ("Pasadena", "3 beds", "1,650 sq ft", "Built 1922", "$1,350,000",
                      "Style: Craftsman", "View: Mountains", "Private pool", "Original woodwork and a deep porch."):
            self.assertIn(piece, t)

    def test_listing_text_skips_none_view_and_truncates(self):
        t = emb.build_listing_text({"View": "None", "L_Remarks": "x" * 10000})
        self.assertNotIn("View:", t)
        self.assertLessEqual(len(t), emb.MAX_TEXT_CHARS)

    def test_vectors_are_unit_length(self):
        v = emb.embed_texts(["a quiet craftsman bungalow", "modern ocean view condo"])
        np.testing.assert_allclose(np.linalg.norm(v, axis=1), 1.0, rtol=1e-5)

    def test_similar_text_scores_higher(self):
        q = emb.embed_query("craftsman bungalow with porch")
        docs = emb.embed_texts(["charming craftsman bungalow with big porch",
                                "luxury high rise condo with gym"])
        self.assertGreater(docs[0] @ q, docs[1] @ q)

    def test_index_round_trip(self):
        v = emb.embed_texts(["one", "two words"])
        emb.save_index(v, {"model": "fake-offline", "dims": v.shape[1], "ids": ["A", "B"], "hashes": ["h1", "h2"]})
        v2, meta = emb.load_index()
        self.assertEqual(meta["ids"], ["A", "B"])
        np.testing.assert_allclose(v, v2)


@unittest.skipUnless(DB_OK, "MySQL not reachable")
class TestEndToEnd(unittest.TestCase):
    """Builds a small fake index for Pasadena, then searches it."""

    @classmethod
    def setUpClass(cls):
        for f in Path(TMP).glob("*"):
            f.unlink()
        cls.run_script("build_index.py", "--cities", "Pasadena", "--pause", "0", "--rebuild")

    @staticmethod
    def run_script(name, *args):
        r = subprocess.run([sys.executable, str(HERE / name), *args],
                           capture_output=True, text=True, env=os.environ.copy())
        if r.returncode != 0:
            raise AssertionError(r.stderr or r.stdout)
        return r.stdout

    def search(self, text, *extra):
        return json.loads(self.run_script("semantic_search.py", text, "--session", "unittest", *extra))

    def test_semantic_results_respect_hard_filters(self):
        d = self.search("charming craftsman with character in Pasadena under 1.5M")
        self.assertEqual(d["mode"], "semantic")
        self.assertTrue(1 <= len(d["results"]) <= 5)
        for r in d["results"]:
            self.assertEqual(r["L_City"], "Pasadena")
            self.assertLessEqual(r["price"], 1_500_000)
        sims = [r["similarity"] for r in d["results"]]
        self.assertEqual(sims, sorted(sims, reverse=True))

    def test_unindexed_city_falls_back_to_keyword(self):
        d = self.search("single story ranch with a big yard in Riverside")
        self.assertEqual(d["mode"], "keyword")
        self.assertIn("fallbackReason", d)

    def test_resume_skips_already_embedded(self):
        out = self.run_script("build_index.py", "--cities", "Pasadena", "--dry-run")
        self.assertIn("to embed now: 0", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
