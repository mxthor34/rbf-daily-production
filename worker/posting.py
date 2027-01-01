#!/usr/bin/env python3
"""Orchestrate posting a day's final video to Instagram + YouTube."""
import json
import os
import sys
import tempfile
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "worker"))
sys.path.insert(0, os.path.join(HERE, "bridge"))

import process


def fetch_production_stats(cfg, work_date):
    """Aggregate eggs/feed/labor for caption. Returns dict."""
    import urllib.request
    url = cfg["supabase_url"].rstrip("/") + "/rest/v1/daily_production?work_date=eq.%s&select=eggs_collected,broiler_feed_lbs,layer_feed_lbs,broiler_labor_hours,layer_labor_hours,egg_wash_pack_hours" % work_date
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
            rows = json.loads(resp.read().decode("utf-8"))
    except Exception:
        rows = []
    eggs = sum((r.get("eggs_collected") or 0) for r in rows)
    feed = sum((r.get("broiler_feed_lbs") or 0) + (r.get("layer_feed_lbs") or 0) for r in rows)
    labor = sum((r.get("broiler_labor_hours") or 0) + (r.get("layer_labor_hours") or 0) + (r.get("egg_wash_pack_hours") or 0) for r in rows)
    return {"eggs": eggs, "feed": round(feed, 1), "labor": round(labor, 1), "reporters": len(rows)}


def fetch_post_rows(cfg, work_date):
    import urllib.request, json
    url = cfg["supabase_url"].rstrip("/") + "/rest/v1/social_posts?work_date=eq.%s&select=*" % work_date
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
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return []


def update_post_row(cfg, post_id, patch):
    import urllib.request, json
    url = cfg["supabase_url"].rstrip("/") + "/rest/v1/social_posts?id=eq.%s" % post_id
    data = json.dumps(patch).encode("utf-8")
    headers = {
        "apikey": cfg["supabase_anon_key"],
        "Authorization": "Bearer " + (os.environ.get("RBF_SERVICE_ROLE_KEY") or cfg["supabase_anon_key"]),
        "Content-Type": "application/json",
        "Accept-Profile": "rbf",
        "Content-Profile": "rbf",
    }
    req = urllib.request.Request(url, data=data, headers=headers, method="PATCH")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status in (200, 204)
    except Exception as e:
        print("  patch failed: %s" % e, file=sys.stderr)
        return False


def julian_date(work_date):
    """Return a 5-digit Julian date string (YYDDD) for a YYYY-MM-DD date."""
    from datetime import date
    d = date.fromisoformat(work_date[:10])
    return "%02d%03d" % (d.year % 100, d.timetuple().tm_yday)


def build_caption(style, work_date, stats):
    tpl = style.get("caption_template", "Daily production log — {date}.")
    caption = tpl.format(date=work_date, eggs=stats["eggs"], feed=stats["feed"], labor=stats.get("labor", ""))
    store_link = style.get("store_link")
    tags = " ".join(style.get("hashtags", []))
    if store_link:
        caption = caption + "\n\nFARM STORE:\n" + store_link
    if tags:
        caption = caption + "\n\n" + tags
    return caption


def post_date(cfg, work_date, style, platforms, dry_run=False, force=False, auto_approve=False):
    require_approval = os.environ.get("RBF_REQUIRE_APPROVAL", "1") == "1"

    # Random delay to look less like a clockwork bot (configurable).
    if not dry_run:
        import random, time
        lo = int(os.environ.get("RBF_POST_DELAY_MIN", "60"))
        hi = int(os.environ.get("RBF_POST_DELAY_MAX", "300"))
        delay = random.randint(lo, hi)
        print("  waiting %ds before posting (anti-bot delay)..." % delay)
        time.sleep(delay)

    rows = fetch_post_rows(cfg, work_date)
    if not rows:
        print("No social_posts rows for %s — run --process first." % work_date)
        return False

    stats = fetch_production_stats(cfg, work_date)
    caption = build_caption(style, work_date, stats)
    title = "chicken farm log %s" % julian_date(work_date)

    # Approval gate / 24-hour hold.
    hold_hours = style.get("hold_before_post_hours", 24)
    for r in rows:
        if r.get("status") == "posted" and not force:
            continue
        if r.get("status") in ("pending_approval", "pending"):
            # Enforce hold window unless forced.
            if not force:
                created = r.get("created_at")
                if created:
                    try:
                        from datetime import datetime, timezone, timedelta
                        ct = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
                        if datetime.now(timezone.utc) < ct + timedelta(hours=hold_hours):
                            remaining = (ct + timedelta(hours=hold_hours) - datetime.now(timezone.utc)).total_seconds() / 3600.0
                            print("  %s: holding for %.1f more hours (24h hold). Use --force to bypass." % (r.get("platform"), remaining))
                            return False
                    except Exception:
                        pass
            if r.get("status") == "pending_approval" and not (auto_approve or force):
                print("  %s: pending approval. Re-run with --approve to post." % r.get("platform"))
                return False

    for platform in platforms:
        row = next((r for r in rows if r.get("platform") == platform), None)
        if not row:
            print("  no row for platform %s" % platform)
            continue
        if row.get("status") == "posted" and not force:
            print("  %s already posted (%s)" % (platform, row.get("external_url")))
            continue
        final_path = row.get("final_path")
        if not final_path:
            print("  %s: no final_path (already deleted?) — cannot post." % platform)
            continue

        # Download final video.
        tmpdir = tempfile.mkdtemp(prefix="rbf-post-")
        video_path = os.path.join(tmpdir, "final.mp4")
        # download manually:
        import urllib.request
        url = cfg["supabase_url"].rstrip("/") + "/storage/v1/object/rbf-production-final/" + final_path
        headers = {"apikey": cfg["supabase_anon_key"],
                   "Authorization": "Bearer " + (os.environ.get("RBF_SERVICE_ROLE_KEY") or cfg["supabase_anon_key"])}
        if cfg.get("bridge_token"):
            headers["x-bridge-token"] = cfg["bridge_token"]
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=120) as resp, open(video_path, "wb") as f:
                import shutil
                shutil.copyfileobj(resp, f)
        except Exception as e:
            print("  download final failed: %s" % e, file=sys.stderr)
            continue

        if dry_run:
            print("  [dry-run] would post to %s: %s" % (platform, video_path))
            continue

        update_post_row(cfg, row["id"], {"status": "processing"})

        try:
            if platform == "instagram":
                import post_instagram
                # instagrapi posts from a local file, not a URL.
                media_id, permalink, _ = post_instagram.post_reel(video_path, caption)
                update_post_row(cfg, row["id"], {
                    "status": "posted",
                    "external_id": media_id,
                    "external_url": permalink or "",
                    "posted_at": datetime.now(timezone.utc).isoformat(),
                })
                print("  instagram posted: %s" % (permalink or media_id))
            elif platform == "youtube":
                import post_youtube
                cid = os.environ.get("RBF_YT_CLIENT_ID")
                csec = os.environ.get("RBF_YT_CLIENT_SECRET")
                rtok = os.environ.get("RBF_YT_REFRESH_TOKEN")
                if not (cid and csec and rtok):
                    raise RuntimeError("Missing RBF_YT_CLIENT_ID / RBF_YT_CLIENT_SECRET / RBF_YT_REFRESH_TOKEN")
                yt_privacy = style.get("platforms", {}).get("youtube", {}).get("privacy", "public")
                tags = style.get("hashtags", [])
                video_id, url = post_youtube.post_video(cid, csec, rtok, video_path, title, caption, tags, privacy=yt_privacy)
                update_post_row(cfg, row["id"], {
                    "status": "posted",
                    "external_id": video_id,
                    "external_url": url,
                    "posted_at": datetime.now(timezone.utc).isoformat(),
                })
                print("  youtube posted: %s" % url)
            elif platform == "tiktok":
                import post_tiktok
                ckey = os.environ.get("RBF_TT_CLIENT_KEY")
                csec = os.environ.get("RBF_TT_CLIENT_SECRET")
                rtok = os.environ.get("RBF_TT_REFRESH_TOKEN")
                if not (ckey and csec and rtok):
                    raise RuntimeError("Missing RBF_TT_CLIENT_KEY / RBF_TT_CLIENT_SECRET / RBF_TT_REFRESH_TOKEN")
                privacy = style.get("platforms", {}).get("tiktok", {}).get("privacy_level", "PUBLIC_TO_EVERYONE")
                pub_id, url, new_refresh = post_tiktok.post_video(ckey, csec, rtok, video_path, caption)
                if new_refresh and new_refresh != rtok:
                    # Persist refreshed token.
                    try:
                        env_path = os.environ.get("RBF_ENV_FILE", "/home/hambeen/rbf-pipeline.env")
                        if os.path.exists(env_path):
                            lines = open(env_path).read().splitlines()
                            out = []
                            for ln in lines:
                                if ln.startswith("RBF_TT_REFRESH_TOKEN="):
                                    out.append("RBF_TT_REFRESH_TOKEN=" + new_refresh)
                                else:
                                    out.append(ln)
                            open(env_path, "w").write("\n".join(out) + "\n")
                            os.chmod(env_path, 0o600)
                    except Exception:
                        pass
                update_post_row(cfg, row["id"], {
                    "status": "posted",
                    "external_id": pub_id,
                    "external_url": url,
                    "posted_at": datetime.now(timezone.utc).isoformat(),
                })
                print("  tiktok posted: %s" % url)
        except Exception as e:
            print("  %s failed: %s" % (platform, e), file=sys.stderr)
            update_post_row(cfg, row["id"], {"status": "failed", "error": str(e)})
            continue

    print("Done. Run retention to delete posted finals: python worker/retention.py --date %s" % work_date)
    return True


def post_all_pending(cfg, style, platforms, dry_run=False, force=False, auto_approve=False):
    """Post every pending/pending_approval row that is past its 24h hold."""
    import urllib.request, json
    url = cfg["supabase_url"].rstrip("/") + "/rest/v1/social_posts?status=in.(pending,pending_approval)&select=*"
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
            rows = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print("could not fetch pending rows: %s" % e, file=sys.stderr)
        return False

    dates = sorted({r.get("work_date") for r in rows if r.get("work_date")})
    if not dates:
        print("No pending posts.")
        return True
    print("Pending dates: %s" % dates)
    for d in dates:
        post_date(cfg, d, style, platforms, dry_run=dry_run, force=force, auto_approve=auto_approve)
    return True