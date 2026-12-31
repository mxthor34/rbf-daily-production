#!/usr/bin/env python3
"""Health check for the RBF social media pipeline (disk + queue depth)."""
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "bridge"))

def main():
    cfg = {}
    try:
        import poll_submissions as bridge
        cfg = bridge.load_config(os.path.join(HERE, "bridge", "config.json"))
    except Exception:
        pass
    if not cfg:
        for key, env in (("supabase_url", "RBF_SUPABASE_URL"),
                         ("supabase_anon_key", "RBF_SUPABASE_ANON_KEY"),
                         ("bridge_token", "RBF_BRIDGE_TOKEN")):
            if os.environ.get(env):
                cfg[key] = os.environ[env]

    # Disk usage of the workspace/VM temp area.
    total, used, free = shutil.disk_usage(HERE)
    print("disk: total=%.1fGB used=%.1fGB free=%.1fGB" % (total/1e9, used/1e9, free/1e9))

    if not cfg.get("supabase_url") or not cfg.get("supabase_anon_key"):
        print("config missing; skipping queue checks")
        return 0

    import urllib.request
    def fetch(table, q):
        url = cfg["supabase_url"].rstrip("/") + "/rest/v1/" + table + "?" + q
        headers = {"apikey": cfg["supabase_anon_key"],
                   "Authorization": "Bearer " + (os.environ.get("RBF_SERVICE_ROLE_KEY") or cfg["supabase_anon_key"]),
                   "Accept": "application/json", "Accept-Profile": "rbf"}
        if cfg.get("bridge_token"):
            headers["x-bridge-token"] = cfg["bridge_token"]
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    try:
        media = fetch("production_media", "status=in.(uploaded,processing)&select=id")
        print("media queue (uploaded/processing): %d" % len(media))
    except Exception as e:
        print("media queue check failed: %s" % e)
    try:
        posts = fetch("social_posts", "status=in.(pending,pending_approval,failed)&select=id,status")
        from collections import Counter
        print("social_posts: %s" % dict(Counter(p.get("status") for p in posts)))
    except Exception as e:
        print("social_posts check failed: %s" % e)

    # Warn if free disk < 5GB.
    if free < 5 * 1e9:
        print("WARNING: low disk space (<5GB free)", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
EOF