#!/usr/bin/env python3
"""Post a video to TikTok via the Content Posting API (direct post)."""
import json
import os
import urllib.request
import urllib.parse

API_BASE = "https://open.tiktokapis.com/v2"


def refresh_access_token(client_key, client_secret, refresh_token):
    """Exchange a refresh token for a new access token."""
    url = API_BASE + "/oauth/token/"
    data = urllib.parse.urlencode({
        "client_key": client_key,
        "client_secret": client_secret,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        j = json.loads(resp.read().decode("utf-8"))
    if "access_token" not in j:
        raise RuntimeError("TikTok token refresh failed: %s" % j)
    return j["access_token"], j.get("refresh_token", refresh_token)


def init_direct_post(access_token, title, privacy_level="PUBLIC_TO_EVERYONE"):
    """Initialize a direct post upload. Returns (publish_id, upload_url)."""
    url = API_BASE + "/post/publish/video/init/"
    payload = {
        "post_info": {
            "title": title[:2200],
            "privacy_level": privacy_level,
            "disable_duet": False,
            "disable_comment": False,
            "disable_stitch": False,
            "video_cover_timestamp_ms": 1000,
        },
        "source_info": {
            "source": "FILE_UPLOAD",
        },
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Authorization": "Bearer " + access_token,
        "Content-Type": "application/json; charset=UTF-8",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        j = json.loads(resp.read().decode("utf-8"))
    if "data" not in j or "publish_id" not in j["data"]:
        raise RuntimeError("TikTok init failed: %s" % j)
    publish_id = j["data"]["publish_id"]
    upload_url = j["data"].get("upload_url")
    return publish_id, upload_url


def upload_video(upload_url, video_path):
    """Upload the video file to TikTok's upload URL (single PUT)."""
    size = os.path.getsize(video_path)
    with open(video_path, "rb") as f:
        data = f.read()
    req = urllib.request.Request(upload_url, data=data, method="PUT", headers={
        "Content-Type": "video/mp4",
        "Content-Length": str(size),
        "Content-Range": "bytes 0-%d/%d" % (size - 1, size),
    })
    with urllib.request.urlopen(req, timeout=600) as resp:
        return resp.status


def check_status(access_token, publish_id, timeout=300, interval=5):
    """Poll publish status until complete."""
    import time
    url = API_BASE + "/post/publish/status/fetch/"
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = json.dumps({"publish_id": publish_id}).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST", headers={
            "Authorization": "Bearer " + access_token,
            "Content-Type": "application/json; charset=UTF-8",
        })
        with urllib.request.urlopen(req, timeout=30) as resp:
            j = json.loads(resp.read().decode("utf-8"))
        status = j.get("data", {}).get("status")
        if status in ("PUBLISH_COMPLETE", "FAILED"):
            if status == "FAILED":
                raise RuntimeError("TikTok publish failed: %s" % j)
            return True
        time.sleep(interval)
    raise RuntimeError("TikTok publish timed out")


def post_video(client_key, client_secret, refresh_token, video_path, title):
    access_token, new_refresh = refresh_access_token(client_key, client_secret, refresh_token)
    publish_id, upload_url = init_direct_post(access_token, title)
    upload_video(upload_url, video_path)
    check_status(access_token, publish_id)
    # TikTok doesn't return a permalink easily; construct from publish_id
    url = "https://www.tiktok.com/@%s/video/%s" % (os.environ.get("RBF_TIKTOK_USERNAME", ""), publish_id)
    return publish_id, url, new_refresh
EOF