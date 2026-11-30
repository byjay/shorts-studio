"""Collect real YouTube search results (view-count sorted) via yt-dlp.

Usage: python3 docs/yt_probe.py out.jsonl "query1" "query2" ...
Each row: {q, mode, id, views, dur, channel, title}
mode=shorts -> type filter shorts + sort by view count (sp=CAMSAhgB)
mode=video  -> type filter video  + sort by view count
"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.parse

SHORTS = "CAMSAhgB"
VIDEO = "CAMSAhAB"


def probe(q: str, mode: str, limit: int = 20) -> list[dict]:
    sp = SHORTS if mode == "shorts" else VIDEO
    url = ("https://www.youtube.com/results?search_query="
           + urllib.parse.quote(q) + "&sp=" + sp)
    cmd = [sys.executable, "-m", "yt_dlp", "--no-warnings", "--socket-timeout", "20",
           "--add-header", "Accept-Language:ko-KR,ko;q=0.9,en;q=0.4", url, "--flat-playlist",
           "--print", "%(id)s ||| %(view_count)s ||| %(duration)s ||| %(channel)s ||| %(title)s"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout
    except subprocess.TimeoutExpired:
        return []
    rows = []
    for line in out.splitlines():
        p = line.split(" ||| ")
        if len(p) < 5 or p[1] == "NA" or p[2] == "NA":
            continue  # playlists / no metadata
        try:
            views, dur = int(p[1]), int(float(p[2]))
        except ValueError:
            continue
        rows.append(dict(q=q, mode=mode, id=p[0], views=views, dur=dur,
                         channel=p[3], title=" ||| ".join(p[4:])))
    rows.sort(key=lambda r: -r["views"])
    return rows[:limit]


def main() -> int:
    out_path = sys.argv[1]
    args = sys.argv[2:]
    with open(out_path, "a", encoding="utf-8") as f:
        for a in args:
            mode, q = a.split(":", 1)
            rows = probe(q, mode)
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
            print(f"[{mode}] {q}: {len(rows)} rows, top={rows[0]['views'] if rows else 0:,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
