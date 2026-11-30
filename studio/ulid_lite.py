"""Minimal ULID (Crockford base32, 48-bit ms timestamp + 80 random bits).

Sortable by time, safe as a D1 TEXT primary key. No dependency needed.
"""
from __future__ import annotations

import os
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new(ts_ms: int | None = None) -> str:
    ts_ms = int(time.time() * 1000) if ts_ms is None else ts_ms
    out = []
    v = ts_ms
    for _ in range(10):
        out.append(_ALPHABET[v & 31])
        v >>= 5
    ts = "".join(reversed(out))
    rnd = "".join(_ALPHABET[b & 31] for b in os.urandom(16))
    return ts + rnd
