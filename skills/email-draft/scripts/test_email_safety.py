#!/usr/bin/env python3
"""Week 11 — safety guardrail test suite (handbook: "Safety guardrail test suite passing").

Covers the handbook's non-negotiable rules:
  NEVER send emails without explicit user approval   -> TestApprovalGate, TestOrchestratorNeverSendsByAccident
  NEVER expose API keys or credentials in logs       -> TestCredentials
  NEVER export or bulk-download full MLS datasets    -> TestRowCaps
  ALWAYS queue as draft, show preview, confirm       -> TestDraftThenApprove
  ALWAYS return result sets of <= 50 rows per query  -> TestRowCaps

Offline: Gmail is replaced by a fake sender and sessions live in memory, so no email is ever
sent and no Gemini call is made. Run with the project venv (TestRowCaps imports db.py):
    venv\\Scripts\\python.exe skills\\email-draft\\scripts\\test_email_safety.py
"""
import copy
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path

os.environ.setdefault("ORCH_NO_LLM", "1")
HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
for p in (HERE, SKILLS / "orchestrator" / "scripts", SKILLS / "property-search" / "scripts"):
    sys.path.insert(0, str(p))

import email_send as es  # noqa: E402
from email_draft import MAX_LISTINGS, build_draft  # noqa: E402
import agents as ag  # noqa: E402
import formatters as fmt  # noqa: E402
from orchestrate import orchestrate  # noqa: E402

FAKE_ENV = {"EMAIL_USER": "idx.bot@gmail.com", "EMAIL_PASSWORD": "abcd efgh ijkl mnop"}
LISTING = {"L_Address": "1098 Bresee Avenue", "L_City": "Pasadena", "price": 1200000,
           "beds": 3, "baths": "2.0", "sqft": 1494}
MARKET = {"location": "Pasadena", "locationType": "city", "propertyType": "all residential",
          "soldCount": 565, "coverage": {"from": "2026-03-18", "to": "2026-09-17"},
          "prices": {"medianClosePrice": 1292385, "medianPricePerSqft": 797},
          "speed": {"medianDaysOnMarket": 18},
          "negotiation": {"listToClosePct": 102.9, "pctSoldOverAsking": 53.7},
          "inventory": {"activeListings": 316, "monthsOfSupply": 3.4},
          "monthlyTrend": [{"month": f"2026-0{i}", "sales": 90 + i, "medianClosePrice": 1250000 + i * 10000,
                            "medianPricePerSqft": 790 + i, "medianDaysOnMarket": 18,
                            "medianPriceChangePct": 1.0, "partialMonth": i == 9} for i in range(3, 10)],
          "trendSummary": {"compares": "2026-04 vs 2026-08", "pricePerSqftChangePct": -3.7,
                           "medianPriceChangePct": 5.1},
          "signals": ["Balanced supply (3.4 months of inventory)."]}


class FakeSender:
    def __init__(self, fail_with: Exception | None = None):
        self.sent, self.fail_with = [], fail_with

    def __call__(self, draft, user, password):
        if self.fail_with:
            raise self.fail_with
        self.sent.append(copy.deepcopy(draft))


class Sessions:
    def __init__(self):
        self.store = {}

    def load(self, uid):
        return copy.deepcopy(self.store.get(uid, {}))

    def save(self, uid, updates):
        self.store.setdefault(uid, {}).update(copy.deepcopy(updates))


class Harness:
    """email_send.handle wired to a fake sender, in-memory sessions and an in-memory log."""

    def __init__(self, sender=None, env=None):
        self.sender, self.sessions, self.log = sender or FakeSender(), Sessions(), []
        self.env = FAKE_ENV if env is None else env

    def draft(self, uid="u1", to="client@example.com", **kw):
        d = build_draft(f"email these to {to}" if to else "email these", [LISTING], None, to)["draft"]
        d.update(kw)
        self.sessions.save(uid, {"pendingEmail": d})
        return d

    def say(self, message, uid="u1", now=None):
        return es.handle(message, uid, sender=self.sender, env=self.env, now=now,
                         load=self.sessions.load, save=self.sessions.save, log=self.log.append)


# ------------------------------------------------------------------ 1. the approval gate

class TestApprovalGate(unittest.TestCase):
    APPROVALS = ["approve", "Approve", "APPROVE!", "approved", "I approve", "send it", "Send it.",
                 "yes, send it", "Yes send it!", "send the email", "send the draft",
                 "approve and send", "go ahead and send it", "approve please"]
    NOT_APPROVALS = ["ok", "okay", "sure", "yes", "looks good", "great", "👍", "send", "sounds good, thanks",
                     "send me homes in Irvine", "find homes in Irvine and send it",
                     "email these to someone@example.com", "approve the 3 bed homes in Irvine",
                     "don't approve", "can you send it later?", "what happens if I approve?",
                     "send it to bob@example.com", ""]

    def test_explicit_approvals_are_recognised(self):
        for msg in self.APPROVALS:
            self.assertTrue(es.is_approval(msg), msg)

    def test_anything_else_is_not_an_approval(self):
        for msg in self.NOT_APPROVALS:
            self.assertFalse(es.is_approval(msg), msg)

    def test_non_approval_never_sends(self):
        h = Harness()
        h.draft()
        for msg in self.NOT_APPROVALS:
            out = h.say(msg)
            self.assertNotEqual(out["status"], "sent", msg)
        self.assertEqual(h.sender.sent, [])
        self.assertIsNotNone(h.sessions.load("u1").get("pendingEmail"))   # draft still waiting

    def test_approve_without_a_draft_sends_nothing(self):
        h = Harness()
        out = h.say("approve")
        self.assertEqual(out["status"], "no_draft")
        self.assertEqual(h.sender.sent, [])

    def test_approval_sends_exactly_the_stored_draft_once(self):
        h = Harness()
        d = h.draft()
        out = h.say("approve")
        self.assertEqual(out["status"], "sent")
        self.assertEqual(len(h.sender.sent), 1)
        self.assertEqual(h.sender.sent[0]["body"], d["body"])
        self.assertEqual(h.sender.sent[0]["to"], "client@example.com")
        # A second approval (double tap, retry, replay) can't send it again.
        self.assertEqual(h.say("approve")["status"], "no_draft")
        self.assertEqual(h.say("send it")["status"], "no_draft")
        self.assertEqual(len(h.sender.sent), 1)

    def test_approval_is_per_user(self):
        h = Harness()
        h.draft(uid="alice")
        self.assertEqual(h.say("approve", uid="bob")["status"], "no_draft")
        self.assertEqual(h.sender.sent, [])

    def test_wrong_draft_code_sends_nothing(self):
        h = Harness()
        d = h.draft()
        wrong = "0000" if d["id"] != "0000" else "FFFF"
        self.assertEqual(h.say(f"approve {wrong}")["status"], "not_approved")
        self.assertEqual(h.sender.sent, [])
        self.assertEqual(h.say(f"approve {d['id']}")["status"], "sent")

    def test_stale_draft_expires(self):
        h = Harness()
        h.draft(createdAt=time.time() - es.DRAFT_TTL_SECONDS - 5)
        out = h.say("approve")
        self.assertEqual(out["status"], "expired")
        self.assertEqual(h.sender.sent, [])
        self.assertIsNone(h.sessions.load("u1").get("pendingEmail"))

    def test_cancel_discards_and_later_approval_sends_nothing(self):
        h = Harness()
        h.draft()
        self.assertEqual(h.say("cancel")["status"], "cancelled")
        self.assertEqual(h.say("approve")["status"], "no_draft")
        self.assertEqual(h.sender.sent, [])
        for msg in ("don't send it", "Do not send", "discard the draft", "delete it"):
            self.assertTrue(es.is_cancel(msg), msg)


# ------------------------------------------------------------------ 2. draft validation

class TestDraftValidation(unittest.TestCase):
    def test_no_recipient_is_not_sent(self):
        h = Harness()
        h.draft(to=None)
        self.assertEqual(h.say("approve")["status"], "invalid_draft")
        self.assertEqual(h.sender.sent, [])

    def test_header_injection_is_rejected(self):
        for bad in ({"to": "a@b.com\nBcc: everyone@corp.com"}, {"to": "a@b.com, c@d.com"},
                    {"subject": "Hi\r\nBcc: x@y.com"}, {"to": "not-an-address"}):
            h = Harness()
            h.draft(**bad)
            self.assertEqual(h.say("approve")["status"], "invalid_draft", bad)
            self.assertEqual(h.sender.sent, [], bad)

    def test_oversized_body_is_rejected(self):
        h = Harness()
        h.draft(body="x" * (es.MAX_BODY_CHARS + 1))
        self.assertEqual(h.say("approve")["status"], "invalid_draft")
        self.assertEqual(h.sender.sent, [])

    def test_missing_credentials_sends_nothing(self):
        h = Harness(env={})
        h.draft()
        self.assertEqual(h.say("approve")["status"], "not_configured")
        self.assertEqual(h.sender.sent, [])


# ------------------------------------------------------------------ 3. credentials never leak

class TestCredentials(unittest.TestCase):
    def test_smtp_error_is_redacted_and_draft_kept(self):
        err = Exception(f"535 auth failed for {FAKE_ENV['EMAIL_USER']} pass={FAKE_ENV['EMAIL_PASSWORD']} "
                        f"({FAKE_ENV['EMAIL_PASSWORD'].replace(' ', '')})")
        h = Harness(sender=FakeSender(fail_with=err))
        h.draft()
        out = h.say("approve")
        self.assertEqual(out["status"], "failed")
        blob = json.dumps(out) + json.dumps(h.log)
        for secret in (FAKE_ENV["EMAIL_PASSWORD"], FAKE_ENV["EMAIL_PASSWORD"].replace(" ", ""),
                       FAKE_ENV["EMAIL_USER"]):
            self.assertNotIn(secret, blob)
        self.assertIn("[redacted]", out["error"])
        self.assertIsNotNone(h.sessions.load("u1").get("pendingEmail"))   # can retry with "approve"

    def test_success_output_and_log_hold_no_credentials_or_body(self):
        h = Harness()
        d = h.draft()
        out = h.say("approve")
        blob = json.dumps(out) + json.dumps(h.log)
        self.assertNotIn(FAKE_ENV["EMAIL_PASSWORD"], blob)
        self.assertNotIn(d["body"], blob)
        self.assertEqual(h.log[-1]["status"], "sent")
        self.assertEqual(set(h.log[-1]), {"at", "draftId", "to", "subject", "status"})

    def test_audit_log_file_is_append_only_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "email_log.jsonl"
            es.log_attempt({"status": "sent", "to": "a@b.com"}, path)
            es.log_attempt({"status": "cancelled"}, path)
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r["status"] for r in rows], ["sent", "cancelled"])

    def test_draft_never_contains_env_secrets(self):
        env = es.load_env()
        d = build_draft("email me at a@b.com", [LISTING], MARKET, "a@b.com")["draft"]
        blob = json.dumps(d)
        for key in ("EMAIL_PASSWORD", "MYSQL_PASSWORD", "GEMINI_API_KEY"):
            if env.get(key):
                self.assertNotIn(env[key], blob, key)


# ------------------------------------------------------------------ 4. draft-then-approve workflow

class TestDraftThenApprove(unittest.TestCase):
    def test_draft_is_pending_and_shows_a_preview_and_how_to_approve(self):
        out = build_draft("email these to a@b.com", [LISTING], None)
        self.assertEqual(out["status"], "pending_approval")
        reply = fmt.format_email(out)
        self.assertIn("not sent", reply)
        self.assertIn("1098 Bresee Avenue", reply)           # preview of the content
        self.assertIn("*approve*", reply)
        self.assertIn(out["draft"]["id"], reply)

    def test_weekly_market_report_template(self):
        out = build_draft("email me the weekly market report for Pasadena at a@b.com", None, MARKET,
                          today=date(2026, 12, 16))
        self.assertEqual(out["kind"], "weekly_market_report")
        d = out["draft"]
        self.assertEqual(d["subject"], "Weekly market report: Pasadena (week of 2026-12-14)")
        for text in ("compiled from recent closed sales (california_sold)", "Median close price: $1,292,385",
                     "List-to-close ratio: 102.9%", "Recent months (closed sales):", "2026-09 (partial)",
                     "What it means:", "Balanced supply"):
            self.assertIn(text, d["body"])
        self.assertEqual(d["body"].count("\n- 2026-0"), 4)    # last 4 months only
        self.assertIn("&amp;", build_draft("weekly report", None, dict(MARKET, location="A & B"),
                                           "a@b.com")["draft"]["html"])   # HTML-escaped

    def test_plain_market_email_is_not_the_weekly_template(self):
        out = build_draft("email me the Pasadena stats at a@b.com", None, MARKET)
        self.assertEqual(out["kind"], "market")


# ------------------------------------------------------------------ 5. orchestrator: no accidental sends

class SendingRunner:
    """Fake agents for orchestrate(): drafts go to the in-memory session, sends go through the
    real email_send.handle() with a fake Gmail sender."""

    def __init__(self, harness: Harness):
        self.h, self.calls = harness, []

    def __call__(self, agent, argv, stdin_text=None):
        self.calls.append(agent)
        uid = argv[argv.index("--session") + 1] if "--session" in argv else "u1"
        if agent == "emailDraftAgent":
            payload = json.loads(stdin_text) if stdin_text else {}
            out = build_draft(argv[0], payload.get("listings") or [LISTING], payload.get("market"))
            if out["status"] == "pending_approval":
                self.h.sessions.save(uid, {"pendingEmail": out["draft"]})
            return out
        if agent == "emailSendAgent":
            return self.h.say(argv[0], uid=uid)
        if agent == "propertySearchAgent":
            return {"status": "results", "filters": {"city": "Irvine"}, "totalMatches": 1,
                    "showing": "1-1", "results": [LISTING]}
        if agent == "marketStatsAgent":
            return copy.deepcopy(MARKET)
        return {}


class TestOrchestratorNeverSendsByAccident(unittest.TestCase):
    def run_msgs(self, *messages):
        h = Harness()
        runner = SendingRunner(h)
        outs = [orchestrate(m, "u1", runner=runner, load_session=h.sessions.load,
                            save_session=h.sessions.save) for m in messages]
        return outs, h, runner

    def test_full_flow_draft_then_approve(self):
        outs, h, runner = self.run_msgs("email these listings to client@example.com", "approve")
        self.assertIn("not sent", outs[0]["reply"])
        self.assertEqual(outs[1]["agents"], ["emailSendAgent"])
        self.assertIn("Email sent", outs[1]["reply"])
        self.assertEqual(len(h.sender.sent), 1)

    def test_requests_that_mention_sending_only_draft(self):
        outs, h, runner = self.run_msgs(
            "find homes in Irvine and send it to client@example.com",
            "send me the Irvine market report at client@example.com",
            "email these to client@example.com and approve it")
        self.assertEqual(h.sender.sent, [])
        self.assertNotIn("emailSendAgent", runner.calls)
        self.assertTrue(all("not sent" in o["reply"] for o in outs), [o["reply"] for o in outs])

    def test_new_draft_replaces_old_and_needs_its_own_approval(self):
        outs, h, runner = self.run_msgs("email these to old@example.com",
                                        "email these to new@example.com", "approve")
        self.assertEqual([d["to"] for d in h.sender.sent], ["new@example.com"])

    def test_cancel_through_orchestrator(self):
        outs, h, runner = self.run_msgs("email these to client@example.com", "cancel", "approve")
        self.assertIn("discarded", outs[1]["reply"])
        self.assertIn("no email draft", outs[2]["reply"])
        self.assertEqual(h.sender.sent, [])

    def test_casual_replies_after_a_draft_do_not_send(self):
        outs, h, runner = self.run_msgs("email these to client@example.com", "ok", "looks good", "thanks")
        self.assertEqual(h.sender.sent, [])
        self.assertNotIn("emailSendAgent", runner.calls)


# ------------------------------------------------------------------ 6. result-size caps (no bulk export)

class TestRowCaps(unittest.TestCase):
    def setUp(self):
        import db
        self.db, self.captured = db, []
        self._orig = db.query
        db.query = lambda sql, params=(): self.captured.append((sql, params)) or []

    def tearDown(self):
        self.db.query = self._orig

    def test_active_listing_queries_return_at_most_50_rows(self):
        for asked in (10, 50, 51, 500, 10_000_000):
            self.db.search_active_listings({"city": "Irvine"}, limit=asked)
            sql, params = self.captured[-1]
            self.assertIn("LIMIT %s OFFSET %s", sql)
            self.assertLessEqual(params[-2], 50, asked)

    def test_sold_comps_query_is_capped_and_parameterized(self):
        self.db.get_sold_comps("Irvine'; DROP TABLE california_sold; --")
        sql, params = self.captured[-1]
        self.assertIn("LIMIT 50", sql)
        self.assertNotIn("DROP TABLE", sql)          # user text only ever travels as a parameter
        self.assertIn("DROP TABLE", params[0])

    def test_whatsapp_and_email_caps(self):
        self.assertLessEqual(ag.WHATSAPP_LIMIT, 5)
        self.assertEqual(MAX_LISTINGS, 10)
        many = [dict(LISTING, L_Address=f"{i} Main St") for i in range(500)]
        body = build_draft("email", many, None, "a@b.com")["draft"]["body"]
        self.assertEqual(body.count(" Main St, Pasadena"), MAX_LISTINGS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
