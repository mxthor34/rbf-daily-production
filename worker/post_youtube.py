#!/usr/bin/env python3
"""Upload a video to YouTube via the Data API v3 resumable upload protocol."""
import json
import os
import urllib.request
import urllib.parse


TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_INIT_URL = "https://www.googleapis.com/upload/youtube/v3/videos"


def refresh_access_token(client_id, client_secret, refresh_token):
    data = urllib.parse.urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }).encode("utf-8")
    req = urllib.request.Request(TOKEN_URL, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        j = json.loads(resp.read().decode("utf-8"))
    if "access_token" not in j:
        raise RuntimeError("YT token refresh failed: %s" % j)
    return j["access_token"]


def resumable_upload(access_token, video_path, title, description, tags, privacy="public", category_id="22"):
    size = os.path.getsize(video_path)
    metadata = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": tags,
            "categoryId": category_id,
        },
        "status": {"privacyStatus": privacy},
    }
    init_headers = {
        "Authorization": "Bearer " + access_token,
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": "video/mp4",
        "X-Upload-Content-Length": str(size),
    }
    init_data = json.dumps(metadata).encode("utf-8")
    init_url = UPLOAD_INIT_URL + "?uploadType=resumable&part=snippet,status"
    req = urllib.request.Request(init_url, data=init_data, headers=init_headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        upload_url = resp.headers.get("Location")
    if not upload_url:
        raise RuntimeError("YT resumable init did not return Location")

    # PUT the bytes.
    with open(video_path, "rb") as f:
        video_data = f.read()
    put_headers = {
        "Authorization": "Bearer " + access_token,
        "Content-Type": "video/mp4",
        "Content-Length": str(size),
    }
    req = urllib.request.Request(upload_url, data=video_data, headers=put_headers, method="PUT")
    with urllib.request.urlopen(req, timeout=600) as resp:
        j = json.loads(resp.read().decode("utf-8"))
    if "id" not in j:
        raise RuntimeError("YT upload failed: %s" % j)
    video_id = j["id"]
    url = "https://www.youtube.com/watch?v=" + video_id
    return video_id, url


def post_video(client_id, client_secret, refresh_token, video_path, title, description, tags, privacy="public", category_id="22"):
    access_token = refresh_access_token(client_id, client_secret, refresh_token)
    return resumable_upload(access_token, video_path, title, description, tags, privacy, category_id)
