#!/usr/bin/env python3
"""Post a Reel to Instagram via the Instagram Graph API (Instagram Login).

Uses the Instagram Login API (graph.instagram.com), which does not require a
Facebook Page. Requires an Instagram Professional account and an access token
with instagram_content_publish permission.
"""
import json
import os
import time
import urllib.parse
import urllib.request

GRAPH = "https://graph.instagram.com/v19.0"


def _post(path, params):
    data = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(GRAPH + path, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get(path, params):
    qs = urllib.parse.urlencode(params)
    req = urllib.request.Request(GRAPH + path + "?" + qs)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def refresh_access_token(access_token):
    """Refresh a long-lived Instagram token (must be >= 24h old, not expired)."""
    url = "https://graph.instagram.com/refresh_access_token?" + urllib.parse.urlencode({
        "grant_type": "ig_refresh_token",
        "access_token": access_token,
    })
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            j = json.loads(resp.read().decode("utf-8"))
        if "access_token" in j:
            return j["access_token"]
    except Exception:
        pass
    return access_token  # fall back to existing token


def create_reels_container(ig_user_id, access_token, video_url, caption):
    params = {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "share_to_feed": "true",
        "access_token": access_token,
    }
    res = _post("/%s/media" % ig_user_id, params)
    if "id" not in res:
        raise RuntimeError("IG container create failed: %s" % res)
    return res["id"]


def wait_for_container(container_id, access_token, timeout=300, interval=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        res = _get("/%s" % container_id, {"fields": "status_code,status", "access_token": access_token})
        code = res.get("status_code")
        if code == "FINISHED":
            return True
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError("IG container %s: %s" % (code, res.get("status")))
        time.sleep(interval)
    raise RuntimeError("IG container timed out")


def publish_container(ig_user_id, access_token, container_id):
    res = _post("/%s/media_publish" % ig_user_id, {
        "creation_id": container_id,
        "access_token": access_token,
    })
    if "id" not in res:
        raise RuntimeError("IG publish failed: %s" % res)
    return res["id"]


def get_permalink(media_id, access_token):
    try:
        res = _get("/%s" % media_id, {"fields": "permalink", "access_token": access_token})
        return res.get("permalink")
    except Exception:
        return None


def post_reel(ig_user_id, access_token, video_url, caption):
    # Refresh token if possible (keeps it from expiring).
    new_token = refresh_access_token(access_token)
    token_changed = new_token != access_token
    access_token = new_token
    container_id = create_reels_container(ig_user_id, access_token, video_url, caption)
    wait_for_container(container_id, access_token)
    media_id = publish_container(ig_user_id, access_token, container_id)
    permalink = get_permalink(media_id, access_token)
    return media_id, permalink, access_token if token_changed else None
EOF