#!/usr/bin/env python3
"""Week 4 tests: session merge / reset / expiry. Stdlib only, no database needed.

Run:
    python test_session.py
"""
import tempfile
import time
import unittest
from pathlib import Path

import session
from parse_query import parse_property_query


class TestSessionMemory(unittest.TestCase):
    def setUp(self):
        # Point the store at a throwaway folder so tests never touch real sessions.
        self.tmp = tempfile.TemporaryDirectory()
        session.STATE_DIR = Path(self.tmp.name)
        session.STORE_PATH = session.STATE_DIR / "s.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _turn(self, uid, text):
        s = session.get_session(uid)
        merged, _ = session.merge_filters(s["filters"], parse_property_query(text))
        session.update_session(uid, {"filters": merged})
        return merged

    def test_handbook_conversation_accumulates(self):
        self._turn("u1", "Find homes in Irvine")
        self._turn("u1", "Under $1.2M")
        f = self._turn("u1", "Single family with at least 3 beds")
        self.assertEqual(f["city"], "Irvine")
        self.assertEqual(f["maxPrice"], 1_200_000)
        self.assertEqual(f["type"], "SingleFamilyResidence")
        self.assertEqual(f["beds"], 3)

    def test_new_value_overrides_old(self):
        self._turn("u1", "homes in Irvine under 1.2M")
        f = self._turn("u1", "actually under 900k")
        self.assertEqual(f["maxPrice"], 900_000)
        self.assertEqual(f["city"], "Irvine")

    def test_clear_removes_filter(self):
        self._turn("u1", "homes in Irvine with a pool")
        f = self._turn("u1", "no pool")
        self.assertIsNone(f["pool"])
        self.assertEqual(f["city"], "Irvine")

    def test_users_are_isolated(self):
        self._turn("alice", "homes in Irvine")
        self._turn("bob", "homes in Pasadena")
        self.assertEqual(session.get_session("alice")["filters"]["city"], "Irvine")
        self.assertEqual(session.get_session("bob")["filters"]["city"], "Pasadena")

    def test_clear_session(self):
        self._turn("u1", "homes in Irvine")
        session.clear_session("u1")
        self.assertIsNone(session.get_session("u1")["filters"]["city"])

    def test_session_expires(self):
        self._turn("u1", "homes in Irvine")
        session.update_session("u1", {})
        store = session._load_store()
        store["u1"]["updatedAt"] = time.time() - session.SESSION_TTL_SECONDS - 1
        session._save_store(store)
        self.assertIsNone(session.get_session("u1")["filters"]["city"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
