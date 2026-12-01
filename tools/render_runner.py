#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""🎬 렌더 러너 — Cloudflare(shorts-factory) 큐에서 작업을 받아 실제 ffmpeg 렌더를 돌린다.

Workers 런타임에서는 ffmpeg 이 돌지 않으므로, 렌더만 이 러너가 맡는다.
큐·상태·창고·게이트·발행 대기열은 전부 Cloudflare(D1/R2/Worker) 안에 있다.

사용
    export FACTORY_TOKEN="<shorts-factory ADMIN_TOKEN>"
    python3 tools/render_runner.py --claim 1          # 1편 받아서 렌더
    python3 tools/render_runner.py --loop --max 2     # 최대 2편 처리

동작
    1) GET  /api/jobs/next            → 큐에서 다음 작업
    2) POST /api/jobs/claim           → 잡음(중복 방지)
    3) tools/factory_auto.py --ids …  → 사진 게이트 통과 상품만 렌더(사진 없으면 자동 skip)
    4) POST /api/jobs/complete        → 창고 경로·길이·QA 점수 보고 + 평가 게이트 호출
       게이트가 없으면 발행 대기열은 'awaiting_gate' 로 남는다(발행되지 않음).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

BASE = os.environ.get("FACTORY_URL", "https://shorts-factory.designssir.workers.dev")
TOKEN = os.environ.get("FACTORY_TOKEN", "")
REPO = Path(__file__).resolve().parents[1]
RUNNER = os.environ.get("FACTORY_RUNNER_NAME", "workspace-runner")


def api(path: str, body: dict | None = None) -> dict:
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    req.add_header("Authorization", "Bearer " + TOKEN)
    req.add_header("User-Agent", "Mozilla/5.0 render-runner")
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read() or b"{}")


def render(job: dict) -> dict:
    """factory_auto 로 한 편 렌더. 사진이 없으면 그 상품은 건너뛰고 결과를 그대로 보고한다."""
    env = dict(os.environ, FACTORY_REQUIRE_PHOTO="1", FACTORY_RENDER_PARALLEL="1")
    # 목소리: 복제 엔진(서버/상용 API)이 없으면 AI 음성으로 덮지 않고 그 상품을 건너뛴다.
    env.setdefault("SHORTS_VOICE_REQUIRED", "1")
    env.setdefault("SHORTS_VOICE_PROFILE", str(REPO / "voices" / "john"))
    cmd = [sys.executable, "tools/factory_auto.py", "--limit", "1",
           "--ids", str(job["product_id"]), "--json", "--publish-mode", "none"]
    p = subprocess.run(cmd, cwd=str(REPO), env=env, capture_output=True, text=True, timeout=1200)
    out = p.stdout.strip().splitlines()
    last = out[-1] if out else ""
    try:
        data = json.loads(last)
    except ValueError:
        data = {"raw": last[-400:], "returncode": p.returncode}
    return data


def one() -> bool:
    jobs = api("/api/jobs/next?n=1").get("jobs") or []
    if not jobs:
        print("큐가 비었다 — 다음 크론(30분)이 채운다")
        return False
    job = jobs[0]
    claimed = api("/api/jobs/claim", {"id": job["id"], "runner": RUNNER})
    if not claimed.get("ok"):
        print("다른 러너가 먼저 잡았다:", job["id"])
        return True
    print(f"렌더 시작 {job['id']} · {job['product_name']}")
    res = render(job)
    items = res.get("items") or res.get("results") or []
    row = items[0] if items else {}
    if row.get("skipped"):
        api("/api/jobs/complete", {"id": job["id"], "error": f"skipped:{row.get('skipped')}"})
        print("건너뜀:", row.get("skipped"), "— 큐가 다음 상품을 집는다")
        return True
    path = row.get("out") or row.get("mp4") or row.get("path") or ""
    api("/api/jobs/complete", {"id": job["id"], "path": path, "duration_s": row.get("duration_s"),
                               "qa_score": (row.get("qa") or {}).get("score") if isinstance(row.get("qa"), dict) else row.get("qa_score"),
                               "voice_provider": row.get("voice_engine") or row.get("voice") or ""})
    print("완료 보고:", job["id"], path)
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--claim", type=int, default=1, help="이번 실행에서 처리할 편수")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--max", type=int, default=1)
    a = ap.parse_args()
    if not TOKEN:
        sys.exit("FACTORY_TOKEN 환경변수가 필요하다 (shorts-factory ADMIN_TOKEN)")
    if not a.loop:
        for _ in range(a.claim):
            if not one():
                break
        return
    done = 0
    while done < a.max:
        if not one():
            break
        done += 1


if __name__ == "__main__":
    main()
