#!/usr/bin/env python3
"""Post a Reel to Instagram using the unofficial instagrapi library.

WARNING: This uses Instagram's private/internal API, which is not officially
supported. It can break when Instagram updates and may risk account suspension.
Use at your own risk.

Requires instagrapi (installed in the worker venv). Credentials via env:
  RBF_IG_USERNAME, RBF_IG_PASSWORD (and optionally RBF_IG_2FA_CODE).
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# Find instagrapi in the worker venv if running with system python.
for _candidate in (
    os.path.join(HERE, "..", "venv", "lib", "python3.14", "site-packages"),
    os.path.join(HERE, "..", "venv", "lib", "python3.13", "site-packages"),
    os.path.join(HERE, "..", "venv", "lib", "python3.12", "site-packages"),
):
    if os.path.isdir(_candidate) and _candidate not in sys.path:
        sys.path.insert(0, _candidate)

try:
    from instagrapi import Client
    from instagrapi.exceptions import LoginRequired, TwoFactorRequired
except Exception as e:
    raise RuntimeError("instagrapi not available (run with the worker venv python): %s" % e)


SESSION_FILE = os.environ.get("RBF_IG_SESSION_FILE", os.path.join(HERE, "..", "ig_session.json"))


def _load_session(cl):
    if os.path.exists(SESSION_FILE):
        try:
            cl.load_settings(SESSION_FILE)
            return True
        except Exception:
            return False
    return False


def _save_session(cl):
    try:
        cl.dump_settings(SESSION_FILE)
    except Exception as e:
        print("  could not save IG session: %s" % e, file=sys.stderr)


def login():
    username = os.environ.get("RBF_IG_USERNAME")
    password = os.environ.get("RBF_IG_PASSWORD")
    if not username or not password:
        raise RuntimeError("Missing RBF_IG_USERNAME / RBF_IG_PASSWORD")

    cl = Client()
    _load_session(cl)

    # Try to reuse session.
    try:
        cl.get_timeline_feed()  # lightweight check
        return cl
    except LoginRequired:
        pass
    except Exception:
        pass

    # Fresh login.
    try:
        code = os.environ.get("RBF_IG_2FA_CODE")
        if code:
            cl.login(username, password, verification_code=code)
        else:
            cl.login(username, password)
    except TwoFactorRequired:
        # Prompt for code if running interactively.
        code = input("Enter 2FA code: ").strip()
        cl.login(username, password, verification_code=code)
    except Exception as e:
        # Last resort: try login with verification_code=None
        raise RuntimeError("IG login failed: %s" % e)

    _save_session(cl)
    return cl


def post_reel(video_path, caption):
    cl = login()
    media = cl.clip_upload(video_path, caption)
    media_id = str(media.id) if hasattr(media, "id") else str(media)
    code = getattr(media, "code", None)
    permalink = ("https://www.instagram.com/reel/%s/" % code) if code else None
    return media_id, permalink, None  # no token refresh needed


def create_reels_container(*a, **k):
    raise NotImplementedError("instagrapi posts directly; no container step")

def wait_for_container(*a, **k):
    return True

def publish_container(*a, **k):
    raise NotImplementedError

def get_permalink(media_id, access_token=None):
    return None
EOF