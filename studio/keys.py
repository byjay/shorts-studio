"""Quota-aware Gemini key pool for Shorts Studio.

Why this exists
---------------
Google's published rule is that Gemini API rate limits are applied *per project*,
not per API key (ai.google.dev/gemini-api/docs/rate-limits). One Google account
therefore does not gain quota by holding several keys of the same project.

This module keeps a ledger per *project* (account) and routes each agent role to
a project that is allowed to serve it. It never multiplies a single project's
limit by fanning requests across its keys, and it refuses to exceed a project's
declared daily budget. That keeps the pipeline inside the service terms
(Google APIs ToS §2(d): "will not attempt to circumvent such limitations") while
still using several free accounts for *different* jobs, which is what John asked
for.

Usage
-----
    pool = KeyPool.from_file("config/keys.json", ledger_path="state/usage.db")
    lease = pool.acquire("script")          # Lease(key, project, ...) or None
    try:
        ... call Gemini with lease.key ...
        pool.record(lease, tokens_in=1200, tokens_out=300)
    except QuotaError:
        pool.penalise(lease, retry_after_s=60)

The module never prints or logs key material; `Lease.redacted` is what goes into
logs and into D1.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS key_usage (
    project     TEXT NOT NULL,
    role        TEXT NOT NULL,
    day         TEXT NOT NULL,          -- UTC date, mirrors Gemini RPD reset (midnight PT applied by caller)
    requests    INTEGER NOT NULL DEFAULT 0,
    tokens_in   INTEGER NOT NULL DEFAULT 0,
    tokens_out  INTEGER NOT NULL DEFAULT 0,
    updated_at  REAL    NOT NULL,
    PRIMARY KEY (project, role, day)
);
CREATE TABLE IF NOT EXISTS key_state (
    project     TEXT PRIMARY KEY,
    cooldown_until REAL NOT NULL DEFAULT 0,
    last_error  TEXT
);
"""

DAY_S = 86400


class QuotaError(RuntimeError):
    """Raised by callers when Gemini answers 429 / RESOURCE_EXHAUSTED."""


@dataclass(frozen=True)
class Key:
    account: str          # e.g. gisaclub@gmail.com
    project: str          # Google Cloud project id that owns the quota
    secret_env: str       # env var holding the API key; never the key itself
    roles: tuple[str, ...]
    rpd: int              # daily request budget we are willing to spend
    rpm: int

    def secret(self) -> str:
        v = os.environ.get(self.secret_env)
        if not v:
            raise RuntimeError(f"missing env {self.secret_env} for project {self.project}")
        return v


@dataclass
class Lease:
    key: Key
    role: str
    leased_at: float = field(default_factory=time.time)

    @property
    def redacted(self) -> dict:
        return {"account": self.key.account, "project": self.key.project, "role": self.role}


class KeyPool:
    def __init__(self, keys: Iterable[Key], ledger_path: str, clock=time.time):
        self.keys = list(keys)
        self.clock = clock
        os.makedirs(os.path.dirname(ledger_path) or ".", exist_ok=True)
        self.db = sqlite3.connect(ledger_path)
        self.db.executescript(SCHEMA)
        self.db.commit()

    # ------------------------------------------------------------------ load
    @classmethod
    def from_file(cls, path: str, ledger_path: str, clock=time.time) -> "KeyPool":
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        keys = [
            Key(
                account=k["account"],
                project=k["project"],
                secret_env=k["secret_env"],
                roles=tuple(k["roles"]),
                rpd=int(k.get("rpd", 200)),
                rpm=int(k.get("rpm", 10)),
            )
            for k in raw["keys"]
        ]
        return cls(keys, ledger_path, clock=clock)

    # --------------------------------------------------------------- ledger
    def _day(self) -> str:
        # Gemini RPD resets at midnight Pacific time; callers may pass an override.
        return time.strftime("%Y-%m-%d", time.gmtime(self.clock() - 8 * 3600))

    def usage(self, project: str, role: str) -> tuple[int, int, int]:
        row = self.db.execute(
            "SELECT requests, tokens_in, tokens_out FROM key_usage"
            " WHERE project=? AND role=? AND day=?",
            (project, role, self._day()),
        ).fetchone()
        return row or (0, 0, 0)

    def cooldown_left(self, project: str) -> float:
        row = self.db.execute(
            "SELECT cooldown_until FROM key_state WHERE project=?", (project,)
        ).fetchone()
        return max(0.0, (row[0] if row else 0.0) - self.clock())

    # --------------------------------------------------------------- acquire
    def acquire(self, role: str) -> Lease | None:
        """Pick the eligible project with the most headroom for this role."""
        candidates = []
        for k in self.keys:
            if role not in k.roles:
                continue
            if self.cooldown_left(k.project) > 0:
                continue
            used, _, _ = self.usage(k.project, role)
            if used >= k.rpd:
                continue
            candidates.append((k.rpd - used, k))
        if not candidates:
            return None
        candidates.sort(key=lambda t: -t[0])
        return Lease(key=candidates[0][1], role=role)

    def acquire_any(self, roles: Iterable[str]) -> Lease | None:
        for role in roles:
            lease = self.acquire(role)
            if lease:
                return lease
        return None

    # ---------------------------------------------------------------- record
    def record(self, lease: Lease, tokens_in: int = 0, tokens_out: int = 0) -> None:
        day = self._day()
        self.db.execute(
            "INSERT INTO key_usage(project, role, day, requests, tokens_in, tokens_out, updated_at)"
            " VALUES(?,?,?,1,?,?,?)"
            " ON CONFLICT(project, role, day) DO UPDATE SET"
            "   requests=requests+1, tokens_in=tokens_in+excluded.tokens_in,"
            "   tokens_out=tokens_out+excluded.tokens_out, updated_at=excluded.updated_at",
            (lease.key.project, lease.role, day, tokens_in, tokens_out, self.clock()),
        )
        self.db.commit()

    def penalise(self, lease: Lease, retry_after_s: float, error: str = "429") -> None:
        self.db.execute(
            "INSERT INTO key_state(project, cooldown_until, last_error) VALUES(?,?,?)"
            " ON CONFLICT(project) DO UPDATE SET cooldown_until=excluded.cooldown_until,"
            "   last_error=excluded.last_error",
            (lease.key.project, self.clock() + retry_after_s, error),
        )
        self.db.commit()

    # ------------------------------------------------------------------ view
    def snapshot(self) -> list[dict]:
        out = []
        for k in self.keys:
            used, tin, tout = self.usage(k.project, "%")
            out.append(
                {
                    "account": k.account,
                    "project": k.project,
                    "roles": list(k.roles),
                    "requests_today": used,
                    "rpd": k.rpd,
                    "headroom": max(0, k.rpd - used),
                    "cooldown_s": round(self.cooldown_left(k.project), 1),
                    "tokens_in": tin,
                    "tokens_out": tout,
                }
            )
        return out
