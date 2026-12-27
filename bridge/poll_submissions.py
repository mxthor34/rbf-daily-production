#!/usr/bin/env python3
"""Pull RBF production submissions from Supabase into the dashboard's CSV files.

Standard library only. Designed to be called repeatedly (cron, systemd, or the
existing dashboard watcher); each run is incremental and idempotent.
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")

DAILY_FIELDS = [
    "record_id", "farm", "work_date", "employee_code", "feed_lbs",
    "broiler_feed_lbs", "layer_feed_lbs",
    "chicks_died", "layer_mortality_count", "broiler_mortality_count",
    "eggs_collected", "hours_worked",
    "broiler_labor_hours", "layer_labor_hours", "egg_wash_pack_hours",
    "broiler_allocations",
    "shelter1_moved", "shelter2_moved", "version", "updated_at",
]
AUDIT_FIELDS = [
    "event_id", "event_at", "record_id", "action", "actor", "old_values", "new_values",
]
DAY_FILE = "production_daily.csv"
AUDIT_FILE = "production_audit.csv"


ENV_CONFIG = {
    "supabase_url": "RBF_SUPABASE_URL",
    "supabase_anon_key": "RBF_SUPABASE_ANON_KEY",
    "output_dir": "RBF_OUTPUT_DIR",
    "state_file": "RBF_STATE_FILE",
    "bridge_token": "RBF_BRIDGE_TOKEN",
}
REQUIRED_CONFIG = [k for k in ENV_CONFIG if k != "bridge_token"]


def load_config(path=CONFIG_PATH):
    cfg = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    # Environment variables win over config.json so the same code works on a
    # host, in a container, or in a fresh clone without local secrets.
    for key, env in ENV_CONFIG.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    if not all(cfg.get(k) for k in REQUIRED_CONFIG):
        raise SystemExit(
            "Missing config.json or environment variables. Set RBF_SUPABASE_URL, "
            "RBF_SUPABASE_ANON_KEY, RBF_OUTPUT_DIR and RBF_STATE_FILE."
        )
    cfg["page_size"] = int(os.environ.get("RBF_PAGE_SIZE") or cfg.get("page_size", 1000))
    cfg["lookback_hours"] = int(
        os.environ.get("RBF_LOOKBACK_HOURS") or cfg.get("lookback_hours", 720)
    )
    return cfg


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    atomic_write(path, json.dumps(state, indent=2, sort_keys=True) + "\n")


def utc_stamp(delta_hours=0):
    when = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=delta_hours)
    return when.isoformat().replace("+00:00", "Z")


def fetch_table(cfg, table, time_col, since):
    """Fetch all rows of `table` where time_col > since, newest watermark last."""
    base = cfg["supabase_url"].rstrip("/") + "/rest/v1/" + table
    headers = {
        "apikey": cfg["supabase_anon_key"],
        "Authorization": "Bearer " + cfg["supabase_anon_key"],
        "Accept": "application/json",
        "Accept-Profile": "rbf",
    }
    # Anon clients can no longer read production rows; the bridge presents a
    # server-side token that RLS checks before returning anything.
    if cfg.get("bridge_token"):
        headers["x-bridge-token"] = cfg["bridge_token"]
    rows, offset = [], 0
    while True:
        params = {
            "select": "*",
            time_col: "gt." + since,
            "order": time_col + ".asc",
            "limit": str(cfg["page_size"]),
            "offset": str(offset),
        }
        url = base + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                batch = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            # Raw Supabase bodies can contain SQL detail; keep them out of logs.
            raise RuntimeError("Supabase %s returned HTTP %s" % (table, exc.code))
        except urllib.error.URLError as exc:
            raise RuntimeError("Could not reach Supabase: %s" % exc.reason)
        if not isinstance(batch, list):
            raise RuntimeError("Unexpected response for %s: %r" % (table, batch)[:300])
        rows.extend(batch)
        if len(batch) < cfg["page_size"]:
            break
        offset += cfg["page_size"]
    return rows


def read_csv_rows(path, fields):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return [dict(r) for r in csv.DictReader(f) if any(r.values())]


def csv_text(rows, fields):
    out = []
    buf = tempfile.SpooledTemporaryFile(mode="w+", newline="", encoding="utf-8")
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore",
                            lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k, "") for k in fields})
    buf.seek(0)
    out = buf.read()
    buf.close()
    return out


def atomic_write(path, text):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def version_of(row):
    try:
        return int(row.get("version") or 0)
    except (TypeError, ValueError):
        return 0


def merge_daily(existing, incoming):
    by_id = {r["record_id"]: r for r in existing if r.get("record_id")}
    changed = False
    for row in incoming:
        rid = row.get("record_id")
        if not rid:
            continue
        old = by_id.get(rid)
        if old is None:
            by_id[rid] = row
            changed = True
        elif (version_of(row), row.get("updated_at", "")) > (
            version_of(old), old.get("updated_at", "")
        ):
            by_id[rid] = row
            changed = True
    ordered = sorted(by_id.values(), key=lambda r: (r.get("work_date", ""), r.get("record_id", "")))
    return ordered, changed


def merge_audit(existing, incoming):
    seen = {r["event_id"] for r in existing if r.get("event_id")}
    added = []
    for row in incoming:
        eid = row.get("event_id")
        if eid and eid not in seen:
            seen.add(eid)
            added.append(row)
    for row in added:
        for field in ("old_values", "new_values"):
            if isinstance(row.get(field), (dict, list)):
                row[field] = json.dumps(row[field], sort_keys=True, separators=(",", ":"))
    ordered = sorted(existing + added, key=lambda r: (r.get("event_at", ""), r.get("event_id", "")))
    return ordered, added


def poll_once(cfg):
    state = load_state(cfg["state_file"])
    # Always re-scan a rolling window instead of advancing a watermark. A
    # watermark can get ahead of a legitimately older row (e.g. after a test
    # row is deleted), which would skip that row forever. merge_daily() and
    # merge_audit() are idempotent, so re-fetching is harmless.
    since_daily = utc_stamp(cfg["lookback_hours"])
    since_audit = utc_stamp(cfg["lookback_hours"])

    daily_rows = fetch_table(cfg, "daily_production", "updated_at", since_daily)
    audit_rows = fetch_table(cfg, "production_audit", "event_at", since_audit)

    out_dir = cfg["output_dir"]
    os.makedirs(out_dir, exist_ok=True)
    daily_path = os.path.join(out_dir, DAY_FILE)
    audit_path = os.path.join(out_dir, AUDIT_FILE)

    existing_daily = read_csv_rows(daily_path, DAILY_FIELDS)
    existing_audit = read_csv_rows(audit_path, AUDIT_FIELDS)
    merged_daily, daily_changed = merge_daily(existing_daily, daily_rows)
    merged_audit, audit_added = merge_audit(existing_audit, audit_rows)

    if daily_changed:
        atomic_write(daily_path, csv_text(merged_daily, DAILY_FIELDS))
    if audit_added:
        atomic_write(audit_path, csv_text(merged_audit, AUDIT_FIELDS))

    state["daily_watermark"] = max(
        [since_daily] + [r.get("updated_at", "") for r in daily_rows]
    )
    state["audit_watermark"] = max(
        [since_audit] + [r.get("event_at", "") for r in audit_rows]
    )
    state["last_poll_at"] = utc_stamp()
    save_state(cfg["state_file"], state)

    print("[%s] production: %d new/updated, audit: %d new, %d total days" % (
        state["last_poll_at"], len(daily_rows), len(audit_added), len(merged_daily)
    ))
    return bool(daily_changed or audit_added)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="poll once and exit (default)")
    parser.add_argument("--loop", action="store_true", help="poll continuously")
    parser.add_argument("--config", default=CONFIG_PATH, help="path to config.json")
    parser.add_argument("--interval", type=int, default=300, help="loop interval in seconds")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)

    if not args.loop:
        poll_once(cfg)
        return 0

    print("Polling every %ds; Ctrl-C to stop." % args.interval)
    while True:
        try:
            poll_once(cfg)
        except Exception as exc:
            print("[%s] poll failed: %s" % (utc_stamp(), exc), file=sys.stderr)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
