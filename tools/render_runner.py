#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""🎬 렌더 러너 — Cloudflare(shorts-factory) 큐에서 작업을 받아 실제 ffmpeg 렌더를 돌린다.

Workers 런타임에서는 ffmpeg 이 돌지 않으므로, 렌더만 이 러너가 맡는다.
큐·상태·창고·게이트·발행 대기열은 전부 Cloudflare(D1/R2/Worker) 안에 있다.

사용
    export FACTORY_TOKEN="<shorts-factory ADMIN_TOKEN>"
    python3 tools/render_runner.py --claim 1          # 1편 받아서 렌더(시간 안에 못 끝내면 이어서)
    python3 tools/render_runner.py --status           # 지금 어디까지 갔는지
    python3 tools/render_runner.py --reset            # 이어서 할 작업 표시를 지운다(강제 새 작업)

고친 결함 (2026-12-02)
  ① **빈 완료** — 예전 코드는 factory_auto 결과에서 `out|mp4|path` 키를 찾았지만 실제 키는
     `video` 였다. 그래서 렌더가 성공해도 Worker 에 `path=""` 로 'rendered' 를 보고했고,
     mp4_r2_key 가 NULL 인 유령 작업 4건이 D1 에 남았다. 이제 video 가 없으면 절대 완료 보고하지
     않는다(오류 또는 '이어서' 로 남긴다).
  ② **시간 초과로 영원히 안 끝나는 작업** — 셸 한도(280초)에 러너가 통째로 죽으면 complete 를
     못 해 작업이 'claimed' 로 남고, 90분 뒤 stale 회수→다시 잡기의 무한 반복이었다.
     이제 ①`state/runner_pending.json` 에 이어서 할 작업을 남기고 ②factory_auto 에
     `FACTORY_TIME_BUDGET` 을 줘 셸 한도 안에서 스스로 멈춘다(단계 체크포인트는 그대로 재사용).
  ③ **목소리 게이트 구멍** — 복제 음성 합성이 실패하면 edge(AI 음성)로 조용히 넘어가
     '내 목소리'라고 보고될 수 있었다. 이제 `SHORTS_VOICE_REQUIRED=1` 이면 AI 음성으로
     대체하지 않고 그 상품을 건너뛴다(사실대로 error 에 남긴다).

2026-12-03 무인 즉시 가동 — 목소리 엔진 기본값을 `edge-tts` 폴백으로 바꿨다.
  · 이유: 복제(CosyVoice3 CPU)는 이 박스(2코어/2.5GB)에서 1편 더빙에 15~25분이라
    1시간 주기 실행이 1편도 끝내지 못했다(inflight 18 · rendered 0).
  · 기본: `SHORTS_TTS_ENGINE=edge`, `SHORTS_VOICE_REQUIRED=0` → 한국어 남성 차분 톤
    `ko-KR-InJoonNeural`(+8%). 보고에는 `voice_provider=edge-tts` 로 **사실대로** 적힌다
    (복제 목소리라고 부르지 않는다).
  · 복제 목소리로 되돌리기: `FACTORY_CLONE_VOICE=1`(권장) 또는 `SHORTS_VOICE_REQUIRED=1`
    + `SHORTS_TTS_ENGINE=local`. 엔진 코드·프로필 경로는 그대로 살아 있다.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = os.environ.get("FACTORY_URL", "https://shorts-factory.designssir.workers.dev")
TOKEN = os.environ.get("FACTORY_TOKEN", "")
REPO = Path(__file__).resolve().parents[1]
RUNNER = os.environ.get("FACTORY_RUNNER_NAME", "workspace-runner")
#: 복제 목소리 모드(false=기본, edge-tts 폴백으로 무인 양산).
VOICE_CLONE = os.environ.get("FACTORY_CLONE_VOICE", "0") in ("1", "true", "True", "yes") \
    or os.environ.get("SHORTS_VOICE_REQUIRED", "0") in ("1", "true", "True", "yes")
KST = timezone(timedelta(hours=9))
PENDING = Path(os.environ.get("FACTORY_RUNNER_PENDING") or (REPO / "state" / "runner_pending.json"))
#: 이 실행이 쓸 수 있는 전체 시간(초). 셸 호출 한도 300초에서 안전 여유를 뺀 값.
BUDGET = float(os.environ.get("FACTORY_RUNNER_BUDGET") or 275.0)
#: 한 번의 factory_auto 호출에 주는 시간 상한(남은 시간 - 마무리 여유).
PER_CALL = float(os.environ.get("FACTORY_RUNNER_CALL") or 255.0)
#: 이 시간이 지난 '이어서' 표시는 버린다(그 사이 큐가 stale 회수했을 수 있다).
PENDING_TTL_H = float(os.environ.get("FACTORY_RUNNER_PENDING_TTL_H") or 3.0)


def now() -> str:
    return datetime.now(KST).replace(microsecond=0).isoformat()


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


def read_pending() -> dict:
    try:
        return json.loads(PENDING.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}


def write_pending(data: dict | None) -> None:
    PENDING.parent.mkdir(parents=True, exist_ok=True)
    if data is None:
        try:
            PENDING.unlink()
        except OSError:
            pass
        return
    PENDING.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def pending_fresh() -> dict:
    data = read_pending()
    if not data.get("job_id"):
        return {}
    try:
        started = datetime.fromisoformat(str(data.get("at")))
    except ValueError:
        return {}
    if datetime.now(KST) - started > timedelta(hours=PENDING_TTL_H):
        write_pending(None)
        return {}
    return data


def render_env(seconds: float) -> dict:
    env = dict(os.environ, FACTORY_REQUIRE_PHOTO="1", FACTORY_RENDER_PARALLEL="1")
    env.setdefault("SHORTS_VOICE_PROFILE", str(REPO / "voices" / "john"))
    # factory_auto 가 실제로 읽는 변수는 FACTORY_VOICE_PROFILE 이다(둘 다 준다).
    env.setdefault("FACTORY_VOICE_PROFILE", str(REPO / "voices" / "john"))
    if VOICE_CLONE:
        # 복제 목소리 모드 — 실패하면 AI 음성으로 덮지 않고 그 상품을 건너뛴다.
        env["SHORTS_VOICE_REQUIRED"] = "1"
        env.setdefault("SHORTS_TTS_ENGINE", "local")
        # 복제 TTS 는 이 박스(2코어/2.5GB)에서 s3tok f16(484MB)을 못 올린다 → q4(145MB) 캐시를 쓴다.
        q4 = os.path.expanduser("~/.cache/crispasr-q4")
        if os.path.isdir(q4):
            env.setdefault("CRISPASR_CACHE_DIR", q4)
        # 12자 조각이 아니면 hift 복호화에서 메모리가 모자라 죽는다(2026-12-02 실측).
        env.setdefault("SHORTS_TTS_MAX_CHARS", "12")
        env.setdefault("SHORTS_TTS_TIMEOUT", str(max(90, int(float(seconds) * 0.6))))
    else:
        # edge-tts 폴백 — 복제가 아니다. 보고에도 그대로 적힌다.
        env["SHORTS_VOICE_REQUIRED"] = "0"
        env.setdefault("SHORTS_TTS_ENGINE", "edge")
        env.setdefault("SHORTS_TTS_VOICE", "ko-KR-InJoonNeural")   # 한국어 남성·차분
        env.setdefault("SHORTS_TTS_RATE", "+8%")
        env.setdefault("SHORTS_TTS_PITCH", "+0Hz")
        # edge 는 메모리 제약이 없다 — 조각을 잘게 나누면 호출만 늘어난다.
        env.setdefault("SHORTS_TTS_MAX_CHARS", "120")
    # 구간 한 묶음 시간은 factory_auto 가 마지막 실측(state/factory/seg_estimate.json)으로 잡는다.
    env.setdefault("FACTORY_CONCAT_ESTIMATE", "35")
    # 렌더 시작 게이트: 남은 시간이 이 값보다 적으면 렌더를 시작하지 않는다.
    # 예전 기본 270초는 한 호출 예산(200초)보다 커서 렌더가 **영원히 시작되지 않았다**.
    env.setdefault("FACTORY_RENDER_ESTIMATE", "90")
    env["FACTORY_TIME_BUDGET"] = str(max(30.0, float(seconds)))
    return env


def sync_reviews() -> str:
    """크롤러가 모은 실구매 리뷰를 상품 DB 옆 캐시로 가져온다(실패해도 렌더는 계속)."""
    token = os.environ.get("CRAWLER_TOKEN", "")
    if not token:
        secret = Path("/workspace/work/.secrets/shorts-crawler.token")
        token = secret.read_text(encoding="utf-8").strip() if secret.exists() else ""
    if not token:
        return "크롤러 토큰 없음 — 기존 리뷰 캐시로 진행"
    p = subprocess.run([sys.executable, "tools/reviews_sync.py"], cwd=str(REPO),
                       env=dict(os.environ, CRAWLER_TOKEN=token),
                       capture_output=True, text=True, timeout=90)
    out = (p.stdout or p.stderr or "").strip().splitlines()
    return out[-1] if out else "리뷰 동기화 결과 없음"


def render(job: dict, seconds: float) -> tuple[dict, str]:
    """factory_auto 로 한 편(또는 이어서). 결과 dict 와 마지막 stderr 꼬리를 돌려준다."""
    cmd = [sys.executable, "tools/factory_auto.py", "--limit", "1",
           "--ids", str(job["product_id"]), "--json", "--publish-mode", "none"]
    try:
        p = subprocess.run(cmd, cwd=str(REPO), env=render_env(seconds),
                           capture_output=True, text=True, timeout=max(45, seconds + 40))
    except subprocess.TimeoutExpired:
        # 도구 호출 한도를 넘기면 자식을 끊고 '이어서' 로 넘긴다(빈 완료를 만들지 않는다).
        return {"pending": True, "stage": "timeout"}, "factory_auto 시간 초과 — 다음 실행이 이어받는다"
    lines = [ln for ln in p.stdout.strip().splitlines() if ln.strip()]
    tail = (p.stderr or "").strip().splitlines()[-3:]
    # factory_auto 는 `indent=1` 로 **여러 줄** JSON 을 찍는다 — 마지막 '{' 부터 통째로 해석한다.
    data: dict = {}
    decoder = json.JSONDecoder()
    for pos in [i for i, ch in enumerate(p.stdout) if ch == "{"]:
        try:
            obj, _end = decoder.raw_decode(p.stdout[pos:])
        except ValueError:
            continue
        if isinstance(obj, dict) and any(k in obj for k in ("run_id", "items", "pending", "ok")):
            data = obj
            break          # **첫** 최상위 객체 — 마지막을 고르면 중첩 장면을 집는다
    if not data:
        data = {"raw": (lines[-1][-400:] if lines else ""), "returncode": p.returncode}
    return data, " | ".join(x[-160:] for x in tail)


def gate_payload(video: str) -> dict:
    """워커 게이트에 보낼 대본·실측 — 같은 폴더의 .srt·funnel.json/prep.json 에서 읽는다.

    2026-12-02: 워커 게이트는 이제 제미나이로 채점한다. 대본이 없으면 "채점 불가(발행 보류)"
    로 남으므로, 렌더가 만든 자막·퍼널·해상도를 그대로 실어 보낸다(지어내지 않는다).
    """
    p = Path(video)
    out: dict = {}
    srt = p.with_suffix(".srt")
    if srt.exists():
        lines = [ln.strip() for ln in srt.read_text(encoding="utf-8", errors="replace").splitlines()]
        out["script"] = " ".join(ln for ln in lines if ln and not ln.isdigit() and "-->" not in ln)[:1500]
    for name in ("funnel.json", "prep.json"):
        f = p.parent / name
        if not f.exists():
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if data.get("hook"):
            out["hook"] = str(data["hook"])[:300]
        if data.get("cta"):
            out["cta"] = str(data["cta"])[:400]
        if data.get("photo_source"):
            out.setdefault("facts", {})["photo_source"] = data["photo_source"]
        if data.get("claims"):
            out.setdefault("facts", {})["claims"] = data["claims"][:8]
    return out


def report(job: dict, *, path: str = "", duration=None, qa=None, voice: str = "",
           error: str = "", extra: dict | None = None) -> dict:
    body = {"id": job["id"]}
    if error:
        body["error"] = error[:400]
    else:
        body["path"] = path
        body["duration_s"] = duration
        body["qa_score"] = qa
        body["voice_provider"] = voice
        if extra:
            facts = dict(extra.get("facts") or {})
            facts.setdefault("duration_s", duration)
            facts.setdefault("qa_score", qa)
            body["facts"] = facts
            for key in ("script", "hook", "cta"):
                if extra.get(key):
                    body[key] = extra[key]
    try:
        return api("/api/jobs/complete", body)
    except Exception as exc:  # noqa: BLE001 — 보고 실패는 다음 실행이 이어받는다
        print(f"complete 보고 실패 {job['id']}: {type(exc).__name__}: {exc}")
        return {}


def handle(job: dict, seconds: float) -> str:
    """한 작업을 이어서/새로 처리. 반환: 'done' | 'pending' | 'skip' | 'error'."""
    print(f"렌더 시작 {job['id']} · {job.get('product_name')} · 예산 {int(seconds)}s · "
          f"목소리 {'복제(clone)' if VOICE_CLONE else 'edge-tts 폴백'}")
    data, err_tail = render(job, seconds)
    if data.get("pending"):
        pend = data["pending"]
        stage = (pend[0].get("stage") if isinstance(pend, list) and pend else data.get("stage")) or "?"
        write_pending({"job_id": job["id"], "product_id": job["product_id"],
                       "name": job.get("product_name"), "at": now(), "stage": stage})
        print(f"이어서 렌더 {job['id']} — {stage} 단계에서 멈췄다(다음 실행이 이어받는다)")
        return "pending"

    if data.get("error"):
        # factory_auto 가 스스로 거절한 경우(예: 로컬 상품DB 에 없는 ID) — 사실대로 남긴다.
        report(job, error=str(data["error"])[:300])
        write_pending(None)
        print("렌더 불가:", data["error"], data.get("note", ""))
        # 상품DB 에 없는 ID 는 렌더를 시도조차 못 했다 — 이 실행에서 다음 작업으로 넘어간다.
        return "skip" if data["error"] == "product_not_in_db" else "error"

    items = data.get("items") or []
    row = items[0] if items else {}
    video = str(row.get("video") or "")
    if video and os.path.exists(video) and os.path.getsize(video) > 200_000:
        qa = (row.get("qa") if isinstance(row.get("qa"), bool) else None)
        score = None
        for chk in (row.get("checks") or []):
            if isinstance(chk, dict) and chk.get("score") is not None:
                score = chk.get("score")
                break
        voice_label = str(row.get("voice") or "")
        if "EdgeEngine" in voice_label:          # 클래스 이름 대신 실제 엔진 이름으로 남긴다
            voice_label = "edge-tts" + (":cached" if "cached" in voice_label else "")
        out = report(job, path=video, duration=row.get("duration_s"), qa=score,
                     voice=voice_label, extra=gate_payload(video))
        write_pending(None)
        print(f"완료 보고 {job['id']} · {video} · {row.get('duration_s')}s · "
              f"QA {'통과' if qa else '미통과'} · 목소리 {row.get('voice') or '?'} · 게이트 {out.get('gate')}")
        return "done"

    if row.get("error"):
        report(job, error="render_error:" + str(row["error"])[:300])
        write_pending(None)
        print("렌더 실패:", row["error"])
        return "error"

    skipped = row.get("skipped") or (data.get("skipped_photo") or [{}])[0].get("photo")
    if skipped:
        report(job, error=f"skipped:{skipped}")
        write_pending(None)
        print("건너뜀:", skipped)
        return "skip"

    # 여기까지 왔는데 영상이 없다 = 예전 코드가 조용히 `path=""` 로 완료하던 그 상태.
    # 이번에는 사실대로 남기고 다음 상품으로 넘어간다.
    detail = str(data.get("raw") or "")[:200] or err_tail or "no_output"
    report(job, error="no_video:" + detail)
    write_pending(None)
    print("영상 없음 — 완료로 보고하지 않는다:", detail)
    return "error"


def next_job() -> dict:
    """다음에 렌더할 작업 하나. **오늘 만든 작업을 먼저** 집는다.

    워커는 `priority DESC, created_at ASC` 로 주므로, 밀린 과거 작업(12-01·12-02)이
    오늘 목표(14편)에 반영되는 오늘 작업을 앞지른다. 2026-12-03 실측: 대기 42편 중
    오늘 작업 18편이 뒤에 깔려 하루 목표가 영원히 0 이었다. 여기서 오늘 작업을 먼저 고르고,
    오늘 것이 없으면 원래 순서(과거 백로그)를 따른다.
    """
    jobs = api("/api/jobs/next?n=50").get("jobs") or []
    if not jobs:
        return {}
    today = datetime.now(KST).strftime("%Y%m%d")
    today_first = sorted(jobs, key=lambda j: 0 if str(j.get("id", "")).split("-")[1:2] == [today] else 1)
    for job in today_first[:5]:
        claimed = api("/api/jobs/claim", {"id": job["id"], "runner": RUNNER})
        if claimed.get("ok"):
            return job
        print("다른 러너가 먼저 잡았다:", job["id"])
    return {}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--claim", type=int, default=1, help="이번 실행에서 처리할 편수")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--max", type=int, default=1)
    ap.add_argument("--status", action="store_true", help="이어서 할 작업과 큐 상태만 본다")
    ap.add_argument("--reset", action="store_true", help="이어서 할 작업 표시를 지운다")
    a = ap.parse_args()
    if a.status:
        print("이어서 할 작업:", json.dumps(read_pending(), ensure_ascii=False))
        try:
            print("큐:", json.dumps(api("/api/stats"), ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001
            print("큐 조회 실패:", type(exc).__name__, exc)
        return
    if a.reset:
        write_pending(None)
        print("이어서 할 작업 표시를 지웠다")
        return
    if not TOKEN:
        sys.exit("FACTORY_TOKEN 환경변수가 필요하다 (shorts-factory ADMIN_TOKEN)")

    started = time.time()
    want = a.max if a.loop else max(1, a.claim)
    done = 0
    skipped = 0
    print("리뷰 동기화:", sync_reviews())
    while done < want:
        left = BUDGET - (time.time() - started)
        if left < 45:
            print(f"시간이 모자란다(남은 {int(left)}s) — 다음 실행으로 넘긴다")
            break
        job = pending_fresh()
        if job:
            # 2026-12-02 수리: 대기 파일은 `job_id`/`name` 키를 쓰는데 handle() 은 `id`/`product_name`
            # 을 본다. 그대로 넘기면 KeyError: 'id' 로 그 자리에서 죽었다(이어서 렌더가 아예 불가능).
            print("이어서 할 작업을 찾았다:", job.get("job_id"), job.get("name"))
            job = {"id": job.get("job_id"), "product_id": job.get("product_id"),
                   "product_name": job.get("name") or ""}
        else:
            job = next_job()
            if not job:
                print("큐가 비었다 — 다음 크론(30분)이 채운다")
                break
        state = handle(job, min(PER_CALL, left - 30))
        if state == "pending":
            break                      # 같은 편을 다음 실행이 이어받는다
        if state == "skip":
            # 사진 없음/상품DB 없음처럼 렌더를 못 한 작업 — 큐에서 빠졌으니 바로 다음을 본다.
            skipped += 1
            if skipped >= 8:
                break
            continue
        done += 1


if __name__ == "__main__":
    main()
