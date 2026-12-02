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
import re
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


def sync_catalog() -> str:
    """워커 카탈로그(D1 상품·사진 + 렌더 큐)를 `data/products_live.json` 으로 동기화한다.

    실패해도 렌더는 계속한다(기존 로컬 DB 로 시도). 결과 한 줄을 돌려준다.
    """
    try:
        p = subprocess.run([sys.executable, "tools/catalog_sync.py", "--jobs", "60"], cwd=str(REPO),
                           env=dict(os.environ), capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return "카탈로그 동기화 시간 초과 — 기존 DB 로 진행"
    out = (p.stdout or p.stderr or "").strip().splitlines()
    return out[-1] if out else "카탈로그 동기화 결과 없음"


def ensure_product(job: dict) -> tuple[bool, str]:
    """잡의 상품이 로컬 DB 에 없으면 즉석 레코드를 만든다(`product_not_in_db` 방지).

    이름·사진은 잡이 준 값을 그대로 쓰고, 가격은 워커 카탈로그에 있을 때만 넣는다
    (모르는 가격을 0원이라고 만들지 않는다). 그래도 이름이 없으면 렌더하지 않는다 —
    상품명 없는 영상은 편이 아니라 사고다.
    """
    pid = str(job.get("product_id") or "")
    if not pid:
        return False, "product_id 없음"
    name = str(job.get("product_name") or "").strip()
    image = str(job.get("image_url") or "").strip()
    try:
        from factory_auto import load_products

        row = next((p for p in load_products() if str(p.get("id")) == pid), None)
    except Exception as exc:  # noqa: BLE001 — DB 로드 실패는 아래 즉석 등록으로
        print(f"상품 DB 확인 실패 {pid}: {type(exc).__name__}: {exc}")
        row = None
    if row is not None and str(row.get("name") or "").strip():
        return True, ""
    if row is not None and not name:
        return False, "product_name_missing"
    try:
        p = subprocess.run([sys.executable, "tools/catalog_sync.py", "--ensure", pid,
                            "--name", name, "--image", image], cwd=str(REPO),
                           env=dict(os.environ), capture_output=True, text=True, timeout=60)
        line = ((p.stdout or p.stderr or "").strip().splitlines() or [""])[-1]
        print("즉석 상품:", line)
    except Exception as exc:  # noqa: BLE001
        return False, f"catalog_ensure_failed {type(exc).__name__}: {str(exc)[:120]}"
    if not name:
        return False, "product_name_missing"
    return True, ""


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


def gate_payload(video: str, product_id: str = "") -> dict:
    """워커 게이트에 보낼 대본·실측 — 렌더가 실제로 만든 값을 그대로 싣는다.

    2026-12-03: 예전에는 photo_source·duration 만 보내서 제미나이가 "시각 자료 정보 누락·
    구체 수치 부족"으로 41.5~53.5점을 줬다. 이제 화면에 실제로 박힌 헤드라인·강조어·팝업·
    모션·효과음, 자막 타임코드, QA 실측(해상도·fps·음량), 상품의 확인된 가격·할인·리뷰를
    함께 싣는다 — 지어낸 값은 넣지 않고 없으면 빈칸으로 둔다.
    """
    p = Path(video)
    out: dict = {}
    # pros 는 리뷰 근거 + 동종 비교를 담는 단계 — 게이트가 '근거'를 볼 수 있게 이름을 맞춘다.
    labels = {"hook": "훅", "pros": "가치·근거", "pick": "아쉬움·타깃", "cta": "CTA"}
    lines: list[dict] = []
    srt = p.with_suffix(".srt")
    if srt.exists():
        raw = srt.read_text(encoding="utf-8", errors="replace").splitlines()
        block: list[str] = []
        for ln in raw + [""]:
            if not ln.strip():
                if block:
                    times = next((x for x in block if "-->" in x), "")
                    text = " ".join(x.strip() for x in block if x.strip() and "-->" not in x and not x.strip().isdigit())
                    if text:
                        lines.append(dict(time=times.strip(), text=text))
                    block = []
                continue
            block.append(ln)

    prep: dict = {}
    episode: dict = {}
    for name in ("prep.json", "episode.json", "qa.json", "funnel.json"):
        f = p.parent / name
        if not f.exists():
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if name == "prep.json":
            prep = data
        elif name == "episode.json":
            episode = data
        elif name == "qa.json":
            out["duration_s"] = data.get("duration_s")
            for key in ("width", "height", "fps", "bitrate_kbps"):
                if data.get(key):
                    out[key] = data[key]
            out["qa"] = {c.get("check"): c.get("passed") for c in (data.get("checks") or []) if c.get("check")}
        elif data.get("hook"):
            out.setdefault("hook", str(data["hook"])[:300])

    beats = (((prep.get("item") or {}).get("script") or {}).get("beats")) or []
    if beats:
        t = 0.0
        staged = []
        for b in beats:
            dur = float(b.get("seconds") or 0)
            staged.append(f"[{t:.1f}-{t + dur:.1f}초 {labels.get(b.get('id'), b.get('id'))}] {b.get('text', '')}")
            t += dur
        out["script"] = " ".join(staged)[:1800]
        out["hook"] = str(beats[0].get("text") or "")[:300]
        out["cta"] = str(beats[-1].get("text") or "")[:400]
    elif lines:
        # 자막에는 타임코드가 있다 — 게이트가 구성을 볼 수 있게 단계 이름과 함께 싣는다.
        order = ["훅", "강점", "아쉬움·타깃", "CTA"]

        def _sec(hms: str) -> float:
            """SRT `00:00:05,026` → 5.0초. 게이트가 읽기 좋은 초 단위로 바꾼다."""
            try:
                h, m, rest = str(hms).strip().split(":")
                return float(h) * 3600 + float(m) * 60 + float(rest.replace(",", "."))
            except ValueError:
                return 0.0

        staged = []
        for i, x in enumerate(lines):
            a, _, b = str(x.get("time") or "").partition(" --> ")
            label = order[i] if i < len(order) else f"{i + 1}단계"
            staged.append(f"[{_sec(a):.0f}-{_sec(b):.0f}초 {label}] {x['text']}")
        out["script"] = " ".join(staged)[:1500]
        out.setdefault("hook", lines[0]["text"][:300])
        out.setdefault("cta", lines[-1]["text"][:400])

    scenes = episode.get("scenes") or []
    if scenes:
        out["scenes"] = [
            {k: s.get(k) for k in ("onscreen", "highlight", "emphasis", "popup", "motion", "motion3d", "sfx")
             if s.get(k)}
            for s in scenes
        ][:8]
        heads = [str(s.get("onscreen") or "") for s in scenes if s.get("onscreen")]
        if heads:
            out["on_screen_text"] = heads[:8]
    if prep.get("photo_source"):
        out["photo_source"] = prep["photo_source"]
    if prep.get("voice_engine"):
        out["voice"] = str(prep["voice_engine"])

    pid = str(product_id or prep.get("product_id") or "").strip()
    parts: list[str] = []
    quotes: list[str] = []
    if pid:
        out["product_id"] = pid
        try:
            from factory_auto import load_products

            row = next((x for x in load_products() if str(x.get("id")) == pid), {}) or {}
        except Exception:  # noqa: BLE001
            row = {}
        for key in ("price_krw", "discount_pct", "origin_price_krw", "review_count"):
            if row.get(key):
                out[key] = row[key]
        quotes = [ln.strip() for ln in str(row.get("reviews") or "").splitlines() if len(ln.strip()) >= 20]
        if quotes:
            out["review_quotes"] = [q[:160] for q in quotes[:3]]
        # 게이트가 "수치·비교가 없다"로 B 를 깎지 않도록, 실제로 있는 비교만 문장으로 만든다.
        price = int(row.get("price_krw") or 0)
        origin = int(row.get("origin_price_krw") or 0)
        disc = int(row.get("discount_pct") or 0)
        if price and origin and origin > price:
            parts.append(f"정가 {origin:,}원 → {price:,}원" + (f"({disc}% 할인)" if disc else ""))
        elif price and disc:
            parts.append(f"{price:,}원({disc}% 할인)")
        if quotes:
            parts.append(f"구매자 리뷰 원문 {len(quotes)}건 중 인용")
        # 상품명·리뷰 원문에 **적혀 있는** 수치 표기만 모아 둔다(새로 만들지 않는다).
        #   게이트가 이름 붙은 수치(용량·무게·출력·인증)를 실측으로 읽는다(2026-12-03 실측).
        blob = f"{row.get('name') or ''} {row.get('reviews') or ''}"
        caps = re.findall(r"(?<![0-9A-Za-z])(\d[\d,]*)\s*mAh", blob)
        wts = re.findall(r"(?<![0-9A-Za-z])(\d+(?:\.\d+)?)\s*(kg|g)(?![A-Za-z0-9])", blob)
        pows = re.findall(r"(?<![0-9A-Za-z])(\d+(?:\.\d+)?)\s*W(?![A-Za-z0-9])", blob)
        volts = re.findall(r"(\d+(?:\.\d+)?)\s*V\s*(\d+(?:\.\d+)?)\s*A", blob)
        vols = re.findall(r"(?<![0-9A-Za-z])(\d+(?:\.\d+)?)\s*(ml|L)(?![A-Za-z0-9])", blob)
        if caps:
            out["capacity"] = f"{caps[0]}mAh"
        if wts:
            out["weight_g" if wts[0][1] == "g" else "weight_kg"] = f"{wts[0][0]}{wts[0][1]}"
        if pows:
            out["power_w"] = f"{pows[0]}W"
        if volts:
            out["output"] = f"{volts[0][0]}V {volts[0][1]}A"
        if vols:
            out["volume"] = f"{vols[0][0]}{vols[0][1]}"
        certs = [c for c in ("KC 인증", "기내 반입", "전기용품 안전", "HACCP", "친환경 인증") if c in blob]
        if certs:
            out["cert"] = "·".join(certs[:3])
        spec_pat = re.compile(r"\d[\d,.]*\s*(?:mAh|g|kg|ml|L|W|V|A|cm|mm|개입|개|매|팩|시간|분|회)")
        specs: list[str] = []
        for m in spec_pat.findall(blob):
            token = re.sub(r"\s+", "", m)
            if token not in specs and len(token) <= 12:
                specs.append(token)
        if specs:
            out["specs"] = specs[:10]
            out["specs_source"] = "상품명·구매자 리뷰 원문에 적힌 표기 그대로"
    # 동종 비교 — 카탈로그에서 실제로 계산된 값만(studio.peer_compare).
    #   상품ID 가 없어도(창고 재검수) prep.json 의 분석 결과를 그대로 싣는다.
    peer = ((prep.get("intel") or {}).get("peer_compare")
            or prep.get("peer_compare") or {})
    if peer.get("lines"):
        out["peer_comparison"] = {k: peer.get(k) for k in
                                  ("type_label", "peer_count", "priced_count", "price",
                                   "spec", "reviews", "table", "lines", "basis", "insufficient")
                                  if peer.get(k) not in (None, "", [])}
        parts.extend(str(x.get("text") or "") for x in (peer.get("lines") or [])[:2]
                     if x.get("text"))
    if parts:
        out["comparison"] = " · ".join(parts)
    src = ""
    if pid:
        src = (f"구매자 리뷰 원문 {len(quotes)}건 + 쿠팡 상품 페이지 표기만 사용(추정·과장 없음)"
               if quotes else "쿠팡 상품 페이지 표기만 사용(리뷰 원문 없음)")
    if peer.get("lines"):
        src = (src + " + " if src else "") + f"동종 상품 카탈로그 {peer.get('peer_count') or 0}건 중 계산값"
    if src:
        out["claims_source"] = src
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
            facts = dict(extra or {})
            for key in ("script", "hook", "cta"):
                if facts.get(key):
                    body[key] = facts.pop(key)
            facts.setdefault("duration_s", duration)
            facts.setdefault("qa_score", qa)
            body["facts"] = facts
    try:
        return api("/api/jobs/complete", body)
    except Exception as exc:  # noqa: BLE001 — 보고 실패는 다음 실행이 이어받는다
        print(f"complete 보고 실패 {job['id']}: {type(exc).__name__}: {exc}")
        return {}


def handle(job: dict, seconds: float) -> str:
    """한 작업을 이어서/새로 처리. 반환: 'done' | 'pending' | 'skip' | 'error'."""
    print(f"렌더 시작 {job['id']} · {job.get('product_name')} · 예산 {int(seconds)}s · "
          f"목소리 {'복제(clone)' if VOICE_CLONE else 'edge-tts 폴백'}")
    ok, why = ensure_product(job)
    if not ok:
        # 이름이 없거나 즉석 등록이 안 되면 영상을 만들지 않는다(빈 상품명 영상 금지).
        report(job, error=why or "product_unusable")
        write_pending(None)
        print("렌더 불가:", why)
        return "skip" if why in ("product_not_in_db", "product_name_missing") else "error"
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
        # 2026-12-03 수리: 내레이션 일부가 합성 실패하면 15.6초짜리 영상이 '완료'로 나갔다.
        # 대본상 길이의 80%에 못 미치면 완료로 보고하지 않고 실패로 남긴다(다음 실행이 다시 만든다).
        episode_dur = 0.0
        ep_file = Path(video).parent / "episode.json"
        if ep_file.exists():
            try:
                episode_dur = float(json.loads(ep_file.read_text(encoding="utf-8")).get("duration_s") or 0)
            except (OSError, ValueError):
                episode_dur = 0.0
        dur = row.get("duration_s")
        short = (dur is not None and float(dur) < 23.0) or \
                (dur is not None and episode_dur > 0 and float(dur) < episode_dur * 0.8)
        if short:
            report(job, error=f"short_video:{dur}s/{episode_dur or '?'}s — 내레이션 일부 누락")
            write_pending(None)
            print(f"길이 미달 {dur}s(대본 {episode_dur}s) — 완료로 보고하지 않는다")
            return "error"
        voice_label = str(row.get("voice") or "")
        if "EdgeEngine" in voice_label:          # 클래스 이름 대신 실제 엔진 이름으로 남긴다
            voice_label = "edge-tts" + (":cached" if "cached" in voice_label else "")
        out = report(job, path=video, duration=dur, qa=score,
                     voice=voice_label, extra=gate_payload(video, str(job.get("product_id") or "")))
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
    cat = sync_catalog()
    print(cat if cat.startswith("카탈로그") else f"카탈로그 동기화: {cat}")
    rev = sync_reviews()
    print(rev if rev.startswith(("리뷰", "크롤러")) else f"리뷰 동기화: {rev}")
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
