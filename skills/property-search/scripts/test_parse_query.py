#!/usr/bin/env python3
"""Tests for parse_query.py — Week 2 deliverable (10+ test queries).

Run:
    python test_parse_query.py
"""
import unittest

from parse_query import parse_property_query


class TestParsePropertyQuery(unittest.TestCase):
    def test_full_combo(self):
        r = parse_property_query("Show me 3-bedroom condos in Irvine under $1.5M with a pool.")
        self.assertEqual(r["city"], "Irvine")
        self.assertEqual(r["maxPrice"], 1_500_000)
        self.assertEqual(r["beds"], 3)
        self.assertEqual(r["type"], "Condominium")
        self.assertEqual(r["pool"], "True")

    def test_city_only(self):
        r = parse_property_query("Find homes in Pasadena")
        self.assertEqual(r["city"], "Pasadena")
        self.assertIsNone(r["maxPrice"])

    def test_city_with_trailing_clause(self):
        r = parse_property_query("homes in Newport Beach with a view")
        self.assertEqual(r["city"], "Newport Beach")
        self.assertEqual(r["hasView"], "True")

    def test_city_stops_before_any_or_only(self):
        r = parse_property_query("3+ bed homes in Pasadena any price")
        self.assertEqual(r["city"], "Pasadena")
        self.assertIn("maxPrice", r["clear"])
        self.assertEqual(parse_property_query("homes in Irvine only condos")["city"], "Irvine")

    def test_price_k_suffix(self):
        r = parse_property_query("townhomes in Irvine under 800k")
        self.assertEqual(r["maxPrice"], 800_000)
        self.assertEqual(r["type"], "Townhouse")

    def test_price_m_suffix_decimal(self):
        r = parse_property_query("single family homes under $2.25M")
        self.assertEqual(r["maxPrice"], 2_250_000)
        self.assertEqual(r["type"], "SingleFamilyResidence")

    def test_price_with_commas_no_suffix(self):
        r = parse_property_query("land under $450,000")
        self.assertEqual(r["maxPrice"], 450_000)
        self.assertEqual(r["type"], "UnimprovedLand")

    def test_baths_half(self):
        r = parse_property_query("4 bed 2.5 bath house in Riverside")
        self.assertEqual(r["beds"], 4)
        self.assertEqual(r["baths"], 2.5)
        self.assertEqual(r["city"], "Riverside")

    def test_sqft_with_comma(self):
        r = parse_property_query("at least 1,800 sqft in Pasadena")
        self.assertEqual(r["sqft"], 1800)
        self.assertEqual(r["city"], "Pasadena")

    def test_sqft_spelled_out(self):
        r = parse_property_query("2000 square feet condo")
        self.assertEqual(r["sqft"], 2000)
        self.assertEqual(r["type"], "Condominium")

    def test_hoa_under(self):
        r = parse_property_query("condo in Irvine with HOA under $500")
        self.assertEqual(r["maxHoa"], 500)
        self.assertEqual(r["city"], "Irvine")

    def test_pool_and_view_both(self):
        r = parse_property_query("single family with pool and view in San Diego")
        self.assertEqual(r["pool"], "True")
        self.assertEqual(r["hasView"], "True")
        self.assertEqual(r["city"], "San Diego")

    def test_no_matches_all_none(self):
        r = parse_property_query("What is a list-to-close ratio?")
        self.assertIsNone(r["city"])
        self.assertIsNone(r["maxPrice"])
        self.assertIsNone(r["beds"])
        self.assertIsNone(r["baths"])
        self.assertIsNone(r["sqft"])
        self.assertIsNone(r["type"])
        self.assertIsNone(r["pool"])
        self.assertIsNone(r["hasView"])
        self.assertIsNone(r["maxHoa"])

    # ---- Bug fixes found in Week 4 ----
    def test_oakland_is_not_land(self):
        r = parse_property_query("homes in Oakland under 900k")
        self.assertEqual(r["city"], "Oakland")
        self.assertIsNone(r["type"])

    def test_no_pool_clears_instead_of_adding(self):
        r = parse_property_query("condo in Irvine, no pool")
        self.assertIsNone(r["pool"])
        self.assertIn("pool", r["clear"])

    def test_hoa_amount_is_not_the_budget(self):
        r = parse_property_query("condo in Irvine with HOA under $500")
        self.assertEqual(r["maxHoa"], 500)
        self.assertIsNone(r["maxPrice"])

    def test_city_stops_at_for(self):
        r = parse_property_query("3br 2ba in San Diego for under $800k")
        self.assertEqual(r["city"], "San Diego")
        self.assertEqual(r["beds"], 3)
        self.assertEqual(r["baths"], 2.0)

    # ---- Week 4 follow-up phrasing ----
    def test_bare_budget_reply(self):
        self.assertEqual(parse_property_query("1.2m")["maxPrice"], 1_200_000)
        self.assertEqual(parse_property_query("$950k")["maxPrice"], 950_000)

    def test_city_switch(self):
        self.assertEqual(parse_property_query("what about Pasadena?")["city"], "Pasadena")

    def test_reset_and_next_page(self):
        self.assertTrue(parse_property_query("start over")["reset"])
        self.assertTrue(parse_property_query("show me more")["nextPage"])

    def test_sort_and_clear(self):
        r = parse_property_query("any price, show the newest ones")
        self.assertEqual(r["sort"], "newest")
        self.assertIn("maxPrice", r["clear"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
