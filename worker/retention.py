#!/usr/bin/env python3
"""Delete processed/posted blobs from Supabase Storage to keep VM disk usage low.

Policy (aggressive, per storage constraints):
  * raw clips  -> deleted immediately after successful processing
  * final videos -> deleted immediately after successful posting
  * metadata rows kept (status -> archived/posted, storage_path -> NULL)

Usage:
  python worker/retention.py --date 2026-12-30            # clean one day
  python worker/retention.py --all-posted                 # clean every posted day
  python worker/retention.py --date 2026-12-30 --dry-run  # report only
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "bridge"))


def load_config(path=None):
    try:
        import poll_submissions as bridge
        return bridge.load_config(path or os.path.join(HERE, "bridge", "config.json"))
    except Exception:
        pass
    cfg = {}
    for key, env in (("supabase_url", "RBF_SUPABASE_URL"),
                     ("supabase_anon_key", "RBF_SUPABASE_ANON_KEY"),
                     ("bridge_token", "RBF_BRIDGE_TOKEN")):
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    return cfg


def _headers(cfg, extra=None):
    h = {
        "apikey": cfg["supabase_anon_key"],
        "Authorization": "Bearer " + cfg["supabase_anon_key"],
        "Accept": "application/json",
        "Accept-Profile": "rbf",
        "Content-Profile": "rbf",
    }
    if cfg.get("bridge_token"):
        h["x-bridge-token"] = cfg["bridge_token"]
    # Service role key (if present) wins for deletes.
    if os.environ.get("RBF_SERVICE_ROLE_KEY"):
        h["Authorization"] = "Bearer " + os.environ["RBF_SERVICE_ROLE_KEY"]
    if extra:
        h.update(extra)
    return h


def fetch_rows(cfg, table, query):
    url = cfg["supabase_url"].rstrip("/") + "/rest/v1/" + table + "?" + query
    req = urllib.request.Request(url, headers=_headers(cfg))
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def delete_storage_object(cfg, bucket, path, dry_run=False):
    if dry_run:
        print("  [dry-run] would delete storage object %s/%s" % (bucket, path))
        return True
    url = cfg["supabase_url"].rstrip("/") + "/storage/v1/object/" + bucket + "/" + path
    req = urllib.request.Request(url, method="DELETE", headers=_headers(cfg))
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status in (200, 204)
    except urllib.error.HTTPError as e:
        # 404 is fine — already gone.
        if e.code == 404:
            return True
        print("  storage delete failed %s/%s: HTTP %s" % (bucket, path, e.code), file=sys.stderr)
        return False


def patch_row(cfg, table, row_id, patch, dry_run=False):
    if dry_run:
        print("  [dry-run] would patch %s %s -> %s" % (table, row_id, patch))
        return True
    url = cfg["supabase_url"].rstrip("/") + "/rest/v1/" + table + "?id=eq." + row_id
    data = json.dumps(patch).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="PATCH", headers=_headers(cfg, {"Content-Type": "application/json"}))
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status in (200, 204)
    except urllib.error.HTTPError as e:
        print("  patch failed %s %s: HTTP %s" % (table, row_id, e.code), file=sys.stderr)
        return False


def clean_date(cfg, work_date, dry_run=False):
    print("Cleaning %s" % work_date)
    # Raw clips for this date that are processed/posted.
    try:
        media = fetch_rows(cfg, "production_media",
                           "work_date=eq.%s&select=id,bucket,storage_path,status" % work_date)
    except Exception as e:
        print("  could not fetch media: %s" % e, file=sys.stderr)
        media = []
    for m in media:
        status = m.get("status")
        path = m.get("storage_path")
        bucket = m.get("bucket", "rbf-production-clips")
        if not path:
            continue
        # Delete raw clips once processed (status posted/failed/archived) — never 'uploaded'/'processing'.
        if status in ("posted", "failed", "archived", "deleted"):
            ok = delete_storage_object(cfg, bucket, path, dry_run=dry_run)
            if ok:
                patch_row(cfg, "production_media", m["id"],
                          {"storage_path": None, "status": "archived" if status != "deleted" else "deleted"},
                          dry_run=dry_run)
    # Final videos that have been posted.
    try:
        posts = fetch_rows(cfg, "social_posts",
                           "work_date=eq.%s&select=id,final_path,status" % work_date)
    except Exception as e:
        print("  could not fetch posts: %s" % e, file=sys.stderr)
        posts = []
    for p in posts:
        for field, subpath in (("final_path", None), ("thumbnail_path", "thumbs")):
            path = p.get(field)
            if not path:
                continue
            if p.get("status") in ("posted", "failed", "skipped"):
                ok = delete_storage_object(cfg, "rbf-production-final", path, dry_run=dry_run)
                if ok:
                    patch_row(cfg, "social_posts", p["id"], {field: None}, dry_run=dry_run)
    print("  done")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="work_date (YYYY-MM-DD) to clean")
    parser.add_argument("--all-posted", action="store_true", help="clean every date that has posted rows")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--config", default=None)
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    if not cfg.get("supabase_url") or not cfg.get("supabase_anon_key"):
        print("Missing config. Set RBF_SUPABASE_URL / RBF_SUPABASE_ANON_KEY or bridge/config.json.",
              file=sys.stderr)
        return 2

    if args.all_posted:
        try:
            rows = fetch_rows(cfg, "social_posts", "status=eq.posted&select=work_date")
        except Exception as e:
            print("could not fetch posted dates: %s" % e, file=sys.stderr)
            return 1
        dates = sorted({r["work_date"] for r in rows})
        for d in dates:
            clean_date(cfg, d, dry_run=args.dry_run)
        return 0

    if not args.date:
        print("Provide --date or --all-posted", file=sys.stderr)
        return 2
    clean_date(cfg, args.date, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())