#!/usr/bin/env python3
"""Cloudflare Worker 배포 헬퍼 (REST API, node/wrangler 불필요).

사용:
  python3 deploy.py put <name> <script.js> [metadata.json]
  python3 deploy.py cron <name> "*/10 * * * *" [more...]
  python3 deploy.py cronoff <name>
  python3 deploy.py secret <name> KEY <value>
  python3 deploy.py get <url>
  python3 deploy.py delete <name>
"""
import json, sys, os, uuid, urllib.request, urllib.error

sys.path.insert(0, "/workspace/work")
import cfapi  # noqa: E402

ACCT = cfapi.ACCT
TOKEN = cfapi.TOKEN


def api(method, path, body=None, ctype="application/json"):
    url = "https://api.cloudflare.com/client/v4/" + path.replace("{acct}", ACCT).lstrip("/")
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + TOKEN)
    if data is not None:
        req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        txt = e.read()
        try:
            return e.code, json.loads(txt)
        except Exception:
            return e.code, txt.decode("utf-8", "replace")


def put(name, script_path, meta_path=None):
    code = open(script_path, "rb").read()
    if meta_path:
        meta = json.load(open(meta_path))
    else:
        meta = {"main_module": "worker.js", "compatibility_date": "2026-09-01"}
    meta.setdefault("main_module", "worker.js")
    meta.setdefault("compatibility_date", "2026-09-01")
    b = "----cf" + uuid.uuid4().hex
    parts = []
    parts.append(("--" + b + "\r\nContent-Disposition: form-data; name=\"metadata\"\r\n"
                  "Content-Type: application/json\r\n\r\n" + json.dumps(meta) + "\r\n").encode())
    parts.append(("--" + b + "\r\nContent-Disposition: form-data; name=\"worker.js\"; filename=\"worker.js\"\r\n"
                  "Content-Type: application/javascript+module\r\n\r\n").encode() + code + b"\r\n")
    parts.append(("--" + b + "--\r\n").encode())
    body = b"".join(parts)
    st, out = api("PUT", f"accounts/{{acct}}/workers/scripts/{name}", body,
                  ctype="multipart/form-data; boundary=" + b)
    print(st, json.dumps(out, ensure_ascii=False)[:900])
    return st, out


def cron(name, exprs):
    st, out = api("PUT", f"accounts/{{acct}}/workers/scripts/{name}/schedules",
                  [{"cron": e} for e in exprs])
    print(st, json.dumps(out, ensure_ascii=False)[:400])


def secret(name, key, value):
    st, out = api("PUT", f"accounts/{{acct}}/workers/scripts/{name}/secrets",
                  {"name": key, "text": value, "type": "secret_text"})
    print(st, json.dumps(out, ensure_ascii=False)[:300])


def get(url):
    req = urllib.request.Request(url)
    req.add_header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            print(r.status, r.read().decode("utf-8", "replace")[:6000])
    except urllib.error.HTTPError as e:
        print(e.code, e.read().decode("utf-8", "replace")[:2000])


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "put":
        put(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else None)
    elif cmd == "cron":
        cron(sys.argv[2], sys.argv[3:])
    elif cmd == "cronoff":
        cron(sys.argv[2], [])
    elif cmd == "secret":
        secret(sys.argv[2], sys.argv[3], sys.argv[4])
    elif cmd == "get":
        get(sys.argv[2])
    elif cmd == "delete":
        st, out = api("DELETE", f"accounts/{{acct}}/workers/scripts/{sys.argv[2]}")
        print(st, json.dumps(out)[:300])
