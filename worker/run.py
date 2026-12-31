#!/usr/bin/env python3
"""RBF Daily Production — social media pipeline entry point.

Usage:
  python worker/run.py --date 2026-12-30 --dry-run            # report + process dry-run
  python worker/run.py --date 2026-12-30 --process            # process (edit + upload final)
  python worker/run.py --date 2026-12-30 --post --approve     # post a specific day
  python worker/run.py --all-pending --post --approve          # post every pending row past 24h hold
  python worker/run.py --date 2026-12-30 --process --cleanup  # process + delete raw clips
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "worker"))
sys.path.insert(0, os.path.join(HERE, "bridge"))


def load_config(path=None):
    try:
        import poll_submissions as bridge
        return bridge.load_config(path or os.path.join(HERE, "bridge", "config.json"))
    except Exception:
        pass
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
    parser.add_argument("--date", help="work_date YYYY-MM-DD (required unless --all-pending)")
    parser.add_argument("--all-pending", action="store_true", help="post every pending/pending_approval row past its hold")
    parser.add_argument("--dry-run", action="store_true", help="do not delete or post; report only")
    parser.add_argument("--report", action="store_true", help="print clip inventory for the date")
    parser.add_argument("--process", action="store_true", help="run ffmpeg processing (Phase 2)")
    parser.add_argument("--post", action="store_true", help="post the final video to social platforms (Phase 3)")
    parser.add_argument("--approve", action="store_true", help="bypass approval gate")
    parser.add_argument("--force", action="store_true", help="re-post even if already posted")
    parser.add_argument("--platforms", default="instagram,youtube", help="comma-separated platforms")
    parser.add_argument("--cleanup", action="store_true", help="run retention cleanup after processing")
    parser.add_argument("--config", default=None)
    args = parser.parse_args(argv)

    if not args.all_pending and not args.date:
        parser.error("--date is required unless --all-pending is used")

    cfg = load_config(args.config)
    if not cfg.get("supabase_url") or not cfg.get("supabase_anon_key"):
        print("Missing config (RBF_SUPABASE_URL / RBF_SUPABASE_ANON_KEY or bridge/config.json).",
              file=sys.stderr)
        return 2

    media = []
    if args.date:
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

    if args.dry_run and args.date:
        print("[dry-run] no processing, posting, or deletion performed.")

    if args.process and args.date:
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
                if not args.date:
                    parser.error("--date is required for --post (or use --all-pending)")
                posting.post_date(cfg, args.date, style, platforms,
                                  dry_run=args.dry_run, force=args.force,
                                  auto_approve=args.approve)
        except Exception as e:
            print("posting failed: %s" % e, file=sys.stderr)
            return 1

    if args.cleanup and args.date:
        import retention
        retention.clean_date(cfg, args.date, dry_run=args.dry_run)

    if not args.process and not args.post and not args.all_pending and not args.report:
        print("NOTE: pass --process to run ffmpeg editing; --post/--all-pending to publish.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
EOF