#!/usr/bin/env python3
"""Obtain a TikTok access token + refresh token via OAuth v2.

Usage:
  RBF_TT_CLIENT_KEY=... RBF_TT_CLIENT_SECRET=... python3 worker/get_tiktok_token.py

It opens your browser to TikTok's consent screen, captures the redirect on
http://localhost:8099, and exchanges the code for tokens.
"""
import http.server
import json
import os
import sys
import urllib.parse
import urllib.request
import webbrowser

CLIENT_KEY = os.environ.get("RBF_TT_CLIENT_KEY")
CLIENT_SECRET = os.environ.get("RBF_TT_CLIENT_SECRET")
PORT = int(os.environ.get("RBF_OAUTH_PORT", "8099"))
REDIRECT = "http://localhost:%d/callback" % PORT
SCOPES = "video.publish,video.upload"
AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"

if not CLIENT_KEY or not CLIENT_SECRET:
    print("Set RBF_TT_CLIENT_KEY and RBF_TT_CLIENT_SECRET first.", file=sys.stderr)
    sys.exit(2)

result = {"code": None, "error": None, "state": None}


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
        if "state" in qs:
            result["state"] = qs["state"][0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><body><h2>You can close this tab.</h2></body></html>")

    def log_message(self, *args):
        pass


def main():
    import secrets
    state = secrets.token_urlsafe(16)
    params = {
        "client_key": CLIENT_KEY,
        "scope": SCOPES,
        "response_type": "code",
        "redirect_uri": REDIRECT,
        "state": state,
    }
    auth_url = AUTH_URL + "?" + urllib.parse.urlencode(params)
    print("Opening browser for TikTok consent...")
    print("If it does not open, visit:\n  " + auth_url + "\n")
    webbrowser.open(auth_url)

    httpd = http.server.HTTPServer(("localhost", PORT), Handler)
    while result["code"] is None and result["error"] is None:
        httpd.handle_request()
    httpd.server_close()

    if result["error"]:
        print("Authorization failed: " + result["error"], file=sys.stderr)
        sys.exit(1)
    if result["state"] != state:
        print("State mismatch — possible CSRF. Aborting.", file=sys.stderr)
        sys.exit(1)

    code = result["code"]
    print("Got authorization code. Exchanging for tokens...")

    data = urllib.parse.urlencode({
        "client_key": CLIENT_KEY,
        "client_secret": CLIENT_SECRET,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": REDIRECT,
    }).encode("utf-8")
    req = urllib.request.Request(TOKEN_URL, data=data, method="POST",
                                headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        tok = json.loads(resp.read().decode("utf-8"))

    if "access_token" not in tok:
        print("Token exchange failed: " + json.dumps(tok), file=sys.stderr)
        sys.exit(1)

    print("\nSUCCESS. Save these:")
    print("  RBF_TT_CLIENT_KEY=%s" % CLIENT_KEY)
    print("  RBF_TT_CLIENT_SECRET=%s" % CLIENT_SECRET)
    print("  RBF_TT_REFRESH_TOKEN=%s" % tok.get("refresh_token", ""))
    print("  RBF_TT_ACCESS_TOKEN=%s" % tok["access_token"])
    if "open_id" in tok:
        print("  RBF_TIKTOK_USERNAME (open_id)=%s" % tok["open_id"])
    print("\nExpires in %s seconds." % tok.get("expires_in", "unknown"))
    print("\nFull response (for debugging):")
    print(json.dumps({k: tok[k] for k in tok if k != "access_token"}, indent=2))


if __name__ == "__main__":
    main()
EOF