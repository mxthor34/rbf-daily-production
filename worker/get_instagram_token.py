#!/usr/bin/env python3
"""Obtain an Instagram (Login API) long-lived access token + IG user ID.

No Facebook Page required. Requires an Instagram Professional account and a
Meta Developer app with the Instagram product added.

Usage:
  RBF_IG_APP_ID=... RBF_IG_APP_SECRET=... python3 worker/get_instagram_token.py

It opens your browser to Instagram's consent screen, captures the redirect on
http://localhost:8099, exchanges the code for a short-lived token, then for a
long-lived token (60 days), and prints your IG user ID + token.
"""
import http.server
import json
import os
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser

APP_ID = os.environ.get("RBF_IG_APP_ID")
APP_SECRET = os.environ.get("RBF_IG_APP_SECRET")
PORT = int(os.environ.get("RBF_OAUTH_PORT", "8099"))
REDIRECT = "http://localhost:%d/callback" % PORT
SCOPES = "instagram_basic,instagram_content_publish"
AUTH_URL = "https://api.instagram.com/oauth/authorize"
TOKEN_URL = "https://api.instagram.com/oauth/access_token"
LONG_LIVED_URL = "https://graph.instagram.com/access_token"

if not APP_ID or not APP_SECRET:
    print("Set RBF_IG_APP_ID and RBF_IG_APP_SECRET first.", file=sys.stderr)
    sys.exit(2)

result = {"code": None, "error": None}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        qs = urllib.parse.parse_qs(parsed.query)
        if "error" in qs:
            result["error"] = qs["error"][0]
        elif "code" in qs:
            result["code"] = qs["code"][0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><body><h2>You can close this tab.</h2></body></html>")

    def log_message(self, *args):
        pass


def exchange_code(code):
    data = urllib.parse.urlencode({
        "client_id": APP_ID,
        "client_secret": APP_SECRET,
        "grant_type": "authorization_code",
        "redirect_uri": REDIRECT,
        "code": code,
    }).encode("utf-8")
    req = urllib.request.Request(TOKEN_URL, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_long_lived(short_token):
    url = LONG_LIVED_URL + "?" + urllib.parse.urlencode({
        "grant_type": "ig_exchange_token",
        "client_secret": APP_SECRET,
        "access_token": short_token,
    })
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_user_id(token):
    url = "https://graph.instagram.com/me?fields=id,username&access_token=" + urllib.parse.quote(token)
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    params = {
        "client_id": APP_ID,
        "redirect_uri": REDIRECT,
        "scope": SCOPES,
        "response_type": "code",
    }
    auth_url = AUTH_URL + "?" + urllib.parse.urlencode(params)
    print("Opening browser for Instagram consent...")
    print("If it does not open, visit:\n  " + auth_url + "\n")
    webbrowser.open(auth_url)

    httpd = http.server.HTTPServer(("localhost", PORT), Handler)
    while result["code"] is None and result["error"] is None:
        httpd.handle_request()
    httpd.server_close()

    if result["error"]:
        print("Authorization failed: " + result["error"], file=sys.stderr)
        sys.exit(1)
    code = result["code"]
    print("Got authorization code. Exchanging for tokens...")

    short = exchange_code(code)
    if "access_token" not in short:
        print("Short-lived token exchange failed: " + json.dumps(short), file=sys.stderr)
        sys.exit(1)
    print("Short-lived token OK.")

    longlived = get_long_lived(short["access_token"])
    if "access_token" not in longlived:
        print("Long-lived token exchange failed: " + json.dumps(longlived), file=sys.stderr)
        sys.exit(1)

    token = longlived["access_token"]
    expires_in = longlived.get("expires_in", "unknown")
    user = get_user_id(token)
    ig_user_id = user.get("id")
    username = user.get("username")

    print("\nSUCCESS. Save these:")
    print("  RBF_IG_USER_ID=%s" % ig_user_id)
    print("  RBF_IG_ACCESS_TOKEN=%s" % token)
    if username:
        print("  (Instagram username: @%s)" % username)
    print("\nToken expires in %s seconds (~%s days)." % (expires_in, int(expires_in)//86400 if isinstance(expires_in, int) else expires_in))
    print("\nFull response (for debugging):")
    print(json.dumps({"user": user, "expires_in": expires_in}, indent=2))


if __name__ == "__main__":
    main()
EOF