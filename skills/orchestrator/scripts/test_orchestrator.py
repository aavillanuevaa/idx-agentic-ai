#!/usr/bin/env python3
"""Week 9 test suite — routing across all five agents, with mixed-intent handling.

Offline by default: agents are replaced by a fake runner (no MySQL, no Gemini) and the
session store by an in-memory dict, so it runs anywhere in about a second:

    venv\\Scripts\\python.exe skills\\orchestrator\\scripts\\test_orchestrator.py

Set ORCH_LIVE=1 to also run the handbook example end to end against the real skills
(needs MySQL + GEMINI_API_KEY).
"""
import copy
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("ORCH_NO_LLM", "1")      # rules only: deterministic, no network
SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
sys.path.insert(0, str(SCRIPTS_DIR.parents[1] / "email-draft" / "scripts"))

import agents as ag  # noqa: E402
import formatters as fmt  # noqa: E402
from email_draft import build_draft  # noqa: E402
from intent import classify_intent  # noqa: E402
from orchestrate import normalize_session_id, orchestrate, plan  # noqa: E402

LIVE = os.environ.get("ORCH_LIVE") == "1"

# ------------------------------------------------------------------ canned agent output

LISTING = {"L_ListingID": "1188109625", "L_Address": "1115 Cordova Street 123", "L_City": "Pasadena",
           "price": 369900, "beds": 2, "baths": "1.0", "sqft": 881, "type": "Condominium",
           "DaysOnMarket": 16}
CANNED = {
    "propertySearchAgent": {"status": "results", "filters": {"city": "Pasadena", "maxPrice": 1200000},
                            "totalMatches": 171, "showing": "1-1", "results": [LISTING]},
    "semanticSearchAgent": {"mode": "semantic", "filtersApplied": {"city": "Pasadena"},
                            "results": [{**LISTING, "rank": 1, "ArchitecturalStyle": "Craftsman",
                                         "snippet": "Charming craftsman with original character."}]},
    "marketStatsAgent": {"location": "Pasadena", "locationType": "city", "propertyType": "all residential",
                         "soldCount": 565, "coverage": {"from": "2026-03-18", "to": "2026-09-17"},
                         "prices": {"medianClosePrice": 1292385, "medianPricePerSqft": 797},
                         "speed": {"medianDaysOnMarket": 18},
                         "negotiation": {"listToClosePct": 102.9, "pctSoldOverAsking": 53.7},
                         "inventory": {"activeListings": 316, "monthsOfSupply": 3.4},
                         "trendSummary": {"compares": "2026-04 vs 2026-08", "pricePerSqftChangePct": -3.7,
                                          "medianPriceChangePct": 5.1},
                         "signals": ["Balanced supply (3.4 months of inventory)."]},
    "recommendationAgent": {"status": "ok",
                            "target": {"address": "1115 Cordova Street 123", "city": "Pasadena", "price": 369900,
                                       "priceCheck": {"status": "ok", "deltaPct": -20.2, "compPrice": 463509,
                                                      "assessment": "below comps", "compCount": 5}},
                            "recommendations": [{"rank": 1, "address": "877 Francisco Street 623",
                                                 "city": "Los Angeles", "price": 370000, "beds": 0,
                                                 "baths": "1.0", "sqft": 486, "score": 75.0,
                                                 "priceCheck": {"status": "insufficient_comps"}}]},
    "ragAgent": {"mode": "answer", "answer": "**DOM** means *Days on Market* [1]. It measures time listed [1][2].",
                 "sources": [{"n": 1, "source": "Real Estate Data Analyst Primer"},
                             {"n": 2, "source": "Real Estate Data Analyst Primer"},
                             {"n": 3, "source": "Trestle Property Metadata"}]},
}


class FakeRunner:
    """Records every agent call; optional per-agent delay or failure."""

    def __init__(self, delay: float = 0.0, fail: set | None = None):
        self.calls: list[tuple[str, list, str | None]] = []
        self.delay, self.fail = delay, fail or set()
        self.active, self.max_active = 0, 0
        self.lock = threading.Lock()

    def __call__(self, agent, argv, stdin_text=None):
        with self.lock:
            self.calls.append((agent, list(argv), stdin_text))
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if self.delay:
                time.sleep(self.delay)
            if agent in self.fail:
                raise ag.AgentError("simulated failure")
            if agent == "emailDraftAgent":
                if stdin_text:   # content handed over by the orchestrator
                    payload = json.loads(stdin_text)
                    return build_draft(argv[0], payload.get("listings"), payload.get("market"))
                return build_draft(argv[0], [LISTING], None)   # standalone: session's last results
            return copy.deepcopy(CANNED[agent])
        finally:
            with self.lock:
                self.active -= 1

    def agents(self):
        return [c[0] for c in self.calls]


class MemorySessions:
    def __init__(self, initial: dict | None = None):
        self.store = initial or {}

    def load(self, uid):
        return copy.deepcopy(self.store.get(uid, {"filters": {}}))

    def save(self, uid, updates):
        self.store.setdefault(uid, {"filters": {}}).update(updates)


def run(message, runner=None, sessions=None, uid="test-user"):
    runner = runner or FakeRunner()
    sessions = sessions or MemorySessions()
    out = orchestrate(message, uid, runner=runner, load_session=sessions.load, save_session=sessions.save)
    return out, runner, sessions


# ------------------------------------------------------------------ 1. intent classification

class TestIntentClassification(unittest.TestCase):
    CASES = [
        # knowledge (ragAgent) — the three Week 8 handbook questions + more
        ("What does DOM mean?", ["knowledge"]),
        ("What columns are in california_sold?", ["knowledge"]),
        ("What is a list-to-close ratio?", ["knowledge"]),
        ("What is LM_Int2_3?", ["knowledge"]),
        ("What's escrow?", ["knowledge"]),
        ("What's the difference between ListPrice and ClosePrice?", ["knowledge"]),
        ("How is CDOM calculated?", ["knowledge"]),
        # market (marketStatsAgent)
        ("What's the median price in Irvine?", ["market"]),
        ("What is the list-to-close ratio in Irvine?", ["market"]),
        ("Is now a good time to buy in San Diego?", ["market"]),
        ("Is it a good time to sell in Irvine?", ["market"]),
        ("Compare Irvine and Pasadena", ["market"]),
        ("Are prices going up in 92618?", ["market"]),
        ("How fast are homes selling in Irvine?", ["market"]),
        ("Most expensive cities per sq ft", ["market"]),
        ("How much are homes in Pasadena?", ["market"]),
        # search (propertySearchAgent / semanticSearchAgent)
        ("Show me 3 bed homes in Pasadena under 1.5M", ["search"]),
        ("Find me condos in Irvine", ["search"]),
        ("3 bedroom condos in Irvine under $900k", ["search"]),
        ("Show me homes on the market in Irvine", ["search"]),
        ("under 900k", ["search"]),
        ("only ones with a pool", ["search"]),
        ("show me more", ["search"]),
        ("start over", ["search"]),
        ("Find a charming craftsman with character in Pasadena", ["search"]),
        ("quiet modern home with an open kitchen in Irvine", ["search"]),
        # recommend (recommendationAgent)
        ("more like #2", ["recommend"]),
        ("Show me homes similar to the first one", ["recommend"]),
        ("Is #3 a good price?", ["recommend"]),
        ("is it overpriced?", ["recommend"]),
        ("anything like 1098 Bresee Avenue?", ["recommend"]),
        # email (emailDraftAgent)
        ("Email me these listings", ["email"]),
        # mixed
        ("Find me affordable homes in Pasadena and tell me whether prices are rising.", ["search", "market"]),
        ("Show me condos in Irvine and what's the median price there?", ["search", "market"]),
        ("What does HOA mean and find me condos in Irvine with HOA under 500", ["search", "knowledge"]),
        ("Find 3 bed homes in Irvine and email them to me", ["search", "email"]),
        ("Draft an email to bob@example.com with the Irvine market summary", ["market", "email"]),
        ("What does CDOM mean? Also how fast are homes selling in Irvine?", ["market", "knowledge"]),
        # nothing to route
        ("hi", []),
        ("thanks!", []),
    ]

    def test_cases(self):
        for message, expected in self.CASES:
            with self.subTest(message=message):
                self.assertEqual(classify_intent(message)["intents"], expected)

    def test_mixed_label(self):
        r = classify_intent("Find me affordable homes in Pasadena and tell me whether prices are rising.")
        self.assertEqual(r["intent"], "mixed")
        self.assertEqual(classify_intent("What does DOM mean?")["intent"], "knowledge")
        self.assertEqual(classify_intent("hello")["intent"], "unknown")

    def test_semantic_vs_structured(self):
        self.assertEqual(classify_intent("Find a charming craftsman with character in Pasadena")["searchMode"],
                         "semantic")
        self.assertEqual(classify_intent("Show me 3 bed homes in Pasadena under 1.5M")["searchMode"], "structured")

    def test_city_follow_up_uses_context(self):
        self.assertEqual(classify_intent("what about Pasadena?", {"lastIntent": "market"})["intents"], ["market"])
        self.assertEqual(classify_intent("what about Pasadena?", {"lastIntent": "search"})["intents"], ["search"])
        self.assertEqual(classify_intent("what about Pasadena?")["intents"], ["search"])


# ------------------------------------------------------------------ 2. agent parameters

class TestAgentParameters(unittest.TestCase):
    def test_market_locations(self):
        cases = {
            "What's the median price in Irvine?": ["Irvine"],
            "Are prices going up in 92618?": ["92618"],
            "Compare Irvine and Pasadena": ["Irvine", "Pasadena"],
            "Irvine vs Pasadena prices": ["Irvine", "Pasadena"],
            "Is now a good time to buy in San Diego?": ["San Diego"],
            "How's the market in Irvine right now?": ["Irvine"],
            "Average price per sq ft for Pasadena": ["Pasadena"],
            "Send me the Pasadena market summary": ["Pasadena"],
            "How is the Irvine housing market?": ["Irvine"],
            "How's the market looking?": None,
            "Find me affordable homes in Pasadena and tell me whether prices are rising.": ["Pasadena"],
        }
        for msg, expected in cases.items():
            with self.subTest(msg=msg):
                argv, q = ag.market_args(msg, {})
                self.assertEqual(argv, expected)
                self.assertEqual(q is None, expected is not None)

    def test_market_type_and_leaderboard(self):
        self.assertEqual(ag.market_args("median condo price in Irvine", {})[0], ["Irvine", "--type", "condo"])
        self.assertEqual(ag.market_args("Most expensive cities per sq ft", {})[0],
                         ["--top", "10", "--by", "price_per_sqft"])
        self.assertEqual(ag.market_args("top 5 cities with fastest sales", {})[0][:2], ["--top", "5"])

    def test_market_location_from_context_or_question(self):
        self.assertEqual(ag.market_args("are prices rising there?", {"city": "Irvine"})[0], ["Irvine"])
        argv, question = ag.market_args("are prices rising?", {})
        self.assertIsNone(argv)
        self.assertIn("Which city", question)

    def test_recommend_target(self):
        self.assertEqual(ag.recommend_args("more like #2"), ["more like #2"])
        self.assertEqual(ag.recommend_args("anything like 1098 Bresee Avenue?"), ["--address", "1098 Bresee Avenue"])
        self.assertEqual(ag.recommend_args("similar to listing 1188109625"), ["--listing-id", "1188109625"])
        # handbook: recommendationAgent(session.lastResults?.[0])
        self.assertEqual(ag.recommend_args("show me similar homes"), ["--rank", "1"])
        # a bare result number (WhatsApp users often skip the "#")
        self.assertEqual(ag.recommend_args("more like 2"), ["--rank", "2"])
        self.assertEqual(ag.recommend_args("anything similar to the 3rd?"), ["--rank", "3"])
        self.assertEqual(ag.recommend_args("is 4 overpriced?"), ["--rank", "4"])
        # ...but not bedroom counts or prices
        self.assertEqual(ag.recommend_args("more like 3 beds"), ["--rank", "1"])
        self.assertEqual(ag.recommend_args("something like 2 million"), ["--rank", "1"])
        self.assertEqual(ag.recommend_args("similar to 900k"), ["--rank", "1"])


# ------------------------------------------------------------------ 3. routing (single intent)

class TestRouting(unittest.TestCase):
    def test_each_agent_is_reachable(self):
        expected = {
            "Show me 3 bed homes in Pasadena under 1.5M": "propertySearchAgent",
            "Find a charming craftsman with character in Pasadena": "semanticSearchAgent",
            "What's the median price in Pasadena?": "marketStatsAgent",
            "more like #2": "recommendationAgent",
            "What does DOM mean?": "ragAgent",
            "Email me these listings": "emailDraftAgent",
        }
        for msg, agent in expected.items():
            with self.subTest(msg=msg):
                out, runner, _ = run(msg)
                self.assertEqual(runner.agents(), [agent])
                self.assertEqual(out["agents"], [agent])
                self.assertTrue(out["reply"])

    def test_search_passes_message_and_session(self):
        _, runner, _ = run("3 bed homes in Irvine under 1M", uid="15550001111")
        agent, argv, _ = runner.calls[0]
        self.assertEqual(argv[0], "3 bed homes in Irvine under 1M")
        self.assertEqual(argv[argv.index("--session") + 1], "15550001111")
        self.assertNotIn("--no-questions", argv)       # single search may ask a follow-up question

    def test_knowledge_reply_is_whatsapp_formatted(self):
        out, _, _ = run("What does DOM mean?")
        self.assertIn("*DOM*", out["reply"])
        self.assertNotIn("**", out["reply"])
        self.assertNotIn("[1]", out["reply"])
        self.assertIn("_Sources: Real Estate Data Analyst Primer_", out["reply"])
        self.assertNotIn("Trestle", out["reply"])        # passage [3] was not cited

    def test_no_results_hint_is_for_the_user_not_the_agent(self):
        reply = fmt.format_search({
            "status": "results", "results": [], "totalMatches": 0,
            "filters": {"city": "Pasadena", "maxPrice": 400000, "beds": 3},
            "suggestions": ["Ask whether they want a condo, townhouse, or single family home."],
        })
        self.assertIn("No active listings match", reply)
        self.assertIn("_Try a higher budget or fewer bedrooms._", reply)
        self.assertNotIn("Ask whether", reply)

    def test_unknown_gets_fallback_without_calling_agents(self):
        out, runner, _ = run("thanks!")
        self.assertEqual(out["intent"], "unknown")
        self.assertEqual(runner.calls, [])
        self.assertIn("not sure how to help", out["reply"])
        out, _, _ = run("hi")
        self.assertIn("I can", out["reply"])

    def test_market_without_location_asks(self):
        out, runner, _ = run("are prices rising?")
        self.assertEqual(runner.calls, [])
        self.assertIn("Which city", out["reply"])


# ------------------------------------------------------------------ 4. mixed intent

class TestMixedIntent(unittest.TestCase):
    HANDBOOK = "Find me affordable homes in Pasadena and tell me whether prices are rising."

    def test_handbook_example_routes_to_search_and_market(self):
        out, runner, _ = run(self.HANDBOOK)
        self.assertEqual(out["intent"], "mixed")
        self.assertEqual(sorted(runner.agents()), ["marketStatsAgent", "propertySearchAgent"])
        market_call = next(c for c in runner.calls if c[0] == "marketStatsAgent")
        self.assertEqual(market_call[1], ["Pasadena"])
        search_call = next(c for c in runner.calls if c[0] == "propertySearchAgent")
        self.assertIn("--no-questions", search_call[1])   # combined answer shows listings, not a question

    def test_handbook_example_merges_one_reply(self):
        out, _, _ = run(self.HANDBOOK)
        reply = out["reply"]
        self.assertIn("1115 Cordova Street 123", reply)     # listings section
        self.assertIn("Pasadena market", reply)             # market section
        self.assertIn("median price up 5.1%", reply)         # answers "are prices rising"
        self.assertIn(fmt.DIVIDER.strip(), reply)
        self.assertLess(reply.index("1115 Cordova"), reply.index("Pasadena market"))  # asked-for order

    def test_independent_agents_run_in_parallel(self):
        runner = FakeRunner(delay=0.4)
        t0 = time.perf_counter()
        out, runner, _ = run(self.HANDBOOK, runner=runner)
        elapsed = time.perf_counter() - t0
        self.assertEqual(runner.max_active, 2)
        self.assertLess(elapsed, 0.75, "two 0.4s agents should overlap, not run back to back")

    def test_three_way_mixed(self):
        out, runner, _ = run("What does CDOM mean? Also show me condos in Irvine and how fast homes sell there")
        self.assertEqual(sorted(runner.agents()), ["marketStatsAgent", "propertySearchAgent", "ragAgent"])
        rag_call = next(c for c in runner.calls if c[0] == "ragAgent")
        self.assertEqual(rag_call[1], ["What does CDOM mean"])   # only the knowledge clause goes to RAG
        self.assertLess(out["reply"].index("Days on Market"), out["reply"].index("Pasadena market"))

    def test_email_runs_after_search_and_gets_its_listings(self):
        out, runner, _ = run("Find 3 bed homes in Pasadena and email them to me at me@example.com")
        self.assertEqual(runner.agents()[-1], "emailDraftAgent")
        _, _, stdin_text = runner.calls[-1]
        payload = json.loads(stdin_text)
        self.assertEqual(payload["listings"][0]["L_Address"], "1115 Cordova Street 123")
        self.assertIn("Email draft — not sent", out["reply"])
        self.assertIn("me@example.com", out["reply"])

    def test_market_plus_email(self):
        out, runner, _ = run("Draft an email to bob@example.com with the Pasadena market summary")
        self.assertEqual(runner.agents(), ["marketStatsAgent", "emailDraftAgent"])
        self.assertIn("Market report: Pasadena", out["reply"])

    def test_one_failing_agent_does_not_sink_the_reply(self):
        out, _, _ = run(self.HANDBOOK, runner=FakeRunner(fail={"marketStatsAgent"}))
        self.assertIn("1115 Cordova Street 123", out["reply"])
        self.assertIn("couldn't get market stats", out["reply"])
        self.assertIn("error", out["results"]["marketStatsAgent"])

    def test_session_id_is_one_per_phone_number(self):
        for sid in ("+18505434769", "18505434769", "+1 (850) 543-4769", " 1-850-543-4769 "):
            self.assertEqual(normalize_session_id(sid), "18505434769", sid)
        self.assertEqual(normalize_session_id("default"), "default")
        self.assertEqual(normalize_session_id(""), "default")
        self.assertEqual(normalize_session_id("test-e2e-1216"), "test-e2e-1216")

    def test_plan_phases(self):
        c = classify_intent("Find 3 bed homes in Irvine and email them to me")
        steps = plan("Find 3 bed homes in Irvine and email them to me", c)
        self.assertEqual([(s["agent"], s["phase"]) for s in steps],
                         [("propertySearchAgent", 1), ("emailDraftAgent", 2)])


# ------------------------------------------------------------------ 5. conversation state

class TestConversationState(unittest.TestCase):
    def test_follow_up_market_question_uses_session_city(self):
        sessions = MemorySessions({"u": {"filters": {"city": "Irvine"}}})
        _, runner, _ = run("are prices rising there?", sessions=sessions, uid="u")
        self.assertEqual(runner.calls[0][1], ["Irvine"])

    def test_orchestrator_remembers_last_intent(self):
        sessions = MemorySessions()
        run("What's the median price in Pasadena?", sessions=sessions, uid="u")
        self.assertEqual(sessions.store["u"]["orchestrator"]["lastIntent"], "market")
        self.assertEqual(sessions.store["u"]["orchestrator"]["lastCity"], "Pasadena")
        out, runner, _ = run("what about Irvine?", sessions=sessions, uid="u")
        self.assertEqual(runner.agents(), ["marketStatsAgent"])
        self.assertEqual(runner.calls[0][1], ["Irvine"])


# ------------------------------------------------------------------ 6. email draft safety

class TestEmailDraft(unittest.TestCase):
    def test_draft_is_never_sent(self):
        d = build_draft("email me", [LISTING], None, "a@b.com")
        self.assertEqual(d["status"], "pending_approval")
        self.assertIn("nothing has been sent", d["note"])
        self.assertNotIn("sent", d["status"])

    def test_missing_recipient_and_content(self):
        self.assertEqual(build_draft("email me", [LISTING], None)["missing"], ["to"])
        self.assertEqual(build_draft("email me", [], None)["status"], "need_info")

    def test_listing_cap(self):
        d = build_draft("email", [dict(LISTING, L_Address=f"{i} Main St") for i in range(40)], None, "a@b.com")
        self.assertIn("10. 9 Main St", d["draft"]["body"])
        self.assertNotIn("11. ", d["draft"]["body"])


# ------------------------------------------------------------------ 7. live end-to-end (optional)

@unittest.skipUnless(LIVE, "set ORCH_LIVE=1 to run against MySQL + Gemini")
class TestLive(unittest.TestCase):
    def test_handbook_mixed_query(self):
        os.environ.pop("ORCH_NO_LLM", None)
        out = orchestrate("Find me affordable homes in Pasadena and tell me whether prices are rising.",
                          "orch-live-test")
        print("\n" + out["reply"])
        self.assertEqual(out["intent"], "mixed")
        self.assertTrue(all(r.get("error") is None for r in out["results"].values()), out["results"])
        self.assertIn("Pasadena market", out["reply"])
        self.assertIn("💰", out["reply"])

    def test_handbook_rag_question(self):
        out = orchestrate("What does DOM mean?", "orch-live-test")
        print("\n" + out["reply"])
        self.assertEqual(out["agents"], ["ragAgent"])
        self.assertIn("Days on Market", out["reply"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
