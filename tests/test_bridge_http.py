#!/usr/bin/env python3
"""Exercise the bridge against a local fake Supabase REST endpoint."""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "bridge"))
import poll_submissions as bridge  # noqa: E402

DAILY = [{
    "record_id": "r1", "farm": "RBF", "work_date": "2026-12-01",
    "employee_code": "E1", "feed_lbs": 120.5, "chicks_died": 3,
    "eggs_collected": 360, "hours_worked": 8, "version": 1,
    "updated_at": "2026-12-01T18:00:00Z",
}]
AUDIT = [{
    "event_id": "e1", "event_at": "2026-12-01T18:00:00Z", "record_id": "r1",
    "action": "insert", "actor": "E1", "old_values": None,
    "new_values": {"feed_lbs": 120.5},
}]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlparse(self.path).path
        if self.headers.get("apikey") != "test-key":
            self.send_response(401)
            self.end_headers()
            return
        if path.endswith("/daily_production"):
            payload = DAILY
        elif path.endswith("/production_audit"):
            payload = AUDIT
        else:
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class BridgeHttpTests(unittest.TestCase):
    def test_pull_writes_csvs_and_is_idempotent(self):
        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cfg = {
                    "supabase_url": "http://127.0.0.1:%d" % server.server_port,
                    "supabase_anon_key": "test-key",
                    "output_dir": os.path.join(tmp, "statements"),
                    "state_file": os.path.join(tmp, "state.json"),
                    "lookback_hours": 24,
                    "page_size": 1000,
                }
                bridge.poll_once(cfg)
                with open(cfg["state_file"], encoding="utf-8") as f:
                    state = json.load(f)
                now = bridge.utc_stamp()
                self.assertLess(state["daily_watermark"], now,
                                "initial lookback must be in the past")
                daily_path = os.path.join(cfg["output_dir"], "production_daily.csv")
                audit_path = os.path.join(cfg["output_dir"], "production_audit.csv")
                self.assertTrue(os.path.exists(daily_path))
                self.assertTrue(os.path.exists(audit_path))

                with open(daily_path, encoding="utf-8") as f:
                    rows = list(bridge.csv.DictReader(f))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["employee_code"], "E1")
                self.assertEqual(float(rows[0]["feed_lbs"]), 120.5)

                def contents():
                    results = []
                    for path in (daily_path, audit_path):
                        with open(path, encoding="utf-8") as f:
                            results.append(f.read())
                    return tuple(results)

                before = contents()
                bridge.poll_once(cfg)  # second identical pull
                after = contents()
                self.assertEqual(before, after, "bridge should not rewrite unchanged files")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
