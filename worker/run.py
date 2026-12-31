#!/usr/bin/env python3
"""RBF Daily Production — social media pipeline entry point (scaffold).

Phase 2+ will implement: collect clips -> ffmpeg edit -> post to IG/YT.
This scaffold currently:
  * reports which clips exist for a date
  * optionally runs retention cleanup (aggressive deletion) in dry-run/real mode

Usage:
  python worker/run.py --date 2026-12-30 --dry-run
  python worker/run.py --date 2026-12-30 --report
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "worker"))
sys.path.insert(0, os.path.join(HERE, "bridge"))


def load_config(path=None):
    # Try the bridge loader if available (dev machine).
    try:
        import poll_submissions as bridge
        return bridge.load_config(path or os.path.join(HERE, "bridge", "config.json"))
    except Exception:
        pass
    # Fall back to env vars (production VM).
    cfg = {}
    env_map = {
        "supabase_url": "RBF_SUPABASE_URL",
        "supabase_anon_key": "RBF_SUPABASE_ANON_KEY",
        "output_dir": "RBF_OUTPUT_DIR",
        "state_file": "RBF_STATE_FILE",
        "bridge_token": "RBF_BRIDGE_TOKEN",
    }
    for key, env in env_map.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    cfg["page_size"] = int(os.environ.get("RBF_PAGE_SIZE", "1000"))
    cfg["lookback_hours"] = int(os.environ.get("RBF_LOOKBACK_HOURS", "720"))
    return cfg


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, help="work_date YYYY-MM-DD")
    parser.add_argument("--dry-run", action="store_true", help="do not delete or post; report only")
    parser.add_argument("--report", action="store_true", help="print clip inventory for the date")
    parser.add_argument("--process", action="store_true", help="run ffmpeg processing (Phase 2)")
    parser.add_argument("--post", action="store_true", help="post the final video to social platforms (Phase 3)")
    parser.add_argument("--all-pending", action="store_true", help="post every pending/pending_approval row past its hold")
    parser.add_argument("--approve", action="store_true", help="bypass approval gate")
    parser.add_argument("--force", action="store_true", help="re-post even if already posted")
    parser.add_argument("--platforms", default="instagram,youtube", help="comma-separated platforms")
    parser.add_argument("--cleanup", action="store_true", help="run retention cleanup after processing")
    parser.add_argument("--config", default=None)
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    if not cfg.get("supabase_url") or not cfg.get("supabase_anon_key"):
        print("Missing config (RBF_SUPABASE_URL / RBF_SUPABASE_ANON_KEY or bridge/config.json).",
              file=sys.stderr)
        return 2

    # Fetch media for the date.
    import urllib.request
    url = cfg["supabase_url"].rstrip("/") + "/rest/v1/production_media?work_date=eq.%s&select=id,status,storage_path,duration_sec,size_bytes,employee_code" % args.date
    headers = {
        "apikey": cfg["supabase_anon_key"],
        "Authorization": "Bearer " + (os.environ.get("RBF_SERVICE_ROLE_KEY") or cfg["supabase_anon_key"]),
        "Accept": "application/json",
        "Accept-Profile": "rbf",
    }
    if cfg.get("bridge_token"):
        headers["x-bridge-token"] = cfg["bridge_token"]
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            media = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print("could not fetch media: %s" % e, file=sys.stderr)
        media = []

    total_dur = sum((m.get("duration_sec") or 0) for m in media)
    print("Date %s: %d clip(s), total %.1fs" % (args.date, len(media), total_dur))
    for m in media:
        print("  - %s  %s  %.1fs  %s bytes  status=%s" % (
            m.get("id"), m.get("employee_code"), m.get("duration_sec") or 0,
            m.get("size_bytes") or 0, m.get("status")))

    if args.dry_run:
        print("[dry-run] no processing, posting, or deletion performed.")
    if args.process:
        import process
        style = process.load_style()
        if not process.have_ffmpeg():
            print("ffmpeg/ffprobe not found. Install ffmpeg on this machine (e.g. apt install ffmpeg) "
                  "or set FFMPEG_BIN/FFPROBE_BIN.", file=sys.stderr)
            return 3
        try:
            process.run_date(cfg, args.date, style, dry_run=args.dry_run)
        except Exception as e:
            print("processing failed: %s" % e, file=sys.stderr)
            return 1

    if args.post or args.all_pending:
        import posting
        import process as _p
        style = _p.load_style()
        platforms = [p.strip() for p in args.platforms.split(",") if p.strip()]
        try:
            if args.all_pending:
                posting.post_all_pending(cfg, style, platforms,
                                       dry_run=args.dry_run, force=args.force,
                                       auto_approve=args.approve)
            else:
                posting.post_date(cfg, args.date, style, platforms,
                                  dry_run=args.dry_run, force=args.force,
                                  auto_approve=args.approve)
        except Exception as e:
            print("posting failed: %s" % e, file=sys.stderr)
            return 1

    if args.cleanup:
        import retention
        retention.clean_date(cfg, args.date, dry_run=args.dry_run)

    if not args.process and not args.post:
        print("NOTE: pass --process to run ffmpeg editing; --post to publish. IG/YT posting is Phase 3.")
    return 0


if __name__ == "__main__":
    sys.exit(main())