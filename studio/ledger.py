"""Run ledger: local SQLite now, Cloudflare D1 later, one schema.

`db/schema.sql` is the single source of truth. A run executed on a laptop or in
GitHub Actions writes here; `wrangler d1 export` / the REST endpoint replays the
rows into the production D1 database, so the dashboard and the render farm never
disagree about what happened.
"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import time
try:  # 실행 위치에 따라 패키지/스크립트 양쪽에서 동작해야 한다
    from studio import ulid_lite as ulid  # see studio/ulid_lite.py (Crockford base32)
except ImportError:
    import ulid_lite as ulid


SCHEMA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "db", "schema.sql")


class Ledger:
    def __init__(self, path: str, show_id: str = "gisa"):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        with open(SCHEMA_PATH, encoding="utf-8") as f:
            self.db.executescript(f.read())
        self.db.execute(
            "INSERT OR IGNORE INTO shows(id, name, channel_url) VALUES(?,?,?)",
            (show_id, "기사클럽", "https://www.youtube.com/channel/UCfwfWmYXyPZDPNk608tvvmQ"),
        )
        self.db.commit()

    # ------------------------------------------------------------------ runs
    def start_run(self, purpose: str, show_id: str = "gisa", approval: str = "auto",
                  budget_usd: float = 0.0) -> str:
        run_id = ulid.new()
        self.db.execute(
            "INSERT INTO runs(id, show_id, purpose, status, approval, budget_usd)"
            " VALUES(?,?,?, 'running', ?, ?)",
            (run_id, show_id, purpose, approval, budget_usd),
        )
        self.db.commit()
        return run_id

    def finish_run(self, run_id: str, status: str = "review", error: str | None = None) -> None:
        self.db.execute(
            "UPDATE runs SET status=?, finished_at=datetime('now'), error=? WHERE id=?",
            (status, error, run_id),
        )
        self.db.commit()

    # ----------------------------------------------------------------- steps
    @contextlib.contextmanager
    def step(self, run_id: str, agent: str, action: str, short_id: str | None = None,
             detail: dict | None = None):
        t0 = time.time()
        row = {"status": "ok", "error": None}
        try:
            yield row
        except Exception as exc:  # noqa: BLE001 - recorded then re-raised
            row["status"] = "fail"
            row["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            payload = dict(detail or {})
            if row.get("error"):
                payload["error"] = row["error"]
            self.db.execute(
                "INSERT INTO steps(run_id, short_id, agent, action, status, detail_json,"
                " tokens_in, tokens_out, ms) VALUES(?,?,?,?,?,?,?,?,?)",
                (run_id, short_id, agent, action, row["status"],
                 json.dumps(payload, ensure_ascii=False)[:8000],
                 int(payload.get("tokens_in", 0)), int(payload.get("tokens_out", 0)),
                 int((time.time() - t0) * 1000)),
            )
            self.db.commit()

    def api_call(self, run_id: str | None, provider: str, ok: bool, *, account: str = "",
                 project: str = "", model: str = "", http_status: int | None = None,
                 tokens_in: int = 0, tokens_out: int = 0, usd_micros: int = 0) -> None:
        self.db.execute(
            "INSERT INTO api_calls(run_id, provider, account, project, model, ok, http_status,"
            " tokens_in, tokens_out, usd_micros) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (run_id, provider, account, project, model, int(ok), http_status,
             tokens_in, tokens_out, usd_micros),
        )
        self.db.commit()

    def incident(self, code: str, message: str, severity: str = "warn",
                 run_id: str | None = None) -> None:
        self.db.execute(
            "INSERT INTO incidents(run_id, severity, code, message) VALUES(?,?,?,?)",
            (run_id, severity, code, message),
        )
        self.db.commit()

    # -------------------------------------------------------------- content
    def upsert_claim(self, claim: dict) -> None:
        self.db.execute(
            "INSERT INTO claims(id, show_id, text, source_kind, source_ref, verified_at, status, note)"
            " VALUES(?,?,?,?,?,?,?,?)"
            " ON CONFLICT(id) DO UPDATE SET text=excluded.text, source_ref=excluded.source_ref,"
            " verified_at=excluded.verified_at, status=excluded.status, note=excluded.note",
            (claim["id"], claim.get("show_id", "gisa"), claim["text"], claim["source_kind"],
             claim["source_ref"], claim["verified_at"], claim.get("status", "ok"), claim.get("note")),
        )
        self.db.commit()

    def add_short(self, short: dict) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO shorts(id, run_id, title, angle, duration_s, hook, narration,"
            " cta, status) VALUES(?,?,?,?,?,?,?,?,?)",
            (short["id"], short.get("run_id"), short["title"], short["angle"],
             short["duration_s"], short["hook"], short["narration"], short["cta"],
             short.get("status", "draft")),
        )
        self.db.commit()

    def add_scene(self, short_id: str, idx: int, **kw) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO scenes(short_id, idx, kind, asset, motion, line, onscreen,"
            " sfx, start_s, end_s) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (short_id, idx, kw["kind"], kw.get("asset"), kw.get("motion"), kw.get("line"),
             kw.get("onscreen"), kw.get("sfx"), kw.get("start_s"), kw.get("end_s")),
        )
        self.db.commit()

    def add_claim_use(self, short_id: str, seq: int, sentence: str, claim_ids: list[str]) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO claim_uses(short_id, seq, sentence, claim_ids) VALUES(?,?,?,?)",
            (short_id, seq, sentence, json.dumps(claim_ids, ensure_ascii=False)),
        )
        self.db.commit()

    def add_render(self, render: dict) -> None:
        cols = ("id", "short_id", "engine", "preset", "finger_print", "duration_s", "width",
                "height", "fps", "vcodec", "acodec", "size_bytes", "loudness_lufs", "r2_key")
        self.db.execute(
            f"INSERT OR REPLACE INTO renders({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
            tuple(render.get(c) for c in cols),
        )
        self.db.commit()

    def add_qa(self, render_id: str, results: list[dict]) -> None:
        self.db.executemany(
            "INSERT OR REPLACE INTO qa_checks(render_id, check_name, passed, observed)"
            " VALUES(?,?,?,?)",
            [(render_id, r["check"], int(r["passed"]), json.dumps(r.get("observed"), ensure_ascii=False))
             for r in results],
        )
        self.db.commit()

    def summary(self, run_id: str) -> dict:
        r = self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        s = self.db.execute(
            "SELECT agent, COUNT(*) n, SUM(status='fail') fails, SUM(tokens_in) tin,"
            " SUM(tokens_out) tout FROM steps WHERE run_id=? GROUP BY agent", (run_id,)
        ).fetchall()
        a = self.db.execute(
            "SELECT provider, COUNT(*) n, SUM(ok=0) failures, SUM(usd_micros) micros"
            " FROM api_calls WHERE run_id=? GROUP BY provider", (run_id,)
        ).fetchall()
        return {
            "run": dict(r) if r else None,
            "steps": [dict(x) for x in s],
            "api": [dict(x) for x in a],
            "shorts": self.db.execute(
                "SELECT COUNT(*) FROM shorts WHERE run_id=?", (run_id,)).fetchone()[0],
        }
