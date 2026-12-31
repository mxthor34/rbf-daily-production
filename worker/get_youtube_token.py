#!/usr/bin/env python3
"""Obtain a YouTube refresh token via a local OAuth flow (no Playground needed).

Usage:
  RBF_YT_CLIENT_ID=... RBF_YT_CLIENT_SECRET=... python3 worker/get_youtube_token.py

It opens your browser to Google's consent screen, captures the redirect on
http://localhost:8099, and exchanges the code for a refresh token.
"""
import http.server
import json
import os
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser

CLIENT_ID = os.environ.get("RBF_YT_CLIENT_ID")
CLIENT_SECRET = os.environ.get("RBF_YT_CLIENT_SECRET")
PORT = int(os.environ.get("RBF_OAUTH_PORT", "8099"))
REDIRECT = "http://localhost:%d/callback" % PORT
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube"
TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"

if not CLIENT_ID or not CLIENT_SECRET:
    print("Set RBF_YT_CLIENT_ID and RBF_YT_CLIENT_SECRET first.", file=sys.stderr)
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


def main():
    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": SCOPES,
        "access_type": "offline",
        "prompt": "consent",
    }
    auth_url = AUTH_URL + "?" + urllib.parse.urlencode(params)
    print("Opening browser for Google consent...")
    print("If it does not open, visit:\n  " + auth_url + "\n")
    webbrowser.open(auth_url)

    httpd = http.server.HTTPServer(("localhost", PORT), Handler)
    # Wait for one callback.
    while result["code"] is None and result["error"] is None:
        httpd.handle_request()
    httpd.server_close()

    if result["error"]:
        print("Authorization failed: " + result["error"], file=sys.stderr)
        sys.exit(1)
    code = result["code"]
    print("Got authorization code. Exchanging for tokens...")

    data = urllib.parse.urlencode({
        "code": code,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri": REDIRECT,
        "grant_type": "authorization_code",
    }).encode("utf-8")
    req = urllib.request.Request(TOKEN_URL, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        tok = json.loads(resp.read().decode("utf-8"))
    if "refresh_token" not in tok:
        print("No refresh_token returned. Response: " + json.dumps(tok), file=sys.stderr)
        print("Tip: revoke prior access at https://myaccount.google.com/permissions and retry.", file=sys.stderr)
        sys.exit(1)
    print("\nSUCCESS. Save this refresh token:")
    print("  RBF_YT_REFRESH_TOKEN=" + tok["refresh_token"])
    print("\nFull token response (for debugging):")
    print(json.dumps({k: tok[k] for k in tok if k != "refresh_token"}, indent=2))


if __name__ == "__main__":
    main()
EOF