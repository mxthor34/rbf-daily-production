#!/usr/bin/env python3
"""Local checks for the production section and bridge merge logic (no network)."""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "dashboard"))
sys.path.insert(0, os.path.join(ROOT, "bridge"))

import production_section as section  # noqa: E402
import poll_submissions as bridge  # noqa: E402


SAMPLE = [
    {
        "record_id": "r1", "farm": "RBF", "work_date": "2026-12-01",
        "employee_code": "E1", "feed_lbs": "120.5",
        "broiler_feed_lbs": "120.5", "layer_feed_lbs": "0", "chicks_died": "3",
        "layer_mortality_count": "0", "broiler_mortality_count": "3",
        "eggs_collected": "360", "hours_worked": "8", "version": "1",
        "shelter1_moved": False, "shelter2_moved": False,
        "updated_at": "2026-12-01T18:00:00Z",
    },
    {
        "record_id": "r2", "farm": "RBF", "work_date": "2026-12-02",
        "employee_code": "E2", "feed_lbs": "130",
        "broiler_feed_lbs": "100", "layer_feed_lbs": "30", "chicks_died": "2",
        "layer_mortality_count": "0", "broiler_mortality_count": "2",
        "eggs_collected": "480", "hours_worked": "9.5", "version": "1",
        "shelter1_moved": True, "shelter2_moved": True,
        "updated_at": "2026-12-02T18:00:00Z",
    },
    {
        # correction to r1, higher version must supersede the original
        "record_id": "r1", "farm": "RBF", "work_date": "2026-12-01",
        "employee_code": "E1", "feed_lbs": "100",
        "broiler_feed_lbs": "100", "layer_feed_lbs": "0", "chicks_died": "3",
        "layer_mortality_count": "1", "broiler_mortality_count": "2",
        "eggs_collected": "360", "hours_worked": "8", "version": "2",
        "shelter1_moved": True, "shelter2_moved": False,
        "updated_at": "2026-12-02T09:00:00Z",
    },
    {
        "record_id": "bad", "farm": "RBF", "work_date": "not-a-date",
        "employee_code": "E1", "feed_lbs": "1", "chicks_died": "0",
        "eggs_collected": "1", "hours_worked": "1", "version": "1",
        "updated_at": "2026-12-02T09:00:00Z",
    },
]


class ProductionTests(unittest.TestCase):
    def test_schema_has_server_validation_and_token_guard(self):
        sql = open(os.path.join(ROOT, "supabase/migrations/20261202000000_create_production_tables.sql"), encoding="utf-8").read()
        for token in ("validate_production_row", "daily_production_row_validation",
                      "Hours worked out of range",
                      "anon read production audit",
                      "private.bridge_token_ok",
                      "production_identity_guard",
                      "old.employee_code", "set search_path = ''"):
            self.assertIn(token, sql)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.csv = os.path.join(self.tmp.name, "production_daily.csv")
        with open(self.csv, "w", newline="", encoding="utf-8") as f:
            w = section.csv.DictWriter(f, fieldnames=section.FIELDS)
            w.writeheader()
            for row in SAMPLE:
                w.writerow(row)

    def tearDown(self):
        self.tmp.cleanup()

    def test_latest_version_wins(self):
        records = section.read_records(self.csv)
        r1 = [r for r in records if r["record_id"] == "r1"]
        self.assertEqual(len(r1), 1)
        self.assertEqual(r1[0]["version"], 2)
        self.assertEqual(r1[0]["feed_lbs"], 100.0)
        self.assertEqual(len(records), 2)  # bad row skipped

    def test_compute_and_render(self):
        result = section.build(self.csv)
        stats = result["json"]["stats"]
        self.assertEqual(stats["days_reported"], 2)
        self.assertEqual(stats["feed_lbs_total"], 230.0)
        self.assertEqual(stats["broiler_feed_avg_7d"], 100.0)
        self.assertEqual(stats["layer_feed_avg_7d"], 15.0)
        self.assertEqual(stats["eggs_avg_7d"], 420.0)
        self.assertEqual(stats["avg_layer_cash_per_day"], -46.45)
        self.assertEqual(stats["chicks_died_total"], 5)
        self.assertEqual(stats["layer_mortality_total"], 1)
        self.assertEqual(stats["broiler_mortality_total"], 4)
        self.assertEqual(stats["eggs_collected_total"], 840)
        self.assertEqual(stats["hours_worked_total"], 17.5)
        self.assertEqual(stats["shelter1_moves"], 2)
        self.assertEqual(stats["shelter2_moves"], 1)
        self.assertEqual(stats["feed_lbs_per_dozen"], round(230 / 70, 3))
        self.assertIn('id="daily-production"', result["html"])
        self.assertIn("Broiler Feed (lbs)", result["html"])
        self.assertIn("Layer Feed (lbs)", result["html"])
        self.assertIn("420.0", result["html"])
        self.assertIn("1+2", result["html"])
        self.assertIn("Broiler Feed (Avg)", result["html"])
        self.assertIn("Layer Feed (Avg)", result["html"])
        self.assertIn("Layer Mortality Count", result["html"])
        self.assertIn("Broiler Mortality Count", result["html"])
        self.assertIn("Eggs Collected (Avg)", result["html"])
        self.assertIn("Avg Hours Worked", result["html"])
        self.assertIn("Avg Layer Cash Per Day", result["html"])
        self.assertIn("-$46.45", result["html"])
        self.assertNotIn("Feed per Dozen Eggs", result["html"])
        self.assertNotIn("Eggs per Hour", result["html"])
        self.assertNotIn("<th>Feed/doz</th>", result["html"])

    def test_empty_state(self):
        empty = os.path.join(self.tmp.name, "empty.csv")
        open(empty, "w").close()
        result = section.build(empty)
        self.assertIn("No production submissions yet", result["html"])
        self.assertEqual(result["json"]["stats"]["days_reported"], 0)

    def test_html_escaping(self):
        sample = dict(SAMPLE[0])
        sample["employee_code"] = "<script>bad()</script>"
        self.csv2 = os.path.join(self.tmp.name, "escape.csv")
        with open(self.csv2, "w", newline="", encoding="utf-8") as f:
            w = section.csv.DictWriter(f, fieldnames=section.FIELDS)
            w.writeheader()
            w.writerow(sample)
        html = section.build(self.csv2)["html"]
        self.assertNotIn("<script>", html)


class BridgeTests(unittest.TestCase):
    def test_daily_merge_is_idempotent(self):
        old = [dict(SAMPLE[0])]
        incoming = [dict(SAMPLE[2])]  # version 2 correction
        merged, changed = bridge.merge_daily(old, incoming)
        self.assertTrue(changed)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["version"], "2")
        merged2, changed2 = bridge.merge_daily(merged, incoming)
        self.assertFalse(changed2)
        self.assertEqual(merged2, merged)

    def test_stale_version_does_not_overwrite(self):
        old = [dict(SAMPLE[2])]  # version 2
        incoming = [dict(SAMPLE[0])]  # version 1
        merged, changed = bridge.merge_daily(old, incoming)
        self.assertFalse(changed)
        self.assertEqual(merged[0]["version"], "2")

    def test_audit_append_only(self):
        event = {
            "event_id": "e1", "event_at": "2026-12-02T18:00:00Z",
            "record_id": "r1", "action": "insert", "actor": "E1",
            "old_values": None, "new_values": {"feed_lbs": 120.5},
        }
        merged, added = bridge.merge_audit([], [dict(event)])
        self.assertEqual(len(added), 1)
        merged2, added2 = bridge.merge_audit(merged, [dict(event)])
        self.assertEqual(len(added2), 0)
        self.assertEqual(len(merged2), 1)
        self.assertIsInstance(merged2[0]["new_values"], str)


if __name__ == "__main__":
    unittest.main(verbosity=2)
