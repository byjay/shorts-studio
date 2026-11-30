"""Local preview server for the dashboard — same worker.js, no Cloudflare.

    python3 tools/dev_server.py --seed --port 8787
    → http://127.0.0.1:8787  (token is printed on start; it is dev only)

The API is the real `worker.js` running in QuickJS with SQLite/R2/AI mocks, so
what you click here is the same code path Cloudflare runs. Static files come
from `web/` exactly as the Worker's assets binding serves them.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import secrets
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "tools"))

from worker_runtime import WorkerRuntime  # noqa: E402

WEB = os.path.join(HERE, "web")
STATE = os.path.join(HERE, "state")


class Handler(BaseHTTPRequestHandler):
    runtime: WorkerRuntime = None  # set by main()
    server_version = "ShortsStudioDev/1.0"

    def log_message(self, fmt, *args):  # quieter, one line per request
        sys.stderr.write("  %s %s\n" % (self.command, self.path))

    # ------------------------------------------------------------------ helpers
    def _send(self, status: int, body: bytes, headers: dict) -> None:
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _api(self, body: bytes | None) -> None:
        token = ""
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth[7:].strip()
        url = self.path if self.path.startswith("http") else "http://127.0.0.1" + self.path
        payload = None
        if body:
            try:
                payload = json.loads(body.decode("utf-8"))
            except ValueError:
                payload = None
        status, headers, out = self.runtime.fetch(
            self.command, self.path, payload, token=token or None)
        keep = {k: v for k, v in headers.items() if k in
                ("content-type", "cache-control", "content-security-policy",
                 "x-content-type-options", "accept-ranges", "content-range")}
        self._send(status, out, keep)

    def _static(self) -> None:
        path = self.path.split("?")[0].split("#")[0].lstrip("/") or "index.html"
        full = os.path.abspath(os.path.join(WEB, path))
        if not full.startswith(WEB) or not os.path.isfile(full):
            self._send(404, b"Not found", {"Content-Type": "text/plain; charset=utf-8"})
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            data = f.read()
        self._send(200, data, {"Content-Type": ctype, "Cache-Control": "no-store"})

    # ------------------------------------------------------------------- routes
    def do_GET(self):  # noqa: N802 - http.server API
        if self.path.startswith("/api/"):
            self._api(None)
        else:
            self._static()

    def do_HEAD(self):  # noqa: N802
        if self.path.startswith("/api/"):
            self._api(None)
        else:
            self._static()

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if self.path.startswith("/api/"):
            self._api(body)
        else:
            self._send(405, b"Method not allowed", {"Content-Type": "text/plain"})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--token", default=os.environ.get("ADMIN_TOKEN", ""))
    ap.add_argument("--db", default=os.path.join(STATE, "dev.db"))
    ap.add_argument("--seed", action="store_true", help="load pilot/plan.sql (10 pilot episodes)")
    a = ap.parse_args()

    os.makedirs(os.path.dirname(a.db), exist_ok=True)
    if os.path.exists(a.db) and not a.seed:
        pass
    token = a.token or "dev-" + secrets.token_urlsafe(12)
    Handler.runtime = WorkerRuntime(db_path=a.db, vars={"ADMIN_TOKEN": token})
    if a.seed:
        with open(os.path.join(HERE, "pilot", "plan.sql"), encoding="utf-8") as f:
            Handler.runtime.db.executescript(f.read())
        Handler.runtime.db.commit()
        print(f"seeded pilot/plan.sql into {a.db}")

    httpd = HTTPServer((a.host, a.port), Handler)
    print(f"Shorts Studio dev server → http://{a.host}:{a.port}")
    print(f"ADMIN_TOKEN (dev only)   → {token}")
    print("Ctrl-C to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
