#!/usr/bin/env python3
"""Week 8 tests. The offline tests use fake embeddings + a fake LLM (no API key,
no MySQL) and a throwaway index folder, so they never touch the real index.

    venv\\Scripts\\python.exe skills\\rag\\scripts\\test_rag.py

Set RAG_LIVE=1 to also run the three handbook questions against your REAL index
with real Gemini calls (build the index first).
"""
import os
import shutil
import tempfile
import unittest

LIVE = os.environ.get("RAG_LIVE") == "1"
if not LIVE:
    os.environ["IDX_FAKE_EMBEDDINGS"] = "1"
    os.environ["IDX_FAKE_LLM"] = "1"
    os.environ["IDX_RAG_DIR"] = tempfile.mkdtemp(prefix="rag_test_")

import rag_core as rc                     # noqa: E402  (env must be set first)
import rag_answer                         # noqa: E402
from build_rag_index import city_summary  # noqa: E402

SAMPLE_STATS = {
    "location": "Irvine", "propertyType": "all residential", "soldCount": 1234,
    "coverage": {"from": "2024-11-01", "to": "2025-10-31"},
    "prices": {"medianClosePrice": 1450000, "avgClosePrice": 1600000,
               "medianPricePerSqft": 820, "avgPricePerSqft": 840},
    "speed": {"medianDaysOnMarket": 18, "avgDaysOnMarket": 27.5, "pctSoldWithin14Days": 41.2},
    "negotiation": {"listToClosePct": 99.1, "pctSoldOverAsking": 38.0,
                    "pctSoldUnderAsking": 45.0, "closeVsOriginalListPct": 97.4},
    "inventory": {"activeListings": 410, "avgSalesPerMonth": 102.8, "monthsOfSupply": 4.0},
    "signals": ["Balanced supply (4.0 months of inventory)."],
}


class TestChunking(unittest.TestCase):
    def test_sources_present(self):
        files = {d["file"] for d in rc.load_documents()}
        self.assertTrue({"real_estate_primer.md", "trestle_reso_fields.md",
                         "schema_reference.md"} <= files)

    def test_chunks_have_context_prefix_and_reasonable_size(self):
        chunks = rc.chunk_all(rc.load_documents())
        self.assertGreater(len(chunks), 50)
        for c in chunks:
            self.assertTrue(c["text"].startswith("[" + c["source"]))
            self.assertLess(len(c["text"]), 2 * rc.CHUNK_CHARS)

    def test_field_definitions_never_split(self):
        # Every Trestle field line must appear whole inside some chunk.
        chunks = "\n".join(c["text"] for c in rc.chunk_all(rc.load_documents()))
        line = next(l for l in (rc.STATIC_SOURCES_DIR / "trestle_reso_fields.md").read_text(
            encoding="utf-8").splitlines() if l.startswith("- **CumulativeDaysOnMarket**"))
        self.assertIn(line, chunks)

    def test_tokenizer_splits_identifiers(self):
        toks = rc.tokenize("What columns are in california_sold?")
        self.assertIn("california_sold", toks)
        self.assertIn("sold", toks)
        self.assertNotIn("what", toks)

    def test_query_expansion(self):
        self.assertIn("sale-to-list", rc.expand_query("What is a list-to-close ratio?"))
        self.assertIn("days on market", rc.expand_query("What does DOM mean?"))
        self.assertEqual(rc.expand_query("random question"), "random question")
        self.assertNotIn("days on market", rc.expand_query("random domain"))  # no partial match

    def test_market_summary_text(self):
        text = city_summary(SAMPLE_STATS)
        self.assertIn("## Irvine housing market summary", text)
        self.assertIn("List-to-close ratio", text)
        self.assertIn("99.1%", text)
        self.assertEqual(city_summary({"soldCount": 0}), "")


@unittest.skipIf(LIVE, "offline tests")
class TestPipelineOffline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rc.GENERATED_SOURCES_DIR.mkdir(parents=True, exist_ok=True)
        (rc.GENERATED_SOURCES_DIR / "market_summaries.md").write_text(
            "# Week 5 Market Summaries (california_sold)\n\n" + city_summary(SAMPLE_STATS),
            encoding="utf-8")
        rc.build_index(rc.chunk_all(rc.load_documents()), rebuild=True, log=lambda *_: None)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(rc.RAG_DIR, ignore_errors=True)

    def top(self, q, k=5):
        vectors, meta = rc.load_index()
        return rc.retrieve(q, vectors, meta, top_k=k)

    def test_q1_dom(self):
        hits = self.top("What does DOM mean?")
        self.assertTrue(any("Days on Market (DOM)" in h["section"] for h in hits[:3]), hits)

    def test_q2_california_sold_columns(self):
        hits = self.top("What columns are in california_sold?")
        self.assertTrue(any(h["section"] == "california_sold — list of columns" for h in hits[:3]))

    def test_q3_list_to_close(self):
        hits = self.top("What is a list-to-close ratio?")
        texts = " ".join(h["text"] for h in hits)
        self.assertIn("sale-to-list ratio", texts)      # Primer definition found via synonym
        self.assertIn("1.030", texts)                    # ...with its worked example

    def test_market_summary_is_retrievable(self):
        hits = self.top("How fast do homes sell in Irvine?")
        self.assertTrue(any("Irvine" in h["section"] for h in hits))

    def test_trestle_field_lookup(self):
        hits = self.top("What is CumulativeDaysOnMarket?")
        self.assertTrue(any("CumulativeDaysOnMarket" in h["text"] for h in hits[:2]))

    def test_rebuild_reuses_unchanged_vectors(self):
        res = rc.build_index(rc.chunk_all(rc.load_documents()), log=lambda *_: None)
        self.assertEqual(res["embedded"], 0)

    def test_answer_json_shape(self):
        out = rag_answer.run("What does DOM mean?")
        self.assertEqual(out["mode"], "answer")
        self.assertEqual(len(out["sources"]), rc.TOP_K)
        self.assertEqual(out["sources"][0]["n"], 1)
        out = rag_answer.run("What does DOM mean?", retrieve_only=True)
        self.assertEqual(out["mode"], "retrieval_only")
        self.assertIn("passages", out)

    def test_prompt_numbers_passages(self):
        p = rc.build_prompt("q?", [{"source": "S", "section": "X", "text": "hello"}])
        self.assertIn("[1] (source: S — X)", p)
        self.assertIn("Question: q?", p)


@unittest.skipUnless(LIVE, "set RAG_LIVE=1 to run against the real index + Gemini")
class TestLiveDeliverable(unittest.TestCase):
    def check(self, q, must_contain):
        out = rag_answer.run(q)
        print(f"\nQ: {q}\nA: {out.get('answer')}\nsources: "
              f"{[(s['n'], s['source'], s['section']) for s in out.get('sources', [])]}")
        self.assertEqual(out["mode"], "answer", out)
        for word in must_contain:
            self.assertIn(word.lower(), out["answer"].lower())

    def test_dom(self):
        self.check("What does DOM mean?", ["days on market"])

    def test_california_sold_columns(self):
        self.check("What columns are in california_sold?", ["ClosePrice", "CloseDate", "ListingKey"])

    def test_list_to_close(self):
        self.check("What is a list-to-close ratio?", ["list"])

    def test_refuses_out_of_scope(self):
        out = rag_answer.run("Who won the 2022 World Cup?")
        self.assertIn("don't have that", out.get("answer", ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
