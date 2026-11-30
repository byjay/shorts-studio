"""Run the real `worker.js` locally, without Node or a Cloudflare account.

`wrangler` needs Node, and the whole point of this repo is that the delivery
path stays verifiable offline. So the Worker script is loaded into QuickJS (a
small JS engine with a Python binding) and its Cloudflare bindings are backed by
Python:

    DB    -> sqlite3 with db/schema.sql          (the same file D1 gets)
    R2    -> a dict of bytes
    AI    -> a stub that returns a tiny PNG (or a caller-supplied image)
    fetch -> a stub for the GitHub dispatch call
    WEB   -> web/ on disk (static fallback)

That means the tests exercise the production script, the production SQL and the
production schema — not a re-implementation of them.

Used by `tools/dev_server.py` (local preview) and `tests/test_webapp.py`.
Requires the `quickjs` package (dev only; `pip install -r requirements-dev.txt`).
"""
from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import struct
import urllib.error
import urllib.request
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

POLYFILL = r"""
/* ── minimal fetch-API + web primitives for QuickJS ─────────────────────── */
const B64C = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
function __b64encode(bytes) {
  let out = "", i = 0;
  for (; i + 2 < bytes.length; i += 3) {
    const n = (bytes[i] << 16) | (bytes[i + 1] << 8) | bytes[i + 2];
    out += B64C[(n >> 18) & 63] + B64C[(n >> 12) & 63] + B64C[(n >> 6) & 63] + B64C[n & 63];
  }
  const rest = bytes.length - i;
  if (rest === 1) {
    const n = bytes[i] << 16;
    out += B64C[(n >> 18) & 63] + B64C[(n >> 12) & 63] + "==";
  } else if (rest === 2) {
    const n = (bytes[i] << 16) | (bytes[i + 1] << 8);
    out += B64C[(n >> 18) & 63] + B64C[(n >> 12) & 63] + B64C[(n >> 6) & 63] + "=";
  }
  return out;
}
function __b64decode(str) {
  const clean = String(str).replace(/[^A-Za-z0-9+/]/g, "");
  const len = Math.floor((clean.length * 3) / 4);
  const out = new Uint8Array(len);
  let o = 0;
  for (let i = 0; i < clean.length; i += 4) {
    const c0 = B64C.indexOf(clean[i]);
    const c1 = B64C.indexOf(clean[i + 1] === undefined ? "A" : clean[i + 1]);
    const c2 = clean[i + 2] === undefined ? 64 : B64C.indexOf(clean[i + 2]);
    const c3 = clean[i + 3] === undefined ? 64 : B64C.indexOf(clean[i + 3]);
    const n = (c0 << 18) | (c1 << 12) | ((c2 & 63) << 6) | (c3 & 63);
    if (o < len) out[o++] = (n >> 16) & 255;
    if (o < len) out[o++] = (n >> 8) & 255;
    if (o < len) out[o++] = n & 255;
  }
  return out;
}
if (typeof globalThis.atob === "undefined") {
  globalThis.atob = function (s) {
    const u = __b64decode(s);
    let out = "";
    for (let i = 0; i < u.length; i += 1) out += String.fromCharCode(u[i]);
    return out;
  };
}
if (typeof globalThis.btoa === "undefined") {
  globalThis.btoa = function (s) {
    const u = new Uint8Array(s.length);
    for (let i = 0; i < s.length; i += 1) u[i] = s.charCodeAt(i) & 255;
    return __b64encode(u);
  };
}

class Headers2 {
  constructor(init) {
    this._m = {};
    if (init instanceof Headers2) {
      init.forEach((v, k) => { this._m[k] = v; });
    } else if (init) {
      for (const k in init) this._m[String(k).toLowerCase()] = String(init[k]);
    }
  }
  get(k) { const v = this._m[String(k).toLowerCase()]; return v === undefined ? null : v; }
  set(k, v) { this._m[String(k).toLowerCase()] = String(v); }
  has(k) { return this._m[String(k).toLowerCase()] !== undefined; }
  forEach(cb) { for (const k in this._m) cb(this._m[k], k, this); }
  entries() { return Object.keys(this._m).map((k) => [k, this._m[k]]); }
}

class URLSearchParams2 {
  constructor(search) {
    this._p = {};
    const s = String(search || "").replace(/^\?/, "");
    if (s) {
      for (const pair of s.split("&")) {
        const i = pair.indexOf("=");
        const k = decodeURIComponent(i < 0 ? pair : pair.slice(0, i));
        const v = i < 0 ? "" : decodeURIComponent(pair.slice(i + 1));
        this._p[k] = v;
      }
    }
  }
  get(k) { return Object.prototype.hasOwnProperty.call(this._p, k) ? this._p[k] : null; }
  has(k) { return Object.prototype.hasOwnProperty.call(this._p, k); }
  toString() {
    return Object.keys(this._p).map((k) => encodeURIComponent(k) + "=" + encodeURIComponent(this._p[k])).join("&");
  }
}

class URL2 {
  constructor(input) {
    const s = String(input);
    const m = /^([a-zA-Z][a-zA-Z0-9+.-]*:)\/\/([^/?#]*)([^?#]*)(\?[^#]*)?(#.*)?$/.exec(s);
    if (!m) throw new Error("Invalid URL: " + s);
    this.protocol = m[1];
    this.host = m[2];
    this.pathname = m[3] || "/";
    this.search = m[4] || "";
    this.hash = m[5] || "";
    this.origin = this.protocol + "//" + this.host;
    this.href = s;
  }
  get searchParams() { return new URLSearchParams2(this.search); }
  toString() { return this.href; }
}

class Request2 {
  constructor(url, init) {
    init = init || {};
    this.url = String(url);
    this.method = String(init.method || "GET").toUpperCase();
    this.headers = new Headers2(init.headers);
    this._body = init.body === undefined ? null : init.body;
  }
  async json() {
    if (this._body === null || this._body === "") throw new Error("Unexpected end of JSON input");
    return JSON.parse(String(this._body));
  }
  async text() { return this._body === null ? "" : String(this._body); }
}

class Response2 {
  constructor(body, init) {
    init = init || {};
    this._body = body === undefined ? null : body;
    this.status = init.status || 200;
    this.headers = new Headers2(init.headers);
    this.ok = this.status >= 200 && this.status < 300;
  }
  async json() { return JSON.parse(typeof this._body === "string" ? this._body : "{}"); }
  async text() {
    if (typeof this._body === "string") return this._body;
    if (this._body === null) return "";
    return "[binary]";
  }
}

globalThis.Headers = Headers2;
globalThis.URL = URL2;
globalThis.URLSearchParams = URLSearchParams2;
globalThis.Request = Request2;
globalThis.Response = Response2;
"""

BOOTSTRAP = r"""
/* ── Cloudflare binding mocks backed by Python ──────────────────────────── */
function __mkStmt(sql) {
  return {
    _sql: sql,
    _params: [],
    bind() {
      this._params = Array.prototype.slice.call(arguments);
      return this;
    },
    async all() {
      const r = JSON.parse(__sqlAll(this._sql, JSON.stringify(this._params)));
      if (r.success === false) throw new Error(r.error || "sql_error");
      return r;
    },
    async first(col) {
      const r = JSON.parse(__sqlAll(this._sql, JSON.stringify(this._params)));
      const row = r.results && r.results[0] ? r.results[0] : null;
      if (!row) return null;
      return col ? row[col] : row;
    },
    async run() {
      const r = JSON.parse(__sqlRun(this._sql, JSON.stringify(this._params)));
      if (r.success === false) throw new Error(r.error || "sql_error");
      return r;
    },
    async raw() {
      const r = JSON.parse(__sqlAll(this._sql, JSON.stringify(this._params)));
      return (r.results || []).map((row) => Object.keys(row).map((k) => row[k]));
    },
  };
}

function __makeEnv(vars) {
  const env = {};
  for (const k in vars) env[k] = vars[k];
  env.DB = {
    prepare(sql) { return __mkStmt(sql); },
    async batch(stmts) {
      const items = stmts.map((s) => ({ sql: s._sql, params: s._params }));
      return JSON.parse(__sqlBatch(JSON.stringify(items)));
    },
    async exec(sql) { return JSON.parse(__sqlRun(sql, "[]")); },
  };
  env.ASSETS = {
    async get(key, opts) {
      let rangeHeader = null;
      if (opts && opts.range) {
        const r0 = opts.range;
        rangeHeader = { Range: (r0.get ? r0.get("range") : (r0.Range || r0.range)) || "" };
      }
      const r = JSON.parse(__r2Get(key, JSON.stringify(rangeHeader)));
      if (!r.found) return null;
      const body = __b64decode(r.b64);
      const out = { body: body, size: r.size, httpMetadata: { contentType: r.contentType } };
      if (r.offset !== null && r.offset !== undefined) out.range = { offset: r.offset, length: r.length };
      return out;
    },
    async put(key, value, opts) {
      const bytes = typeof value === "string" ? value : __b64encode(value);
      const ctype = (opts && opts.httpMetadata && opts.httpMetadata.contentType) || "application/octet-stream";
      return JSON.parse(__r2Put(key, bytes, ctype));
    },
    async delete(key) { return JSON.parse(__r2Delete(key)); },
    async list(opts) { return JSON.parse(__r2List(JSON.stringify(opts || {}))); },
  };
  env.AI = {
    async run(model, inputs) { return JSON.parse(__aiRun(model, JSON.stringify(inputs || {}))); },
  };
  env.WEB = {
    async fetch(request) {
      const r = JSON.parse(__staticGet(request.url));
      if (!r.found) return new Response("Not found", { status: 404 });
      return new Response(__b64decode(r.b64), {
        status: 200,
        headers: { "Content-Type": r.contentType },
      });
    },
  };
  return env;
}

globalThis.fetch = async function (url, init) {
  init = init || {};
  const headers = {};
  if (init.headers) {
    if (init.headers.forEach) init.headers.forEach((v, k) => { headers[k] = v; });
    else for (const k in init.headers) headers[k] = String(init.headers[k]);
  }
  const res = JSON.parse(__httpFetch(String(init.method || "GET"), String(url),
    JSON.stringify(headers), init.body === undefined ? "" : String(init.body)));
  return new Response(res.body, { status: res.status, headers: res.headers || {} });
};

/* ── entry point used by the Python side ────────────────────────────────── */
let __workerInstance = null;
globalThis.__boot = function (varsJson) {
  globalThis.env = __makeEnv(JSON.parse(varsJson));
  return true;
};
globalThis.__call = async function (method, url, headersJson, bodyText) {
  if (!__workerInstance) __workerInstance = __defaultWorker;
  const req = new Request(url, {
    method: method,
    headers: JSON.parse(headersJson || "{}"),
    body: bodyText === null || bodyText === undefined || bodyText === "" ? null : bodyText,
  });
  const res = await __workerInstance.fetch(req, globalThis.env);
  const hdrs = {};
  res.headers.forEach((v, k) => { hdrs[k] = v; });
  let text = "";
  let b64 = null;
  if (typeof res._body === "string") text = res._body;
  else if (res._body && res._body.byteLength !== undefined) b64 = __b64encode(res._body);
  return JSON.stringify({ status: res.status, headers: hdrs, body: text, body_b64: b64 });
};
globalThis.__schedule = async function () {
  if (!__workerInstance) __workerInstance = __defaultWorker;
  if (!__workerInstance.scheduled) return "no scheduled handler";
  await __workerInstance.scheduled({ scheduledTime: Date.now() }, globalThis.env, {});
  return "ok";
};
"""


def _tiny_png(width: int = 8, height: int = 8) -> bytes:
    """A valid 1-colour PNG, used as the Workers AI stub result."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    raw = b"".join(b"\x00" + bytes([40, 60, 90, 255]) * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def load_worker_source() -> str:
    with open(os.path.join(ROOT, "worker.js"), encoding="utf-8") as f:
        src = f.read()
    if "export default" not in src:
        raise RuntimeError("worker.js has no `export default`")
    src = src.replace("export default", "const __defaultWorker =", 1)
    return src + "\n"


class WorkerRuntime:
    """Local instance of worker.js with python-backed bindings."""

    def __init__(self, db_path: str = ":memory:", vars: dict | None = None,
                 schema: str | None = None):
        import quickjs  # dev dependency

        self.ctx = quickjs.Context()
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as f:
            self.db.executescript(f.read())
        if schema:
            self.db.executescript(schema)
        self.db.commit()

        self.r2: dict[str, tuple[bytes, str]] = {}
        self.http_calls: list[dict] = []
        self.ai_calls: list[dict] = []
        self.ai_image = _tiny_png()
        self.http_status_override: int | None = None
        self.static_root = os.path.join(ROOT, "web")
        self.log: list[str] = []

        self.ctx.add_callable("__sqlAll", self._sql_all)
        self.ctx.add_callable("__sqlRun", self._sql_run)
        self.ctx.add_callable("__sqlBatch", self._sql_batch)
        self.ctx.add_callable("__r2Get", self._r2_get)
        self.ctx.add_callable("__r2Put", self._r2_put)
        self.ctx.add_callable("__r2Delete", self._r2_delete)
        self.ctx.add_callable("__r2List", self._r2_list)
        self.ctx.add_callable("__aiRun", self._ai_run)
        self.ctx.add_callable("__httpFetch", self._http_fetch)
        self.ctx.add_callable("__staticGet", self._static_get)

        self.ctx.eval(POLYFILL)
        self.ctx.eval(BOOTSTRAP)
        self.ctx.eval(load_worker_source())

        self.vars = {
            "ADMIN_TOKEN": "test-token-0123456789",
            "BRAND_LABEL": "기사클럽",
            "FREE_NEURONS_PER_DAY": "10000",
            "FREE_TTS_CHARS_PER_DAY": "100000",
            "GITHUB_REPO": "byjay/shorts-studio",
            "GITHUB_REF": "main",
            "AUTO_DISPATCH": "false",
            "BATCH_LIMIT": "2",
        }
        self.vars.update(vars or {})
        self._boot()

    # ------------------------------------------------------------- helpers
    def _boot(self) -> None:
        self.ctx.eval(f"__boot({json.dumps(json.dumps(self.vars))})")

    def _sql_all(self, sql: str, params_json: str) -> str:
        params = json.loads(params_json or "[]")
        try:
            cur = self.db.execute(sql, params)
            rows = [dict(r) for r in cur.fetchall()]
            return json.dumps({"results": rows, "success": True})
        except sqlite3.Error as exc:
            return json.dumps({"results": [], "success": False,
                               "error": f"{type(exc).__name__}: {exc}"})

    def _sql_run(self, sql: str, params_json: str) -> str:
        params = json.loads(params_json or "[]")
        try:
            cur = self.db.execute(sql, params)
            self.db.commit()
            return json.dumps({"success": True, "meta": {
                "changes": cur.rowcount, "last_row_id": cur.lastrowid}})
        except sqlite3.Error as exc:
            return json.dumps({"success": False, "meta": {"changes": 0},
                               "error": f"{type(exc).__name__}: {exc}"})

    def _sql_batch(self, items_json: str) -> str:
        out = []
        for item in json.loads(items_json or "[]"):
            out.append(json.loads(self._sql_run(item.get("sql", ""),
                                                json.dumps(item.get("params", [])))))
        return json.dumps(out)

    def _r2_get(self, key: str, range_json: str) -> str:
        hit = self.r2.get(key)
        if hit is None:
            return json.dumps({"found": False})
        data, ctype = hit
        offset = None
        length = None
        rng = json.loads(range_json) if range_json else None
        header = ""
        if isinstance(rng, dict):
            header = str(rng.get("Range") or rng.get("range") or "")
        elif isinstance(rng, str):
            header = rng
        m = re.match(r"bytes=(\d*)-(\d*)$", header.strip())
        if m:
            start = int(m.group(1) or 0)
            end = int(m.group(2)) if m.group(2) else len(data) - 1
            end = min(end, len(data) - 1)
            if start <= end:
                offset = start
                length = end - start + 1
                data = data[start:end + 1]
        return json.dumps({"found": True, "b64": base64.b64encode(data).decode("ascii"),
                           "size": len(hit[0]), "contentType": ctype,
                           "offset": offset, "length": length})

    def _r2_put(self, key: str, b64: str, content_type: str) -> str:
        self.r2[key] = (base64.b64decode(b64), content_type)
        return json.dumps({"key": key, "size": len(self.r2[key][0])})

    def _r2_delete(self, key: str) -> str:
        existed = key in self.r2
        self.r2.pop(key, None)
        return json.dumps({"deleted": existed})

    def _r2_list(self, opts_json: str) -> str:
        opts = json.loads(opts_json or "{}")
        prefix = opts.get("prefix", "")
        keys = sorted(k for k in self.r2 if k.startswith(prefix))
        return json.dumps({"objects": [{"key": k, "size": len(self.r2[k][0])} for k in keys],
                           "truncated": False})

    def _ai_run(self, model: str, inputs_json: str) -> str:
        inputs = json.loads(inputs_json or "{}")
        self.ai_calls.append({"model": model, "inputs": inputs})
        if model not in ("@cf/black-forest-labs/flux-1-schnell", "@cf/stabilityai/stable-diffusion-xl-base-1.0"):
            return json.dumps({"error": f"unsupported model {model}"})
        return json.dumps({"image": base64.b64encode(self.ai_image).decode("ascii")})

    def _http_fetch(self, method: str, url: str, headers_json: str, body: str) -> str:
        headers = json.loads(headers_json or "{}")
        self.http_calls.append({"method": method, "url": url, "headers": headers,
                                "body": body})
        if url.startswith("https://api.github.com/"):
            if self.http_status_override is not None:
                return json.dumps({"status": self.http_status_override,
                                   "body": '{"message":"dispatch rejected"}', "headers": {}})
            return json.dumps({"status": 204, "body": "", "headers": {}})
        if url.startswith("http://127.0.0.1") or url.startswith("http://localhost"):
            try:
                req = urllib.request.Request(url, data=(body.encode() if body else None),
                                             method=method)
                with urllib.request.urlopen(req, timeout=5) as r:
                    return json.dumps({"status": r.status, "body": r.read().decode("utf-8", "replace"),
                                       "headers": dict(r.headers)})
            except urllib.error.URLError as exc:
                return json.dumps({"status": 0, "body": str(exc), "headers": {}})
        raise RuntimeError(f"unexpected outbound fetch in tests: {method} {url}")

    def _static_get(self, url: str) -> str:
        path = re.sub(r"^[a-z]+://[^/]+", "", str(url)).split("?")[0].split("#")[0]
        path = path.lstrip("/") or "index.html"
        full = os.path.abspath(os.path.join(self.static_root, path))
        if not full.startswith(self.static_root) or not os.path.isfile(full):
            return json.dumps({"found": False})
        with open(full, "rb") as f:
            data = f.read()
        ext = os.path.splitext(full)[1].lower()
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
                 ".png": "image/png", ".ico": "image/x-icon",
                 ".json": "application/json; charset=utf-8"}.get(ext, "application/octet-stream")
        return json.dumps({"found": True, "b64": base64.b64encode(data).decode("ascii"),
                           "contentType": ctype})

    # ---------------------------------------------------------------- fetch
    def _await(self, expr: str) -> str:
        """Evaluate a JS promise expression and drain the microtask queue."""
        self.ctx.eval("globalThis.__r = null; globalThis.__e = null;")
        self.ctx.eval(f"({expr}).then(function (r) {{ globalThis.__r = r; }},"
                      " function (e) { globalThis.__e = String((e && e.stack) || e); });")
        for _ in range(500):
            if not self.ctx.execute_pending_job():
                break
        err = self.ctx.eval("__e")
        if err:
            raise RuntimeError(err)
        return self.ctx.eval("__r")

    def fetch(self, method: str, path: str, body: dict | None = None,
              token: str | None = "test-token-0123456789",
              headers: dict | None = None) -> tuple[int, dict, bytes]:
        url = path if path.startswith("http") else f"https://studio.test{path}"
        hdrs = dict(headers or {})
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        payload = json.dumps(body, ensure_ascii=False) if body is not None else ""
        if payload:
            hdrs.setdefault("Content-Type", "application/json")
        raw = self._await(
            f"__call({json.dumps(method)}, {json.dumps(url)}, {json.dumps(json.dumps(hdrs))}, "
            f"{json.dumps(payload)})")
        data = json.loads(raw)
        out_headers = {k.lower(): v for k, v in (data.get("headers") or {}).items()}
        body_bytes = base64.b64decode(data["body_b64"]) if data.get("body_b64") else b""
        if not body_bytes and data.get("body"):
            body_bytes = data["body"].encode("utf-8")
        return data.get("status", 0), out_headers, body_bytes

    def call(self, method: str, path: str, body: dict | None = None, **kw) -> tuple[int, dict]:
        """fetch + JSON decode ({} for empty/binary bodies)."""
        status, _headers, raw = self.fetch(method, path, body, **kw)
        try:
            return status, json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return status, {}

    def run_cron(self) -> str:
        return self._await("__schedule()")

    def close(self) -> None:
        self.db.close()
