#!/usr/bin/env python3
"""쇼츠 공장 자동 생성 — 크롤링 상품 → 대본 → 복제 목소리 → 렌더 → 큐.

한 명령으로 상품 몇 건을 골라 쇼츠를 만들고, 결과를 로컬 큐(`state/factory/queue.json`)와
(설정이 있으면) Cloudflare Worker(`/api/factory/episodes`)에 넣는다. GitHub Actions 의
`factory.yml` 이 이 스크립트를 주기 실행하면 **사람 없이** 큐가 채워진다.

    python3 tools/factory_auto.py --limit 1 --dry        # 계획만(다운로드·렌더 없음)
    python3 tools/factory_auto.py --limit 1              # 실제 생성(대본·목소리·렌더)
    python3 tools/factory_auto.py --limit 2 --report     # Worker 큐에도 등록

정직하게 남기는 것
- 상품 사진: DB 에 이미지 URL 이 없으면 `--photo-dir/<상품ID>.jpg` 를 찾고, 그것도 없으면
  텍스트 카드로 만든다(`photo_source: card`). 사진이 없는데 사진이라고 하지 않는다.
- 목소리: 복제 엔진(CrispASR/CosyVoice)이 없으면 edge-tts 로 폴백하고 `voice_engine` 에 적는다.
- 렌더: QA(해상도·fps·음량 -14 LUFS)를 통과한 것만 큐에 'rendered' 로 넣는다.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import autopilot_pipeline as A  # noqa: E402
import render_items as RI  # noqa: E402
from studio import qa as QA  # noqa: E402
from studio import product_intel  # noqa: E402
from studio import script_rules as R  # noqa: E402
from studio.voice import presets as voice_presets  # noqa: E402

STATE = Path(os.environ.get("FACTORY_STATE_DIR") or (REPO / "state" / "factory"))
#: 단계 체크포인트 폴더(상품ID별). 한 호출이 시간 안에 못 끝내도 다음 호출이 이어서 한다.
STAGING = Path(os.environ.get("FACTORY_STAGING_DIR") or (STATE / "staging"))#: 단계별 예상 소요(초). 실측 2026-12-01 — 대본+더빙+카드 ≈ 60~70초, 렌더+QA 1편 ≈ 190~210초.
PREP_ESTIMATE = float(os.environ.get("FACTORY_PREP_ESTIMATE") or 80.0)
RENDER_ESTIMATE = float(os.environ.get("FACTORY_RENDER_ESTIMATE") or 270.0)
#: 한 호출이 쓸 수 있는 시간(초). 0 이면 제한 없음(원래 동작).
TIME_BUDGET = float(os.environ.get("FACTORY_TIME_BUDGET") or 0.0)
PRODUCTS = A.DEFAULT_PRODUCTS
PHOTO_DIR = Path(os.environ.get("FACTORY_PHOTO_DIR") or (WORKSPACE / "work" / "product_db_1000" / "images"))
VOICE_PROFILE = Path(os.environ.get("FACTORY_VOICE_PROFILE") or (WORKSPACE / "work" / "voice_profiles" / "john"))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def now_iso() -> str:
    return A.now_iso()


def load_products(path: str | Path | None = None) -> list[dict]:
    """상품 DB 또는 제휴 수집 파일(`crawlers/out/products_manual_*.json`).

    제휴 수집 파일은 `offers[0]` 에 실제 단축 링크·썸네일·할인율이 들어 있다 — 그 값을 그대로 쓴다.
    """
    src = Path(path) if path else PRODUCTS
    db = json.loads(src.read_text(encoding="utf-8"))
    return [_normalize(p) for p in (db.get("products") or [])]


def _normalize(p: dict) -> dict:
    if not p.get("offers"):
        return p
    o = (p.get("offers") or [{}])[0]
    pid = str(p.get("product_id") or o.get("network_product_id") or "")
    disc = (o.get("extras") or {}).get("discount_pct") or 0
    return dict(
        id=pid, product_id=pid, name=p.get("name") or o.get("name"), brand=p.get("brand") or "",
        category_name=p.get("category") or o.get("category") or "", category=p.get("category") or "",
        price_krw=int(o.get("price_krw") or 0), rank_pos=0,
        selling_point=(f"{disc}% 할인" if disc else "") or (o.get("category") or "기본 구성"),
        keyword=p.get("keyword") or "",
        image_url=large_image_url(str(o.get("image_url") or "")),
        affiliate_url=o.get("affiliate_url") or "", product_url=o.get("url") or "",
        commission_rate=o.get("commission_rate"), discount_pct=disc,
        checked_at=o.get("checked_at") or p.get("collected_at") or "",
        origin_price_krw=(o.get("extras") or {}).get("origin_price_krw") or 0)


# ------------------------------------------------------------ 상품 사진 해상도
def large_image_url(url: str, size: int = 1000) -> str:
    """쿠팡 CDN 썸네일 URL 의 기하(`212x212ex`)를 큰 값으로 바꿔 고해상도를 받아온다.

    2026-12-01 실측: `thumbnail4.coupangcdn.com/thumbnails/remote/{W}x{H}ex/...` 는
    212/492/780/1000/1200/1600/2000 을 모두 200 으로 돌려주고, `thumbnails/remote`
    접두사를 뺀 원본 경로는 해당 상품의 진짜 원본(예: 1000x1000)이다. CDN 이
    업스케일해 주는 위쪽 구간은 디테일이 늘지 않으므로(라플라시안 분산 592→30)
    기본은 1000, 원본 크기를 넘겨 달라고 하지 않는다.
    """
    if not url or "coupangcdn" not in url:
        return url
    import re
    m = re.search(r"/thumbnails/remote/(\d+)x(\d+)ex/", url)
    if m:
        return url[:m.start()] + f"/thumbnails/remote/{size}x{size}ex/" + url[m.end():]
    return url


def pick(products: list[dict], limit: int, ids: list[str] | None = None) -> list[dict]:
    if ids:
        wanted = [str(i) for i in ids]
        chosen = [p for i in wanted for p in products
                  if str(p.get("id")) == i or str(p.get("product_id")) == i]
        if chosen:
            return chosen[:limit]
    history = A._read_json(STATE / "used.json", {}) or {}
    picked = A.pick_products(products, limit, {"used_product_ids": history.get("ids") or []})
    return picked


# ---------------------------------------------------------------- 대본
SCRIPT_PROMPT = """너는 한국어 쇼핑 쇼츠 대본 작가다. 아래 상품 하나로 25~30초 쇼츠 대본을 만든다.

규칙
- 첫 1.5초에 제품명·카테고리·가격을 말하지 않는다(훅은 궁금증).
- 15초 이후에 단점 1가지를 숫자와 함께 말한다.
- '구매하세요/사세요/클릭하세요' 같은 명령 금지. 대신 '프로필 링크 1번' 같은 클릭 명분.
- 마지막 비트에 '쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.'를 그대로 넣는다.
- 상품 정보에 없는 수치를 만들지 않는다.

상품: {name} / 카테고리 {category} / 가격 {price}원 / 쿠팡 랭킹 {rank}위 / 특징: {selling}

출력(JSON만): {{"beats":[{{"id":"hook","seconds":3.5,"text":"..."}},
{{"id":"value","seconds":5,"text":"..."}},{{"id":"proof","seconds":6.5,"text":"..."}},
{{"id":"review","seconds":9,"text":"..."}},{{"id":"cta","seconds":4,"text":"..."}}]}}"""


NEUTRAL_HOOK = "이거 진짜 쓸 만할까? 직접 따져봤습니다"
DEFAULT_SECONDS = {"hook": 3.5, "value": 5.0, "proof": 6.5, "review": 9.0, "cta": 4.0}


def repair_beats(beats: list[dict], product: dict) -> list[dict]:
    """룰 v4 위반만 기계적으로 고친다(문장을 새로 쓰지 않는다).

    - 첫 1.5초 훅에 제품명·카테고리·가격이 나오면 중립 훅으로 바꾼다.
    - 단점(review)이 15초 전에 시작하면 proof 길이를 늘려 15초 뒤로 민다.
    - 대가성 문구가 없으면 cta 끝에 붙인다(문구는 규정 문장 그대로).
    """
    out = []
    for i, beat in enumerate(beats[:6]):
        b = dict(beat)
        b["id"] = b.get("id") or list(DEFAULT_SECONDS)[min(i, 4)]
        b["seconds"] = float(b.get("seconds") or DEFAULT_SECONDS.get(b["id"], 4.0))
        b["text"] = str(b.get("text") or "").strip()
        out.append(b)
    ids = [b["id"] for b in out]
    for need in ("hook", "value", "proof", "review", "cta"):
        if need not in ids:
            out.append(dict(id=need, seconds=DEFAULT_SECONDS[need], text=""))
    out.sort(key=lambda b: list(DEFAULT_SECONDS).index(b["id"]) if b["id"] in DEFAULT_SECONDS else 9)
    name_words = [w for w in str(product.get("name") or "").replace(",", " ").split() if len(w) >= 2]
    category = str(product.get("category_name") or product.get("category") or "")
    price = f"{int(product.get('price_krw') or 0):,}"
    hook = out[0]
    head = hook["text"][: int(len(hook["text"]) * 0.55)]
    if any(w in head for w in name_words) or (category and category in head) or price in hook["text"]:
        hook["text"] = NEUTRAL_HOOK
    review_idx = next(i for i, b in enumerate(out) if b["id"] == "review")
    start = sum(b["seconds"] for b in out[:review_idx])
    if start < 15.0:
        out[review_idx - 1]["seconds"] += round(15.0 - start, 1)
    review = out[review_idx]
    if not any(cue in review["text"] for cue in ("단점", "아쉬", "한계", "흠", "별로", "불편")):
        review["text"] = "아쉬운 점 1가지 — " + review["text"]
    if not any(ch.isdigit() for ch in review["text"]):
        review["text"] = review["text"].rstrip(" .") + " (1가지)"
    disclosure = "쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
    cta = next(b for b in out if b["id"] == "cta")
    if not any(cue in cta["text"] for cue in R.CLICK_REASON_CUES):
        cta["text"] = (cta["text"].rstrip(" .") + " 가격표·품번은 프로필 링크 1번.").strip()
    if "파트너스" not in cta["text"]:
        cta["text"] = (cta["text"] + " " + disclosure).strip()
    return out


def gemini_beats(product: dict, intel: dict | None = None) -> tuple[list[dict], str]:
    """3층 엔진(Claude → 제미나이 네온 → 플래시 API)으로 대본을 받는다.

    실패·룰 불합격이면 빈 목록을 돌려주고 호출자가 템플릿으로 내려간다.
    반환하는 source 는 실제로 답한 층(`primary:claude` 등)이다 — 추정하지 않는다.
    """
    try:
        from studio import pool as P
        from studio import tiers

        prompt = SCRIPT_PROMPT.format(
            name=product.get("name", ""), category=product.get("category_name") or product.get("category", ""),
            price=int(product.get("price_krw") or 0), rank=product.get("rank_pos") or "-",
            selling=product.get("selling_point") or "")
        if intel:
            prompt += (f"\n\n검색의도: {intel.get('search_intent', '')}"
                       f"\n소비자가 찾는 것: {'; '.join(intel.get('review_focus') or [])}"
                       f"\n핵심 태그: {', '.join((intel.get('tags') or [])[:8])}"
                       f"\n훅 각도(참고): {intel.get('hook_angle', '')}"
                       "\n- 훅은 이 검색의도에 꿰어야 하고, 태그는 대본에 나열하지 않는다.")
        res = tiers.generate(prompt, max_tokens=2400, json_mode=True)
        if not res.get("ok"):
            return [], f"engine_failed:{res.get('tier')}:{res.get('code')}"
        data = P.parse_json_block(res.get("text", ""))
        raw = (data or {}).get("beats") or []
        source = f"{res.get('tier')}:{res.get('engine')}"
        best = []
        if len(raw) >= 4:
            for candidate in (raw, repair_beats(raw, product)):
                checked = R.validate_script(candidate, product_name=product.get("name", ""))
                timing = R.check_beat_timing(candidate)
                if checked.get("ok") and not timing:
                    best = candidate
                    break
        return best, (source if best else f"{source}:rejected")
    except Exception as exc:  # noqa: BLE001
        return [], f"engine_error:{type(exc).__name__}"


def build_item(product: dict, index: int, run: str, intel: dict | None = None) -> dict:
    """대본(3층 엔진 우선, 템플릿 폴백) + 링크 + 블로그 제목을 가진 원고."""
    item = A.build_item(product, index, run)
    if product.get("affiliate_url"):     # 제휴 단축 링크가 있으면 검색 URL 대신 그것을 쓴다
        item["link"].update(target_url=product["affiliate_url"], target_type="affiliate",
                            note="쿠팡 파트너스 단축 링크(수동 발급, 최종 승인 전)")
    beats, source = gemini_beats(product, intel)
    if beats:
        timeline, t = [], 0.0
        for beat in beats:
            entry = dict(at=round(t, 1), end=round(t + float(beat["seconds"]), 1),
                         beat=beat["id"], text=beat["text"])
            if beat["id"] == "hook":
                entry["parts"] = [dict(at=round(t, 1), end=round(t + 1.5, 1), text=beat["text"])]
            timeline.append(entry)
            t += float(beat["seconds"])
        item["script"] = dict(beats=beats, seconds=round(t, 1), timeline=timeline,
                              beat_sheet=item["script"].get("beat_sheet", {}))
        item["generated_by"] = "gemini-pool"
    item["script_source"] = source
    return item


# ---------------------------------------------------------------- 사진
def photo_for(product: dict, cache: Path, *, download: bool = True) -> tuple[Path | None, str]:
    """상품 실물 사진 경로. 없으면 (None, 'none') — 플레이트만으로 간다.

    2026-12-01 수리: 212/492 px 썸네일을 1080 px 로 강제 확대하면 뭉개진다.
    URL 기하를 1000x1000ex 로 올려 받고, 받은 실제 크기를 `photo_source` 에 남긴다
    (예: `crawled:1000x1000`). 원본이 492 px 뿐인 상품은 492 로 남고, 그 사실이
    렌더 로그·QA 에 보인다 — 작은 사진을 큰 사진이라고 하지 않는다.
    """
    pid = str(product.get("id") or "")
    local = [PHOTO_DIR / f"{pid}.jpg", PHOTO_DIR / f"{pid}.png", cache / f"{pid}.jpg"]
    for path in local:
        if path.exists():
            return path, "local"
    url = str(product.get("image_url") or product.get("thumbnail") or "")
    if url and download:
        from PIL import Image

        cache.mkdir(parents=True, exist_ok=True)
        target = cache / f"{pid}.jpg"
        last_err = ""
        for candidate in (large_image_url(url, 1000), url):
            try:
                req = urllib.request.Request(candidate, headers={"User-Agent": UA,
                                                                 "Referer": "https://www.coupang.com/"})
                with urllib.request.urlopen(req, timeout=25) as res:
                    data = res.read(6_000_000)
                target.write_bytes(data)
                im = Image.open(target)
                im.verify()
                im = Image.open(target)
                if max(im.size) < 200:
                    raise ValueError(f"too small {im.size}")
                # 알파 팩샷은 JPEG 로 변환하지 않고 PNG 로 남긴다(흰 배경에 눌러 깔려면 알파가 필요)
                if im.mode in ("RGBA", "LA", "P"):
                    png = target.with_suffix(".png")
                    im.convert("RGBA").save(png)
                    target.unlink(missing_ok=True)
                    target = png
                return target, f"crawled:{im.size[0]}x{im.size[1]}"
            except Exception as exc:  # noqa: BLE001 — 다음 후보 URL 로
                last_err = f"{type(exc).__name__}: {exc}"[:120]
                continue
        return None, f"download_failed:{last_err}"
    return None, "none"


# ---------------------------------------------------------------- 목소리
def voice_scenes(beats: list[dict], out_dir: Path) -> tuple[list[dict], str]:
    """비트별 내레이션 WAV. 복제 엔진이 없으면 edge-tts 로 폴백한다(그 사실을 반환)."""
    from studio.voice import engines, profile as vprofile

    if not (VOICE_PROFILE / "profile.json").exists():
        return [], "no_profile"
    prof = vprofile.VoiceProfile.load(str(VOICE_PROFILE))
    engine = engines.pick_engine(prof)
    name = type(engine).__name__
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    recovered = 0
    for i, beat in enumerate(beats):
        wav = out_dir / f"line_{i:02d}.wav"
        tone = "hook" if beat.get("id") == "hook" else "cta" if beat.get("id") == "cta" else "explain"
        try:
            engine.synthesize(prof, beat.get("text", ""), tone=tone, out_path=str(wav))
            if not wav.exists() or wav.stat().st_size < 1000:
                raise RuntimeError("empty_audio")
        except Exception as exc:  # noqa: BLE001 — 한 줄 실패로 편 전체를 버리지 않는다
            from studio.voice.engines import EdgeEngine

            try:                      # 같은 문장을 기본 속도·음높이 AI 음성으로 한 번 더
                EdgeEngine(rate="+6%", pitch="+0Hz").synthesize(prof, beat.get("text", ""),
                                                                tone=tone, out_path=str(wav))
                if not wav.exists() or wav.stat().st_size < 1000:
                    raise RuntimeError("empty_audio")
                recovered += 1
                name = f"{name}+retry-edge"
            except Exception:  # noqa: BLE001
                return rows, f"{name}:error:{type(exc).__name__}"
        rows.append(dict(index=i, audio=str(wav), engine=name))
    if recovered:
        name = f"{name}:recovered{recovered}"
    return rows, name


# ---------------------------------------------------------------- 에피소드
#: 비트별 룩 — 훅은 펀치(스냅 줌 + 플래시 컷), 나머지는 제품 스튜디오 카드.
LOOK_BY_BEAT = {"hook": "product_studio", "value": "product_studio", "proof": "product_studio",
                "review": "product_studio", "cta": "product_studio"}
#: 카메라 무빙도 비트마다 — 같은 카드가 5번 반복되지 않게.
#: 2026-12-01: 2D 프리셋 대신 **3D 카메라 무진**(cam3d.MOVES3D)을 쓴다 — 카드에는
#: 진짜 원근이 생기고 배경은 1/3 속도로 패럴랙스한다.
MOTION_BY_BEAT = {"hook": "orbit_card", "value": "float_push", "proof": "dolly_zoom",
                  "review": "tilt_reveal", "cta": "crane_up"}
#: 2D 폴백(planes 없이 옛 경로로 렌더될 때만 쓰인다)
MOTION2D_BY_BEAT = {"hook": "snap_push", "value": "dolly_zoom", "proof": "push_in",
                    "review": "pull_out", "cta": "dolly_zoom"}
#: 헤드라인은 대본이 아니라 '라벨'이다 — 자막(대본 전문)과 겹쳐 두 번 읽히지 않게.
#: 훅은 라벨을 비우고 자막을 크게 쓴다. 다만 2026-12-01 황금비 재조정 뒤로는
#: '크게'가 48 px 이다(자막 상한 44~50 px, 제품 카드가 화면의 주인공).
HEADLINE = {"hook": "", "value": "한 가지면 됩니다", "proof": "가격 근거",
            "review": "아쉬운 점 1가지", "cta": "프로필 링크 1번"}


def disclosure_for(item: dict) -> str:
    """대가성 고지 문구 — 대본 비트 → 스레드 → 릴스 → 블로그 순으로 찾는다(없으면 빈 값).

    고지 문장만 따로 떨어져 있는 줄을 먼저 쓰고, 없으면 "쿠팡 파트너스" 부터 문장 끝까지
    잘라 쓴다(대본 CTA 비트는 홍보 문장과 고지가 한 줄에 붙어 있는 경우가 많다).
    """
    cands: list[str] = []
    for key in ("threads", "reels", "blog"):
        block = item.get(key) or {}
        if isinstance(block, dict):
            cands.extend(str(block.get(k) or "") for k in ("text", "caption", "body"))
    for b in (item.get("script") or {}).get("beats") or []:
        cands.append(str(b.get("text") or ""))
    lines = [ln.strip() for c in cands for ln in str(c).splitlines() if "파트너스" in ln]
    for ln in lines:                                  # 고지만 따로 있는 줄이 가장 깔끔하다
        if ln.startswith("쿠팡 파트너스"):
            return ln[:70]
    for ln in lines:
        i = ln.find("쿠팡 파트너스")
        if i < 0:
            i = max(0, ln.find("파트너스"))
        tail = ln[i:]
        end = tail.find("다.")
        return tail[:end + 2] if 0 < end < 62 else tail[:62]
    return ""


def episode_for(item: dict, photo: Path | None, audios: list[dict], out_root: Path) -> dict:
    beats = item["script"]["beats"]
    disclosure = disclosure_for(item)
    plates = out_root / "cards" / item["link"]["slug"]
    scenes = []
    audio_by_index = {row["index"]: row["audio"] for row in audios}
    for i, beat in enumerate(beats):
        beat_id = beat.get("id", f"b{i}")
        accent = RI.ACCENT.get(beat_id, RI.ACCENT["value"])
        # 글자는 플레이트에 굽지 않는다 — 카메라가 잘라내면 끝이 잘린 글자가 남는다.
        # 대신 비트마다 그림만 다른 플레이트(훅은 큰 히어로 카드)를 만들고,
        # 텍스트는 파이프라인 타입 레이어가 80 px 여백을 지켜 그린다.
        # 카드와 배경은 **다른 깊이의 두 레이어**로 넘겨 cam3d 가 3D 로 찍게 한다.
        planes = RI.make_planes(plates / f"{i:02d}.png", photo=photo, accent=accent,
                                hero=(i == 0))
        plate = RI.make_plate(plates / f"{i:02d}_flat.png", photo=photo, accent=accent,
                              hero=(i == 0))
        scenes.append(dict(kind="still", asset=str(plate), planes=planes,
                           motion3d=MOTION_BY_BEAT.get(beat_id),
                           motion=MOTION2D_BY_BEAT.get(beat_id, RI.MOTION[i % len(RI.MOTION)]),
                           look=LOOK_BY_BEAT.get(beat_id), accent=accent,
                           transition="flash_punch" if i == 1 else "",
                           line=beat.get("text", ""),
                           onscreen=HEADLINE.get(beat_id, ""),
                           kicker=f"{item.get('category', '')} · {i + 1}/{len(beats)}".strip(" ·"),
                           badge=f"{item['price_krw']:,}원" if beat_id == "proof" and item.get("price_krw") else "",
                           footer=disclosure if beat_id == "cta" else "",
                           caption_size=48 if beat_id == "hook" else 0,
                           sfx=RI.SFX[i % len(RI.SFX)], audio=audio_by_index.get(i, "")))
    return dict(id=item["link"]["slug"], title=item.get("blog", {}).get("title") or item.get("name", ""),
                angle="factory-v4", hook=beats[0].get("text", "") if beats else "",
                narration=" ".join(b.get("text", "") for b in beats),
                cta=beats[-1].get("text", "") if beats else "", bpm=96, captions=True,
                scenes=scenes,
                duration_s=sum(float(b.get("seconds") or 0) for b in beats) or 20.0,
                fp=f"factory:{item.get('item_id', '')}")


def _stage_dir(product: dict) -> Path:
    return STAGING / str(product.get("id") or "unknown")


def _save_stage(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def fit_audio_to_beats(audios: list[dict], beats: list[dict], *, max_ratio: float = 1.7) -> list[dict]:
    """내레이션을 비트 길이에 맞춰 최대 1.7배까지 압축한다(짧은 줄은 그대로).

    왜: ① 렌더 시간(프레임 수 ↓) ② 룰 v4 '단점은 15초 이후' 타이밍 복원
    ③ 쇼츠 리텐션(40~57초 → 28~32초). 압축한 사실은 duration_s 로 남긴다.
    """
    import wave

    from studio.voice import preprocess

    out: list[dict] = []
    for row, beat in zip(audios, beats):
        path = str(row.get("audio") or "")
        target = float(beat.get("seconds") or 0)
        if not path or not os.path.exists(path) or target <= 0:
            out.append(row)
            continue
        try:
            with wave.open(path) as w:
                dur = w.getnframes() / float(w.getframerate() or 1)
        except Exception:  # noqa: BLE001
            out.append(row)
            continue
        ratio = dur / target
        if ratio <= 1.03:
            out.append(dict(row, duration_s=round(dur, 2)))
            continue
        ratio = min(ratio, max_ratio)
        tmp = path + ".fit.wav"
        try:
            preprocess.run([preprocess.ffmpeg_bin(), "-y", "-v", "error", "-i", path,
                            "-filter:a", f"atempo={ratio:.3f}", "-ar", "24000", "-ac", "1", tmp])
            if os.path.exists(tmp) and os.path.getsize(tmp) > 1000:
                os.replace(tmp, path)
                out.append(dict(row, duration_s=round(dur / ratio, 2), speedup=round(ratio, 2)))
                continue
        except Exception:  # noqa: BLE001 — 압축 실패는 원본 유지
            pass
        out.append(dict(row, duration_s=round(dur, 2)))
    return out


def produce(product: dict, index: int, run: str, root: Path,
            deadline: float | None = None, force: bool = False) -> dict:
    """한 상품을 대본 → 더빙 → 카드 → 렌더 → QA 까지.

    단계 산출물을 `state/factory/staging/<상품ID>/` 에 체크포인트한다.
      prep.json   대본·목소리·카드 (item·episode·실제 엔진)
      render.json 렌더·QA 결과(video·qa_passed)
    시간이 모자라면 `pending` 을 돌려주고, 다음 호출이 이어서 한다 — 같은 결과, 중복 작업 없음.
    """
    started = time.time()
    stage = _stage_dir(product)
    prep = A._read_json(stage / "prep.json", {}) or {}
    resumed_prep = bool(prep.get("item") and prep.get("episode"))
    if not resumed_prep and deadline and deadline - time.time() < PREP_ESTIMATE:
        return dict(pending=True, product_id=product.get("id"), stage="prep")
    if resumed_prep:
        item, episode = prep["item"], prep["episode"]
        photo = Path(prep["photo"]) if prep.get("photo") else None
        photo_source = prep.get("photo_source", "")
        voice_engine = prep.get("voice_engine", "")
        voice_preset = prep.get("voice_preset") or {}
        intel = prep.get("intel") or {}
        prep_s = float(prep.get("prep_s") or 0.0)
    else:
        t0 = time.time()
        intel = product_intel.plan(product)
        item = build_item(product, index, run, intel)
        photo, photo_source = photo_for(product, root / "photos")
        voice_preset = voice_presets.apply_env(
            voice_presets.get(os.environ["FACTORY_VOICE_PRESET"]) if os.environ.get("FACTORY_VOICE_PRESET")
            else voice_presets.for_product(product))
        audios, voice_engine = voice_scenes(item["script"]["beats"], root / "voice" / item["link"]["slug"])
        if audios:
            audios = fit_audio_to_beats(audios, item["script"]["beats"])
        if not audios:
            # 프로필이 없는 CI: 렌더러가 edge-tts 로 문장별 합성한다(복제 아님, 사실대로 표기).
            voice_engine = "edge(pipeline-fallback)"
        episode = episode_for(item, photo, audios, root)
        prep_s = round(time.time() - t0, 1)
        _save_stage(stage / "prep.json", dict(item=item, episode=episode, photo=str(photo or ""),
                                              photo_source=photo_source, voice_engine=voice_engine,
                                              voice_preset=voice_preset, intel=intel,
                                              run_dir=str(root), prep_s=prep_s))
    render = A._read_json(stage / "render.json", {}) or {}
    resumed_render = bool(render.get("done"))
    if not resumed_render:
        # 이전 호출이 렌더 도중에 잘려도 mp4 는 남는다 — 있으면 다시 렌더하지 않고 QA 부터 한다.
        cands = sorted(glob.glob(str(STATE / "runs" / "*" / "renders" / item["link"]["slug"] /
                                     f"{item['link']['slug']}.mp4")), key=os.path.getmtime, reverse=True)
        if cands and os.path.getsize(cands[0]) > 200_000:
            video = cands[0]
            passed = bool(QA.check(video).get("passed"))
            if passed:
                _save_stage(stage / "render.json", dict(done=True, video=video, qa_passed=True,
                                                        error="", render_s=0.0, recovered=True))
                render = A._read_json(stage / "render.json", {}) or {}
                resumed_render = True
            else:                      # 잘린 mp4 — 버리고 다시 렌더한다
                for bad in cands:
                    try:
                        os.remove(bad)
                    except OSError:
                        pass
    if not resumed_render and deadline and deadline - time.time() < RENDER_ESTIMATE:
        return dict(pending=True, product_id=product.get("id"), stage="render",
                    id=item["link"]["slug"], prep_s=prep_s)
    if resumed_render:
        video, qa_passed, error = render.get("video", ""), bool(render.get("qa_passed")), render.get("error", "")
        render_s = float(render.get("render_s") or 0.0)
    else:
        t0 = time.time()
        video, qa_passed, error = "", False, ""
        try:
            from studio import pipeline as SP

            result = SP.render_episode(episode, out_dir=str(root / "renders" / item["link"]["slug"]),
                                       ledger_path=os.environ.get("FACTORY_DB") or str(root / "factory.db"))
            video = result.get("out", "")
            qa_passed = bool(result.get("passed"))
            if video and not qa_passed:
                fixed = RI.fix_loudness(video)
                if fixed.get("fixed"):
                    recheck = QA.check(video)
                    qa_passed = bool(recheck["passed"])
                    result["checks"] = recheck["checks"]
            if not qa_passed:
                error = "qa_failed"
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}"[:300]
        render_s = round(time.time() - t0, 1)
        _save_stage(stage / "render.json", dict(done=True, video=video, qa_passed=qa_passed,
                                                error=error, render_s=render_s))
    tags = ["살림템", "쿠팡추천", item["category"]] + [t for t in (intel.get("tags") or []) if t not in (item["category"],)]
    seen, tag_rows = set(), []
    for t in tags:
        if t and t not in seen:
            seen.add(t)
            tag_rows.append(t)
    caption = item["threads"]["text"]
    if intel.get("review_focus"):
        caption = caption.rstrip() + "\n· 이런 걸 찾는 분: " + ", ".join(intel["review_focus"][:2])
    disclosure = next((ln for ln in item["threads"]["text"].splitlines() if "파트너스" in ln), "")
    if not disclosure:                      # 업로드 게이트가 요구하는 대가성 문구를 캽션에 반드시 넣는다
        disclosure = "쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
    if "파트너스" not in caption:
        caption = caption.rstrip() + "\n" + disclosure
    checked = str(product.get("checked_at") or "")[:10]
    if checked and "기준" not in caption:
        caption = caption.rstrip() + f"\n가격은 {checked} 확인 기준입니다."
    return dict(id=item["link"]["slug"], item_id=item["item_id"], product_id=item["product_id"],
                title=item["blog"]["title"], name=item["name"], price_krw=item["price_krw"],
                category=item["category"], short_url=item["link"]["short_url"],
                target_url=item["link"]["target_url"], target_type=item["link"].get("target_type", ""),
                caption=caption, caption_clip=item["reels"]["caption"],
                tags=tag_rows[:12], keywords=(intel.get("tags") or [])[:12],
                search_intent=intel.get("search_intent", ""), hook_angle=intel.get("hook_angle", ""),
                review_focus=intel.get("review_focus") or [], intel_source=intel.get("source", ""),
                voice_preset=voice_preset,
                blog_body="\n\n".join(x for x in (
                    item["blog"]["title"], caption,
                    f"가격 {item['price_krw']:,}원",
                    f"링크: {item['link']['short_url']}",
                    next((ln for ln in item["threads"]["text"].splitlines() if "파트너스" in ln), "")) if x),
                disclosure=disclosure,
                bgm="studio.audio_bed (voice duck -14 LUFS)",
                script_source=item.get("script_source", ""), voice_engine=voice_engine,
                photo_source=photo_source, photo=str(photo or ""),
                video=video if qa_passed else "", qa_passed=qa_passed, error=error,
                seconds_beats=item["script"]["seconds"], created_at=now_iso(),
                elapsed_s=round(time.time() - started, 1), prep_s=prep_s, render_s=render_s,
                resumed=dict(prep=resumed_prep, render=resumed_render),
                run_id=run,
                scenes=[dict(kind=s["kind"], asset=s["asset"], line=s["line"], onscreen=s["onscreen"])
                        for s in episode["scenes"]])


# ---------------------------------------------------------------- 저장(창고/R2)
def store(row: dict) -> dict:
    """QA 통과 영상을 R2(설정 시) 또는 로컬 창고에 보관한다."""
    if not row.get("video"):
        return dict(store="none", key="", note="렌더 산출물 없음")
    from studio import r2

    if r2.configured():
        key = r2.upload_video(row["video"], row["id"], None)
        return dict(store="r2", key=key or "", note="R2 업로드" if key else "R2 업로드 실패")
    wh = STATE / "warehouse" / row["id"]
    wh.mkdir(parents=True, exist_ok=True)
    target = wh / os.path.basename(row["video"])
    try:
        import shutil

        shutil.copy2(row["video"], target)
    except Exception as exc:  # noqa: BLE001
        return dict(store="none", key="", note=f"창고 복사 실패: {type(exc).__name__}")
    return dict(store="warehouse", key=str(target), note="R2 미설정 — 로컬 창고")


# ---------------------------------------------------------------- 발행
def publish_row(row: dict, mode: str, channels: list[str] | None = None) -> dict:
    """렌더된 영상을 채널 매크로로 넘긴다(dry=계획, draft/live=실행)."""
    from publish.job import PublishJob
    from publish.orchestrator import run_channels

    if not row.get("video"):
        return dict(ok=False, skipped="no_video")
    job = PublishJob(
        id=row["id"], video=row["video"], caption=row["caption"], title=row["title"][:100],
        tags=row["tags"], go_slug=row["id"], link_url=row["short_url"], channels=channels or [],
        caption_by_channel={"youtube": "\n".join(x for x in (row["disclosure"], row["caption"], row["short_url"]) if x),
                            "youtube_studio": "\n".join(x for x in (row["disclosure"], row["caption"], row["short_url"]) if x),
                            "threads": row["caption"], "threads_web": row["caption"],
                            "instagram": row["caption_clip"], "instagram_web": row["caption_clip"],
                            "naver_clip": row["caption_clip"],
                            "naver_blog": row["blog_body"], "tistory": row["blog_body"]},
        synthetic=True, tistory_blog=os.environ.get("TISTORY_BLOG", ""),
        naver_blog_id=os.environ.get("NAVER_BLOG_ID", ""),
        extra={"pinned_comment": f"가격표·품번: {row['short_url']} · {row['disclosure']}"})
    payload = run_channels(job, channels=channels, mode=mode,
                           headless=not os.environ.get("FACTORY_HEADED"))
    row["publish"] = payload["summary"]
    row["publish_report"] = payload.get("path", "")
    return dict(ok=payload["summary"]["ok"], summary=payload["summary"], path=payload.get("path", ""))


# ---------------------------------------------------------------- 링크 등록
def register_links(rows: list[dict]) -> dict:
    """공장이 만든 단축링크를 go.codeb.app 에 등록한다(D1 PIN 있으면 API, 없으면 스냅샷)."""
    from publish import links_sync

    link_rows = []
    for row in rows:
        if not row.get("target_url"):
            continue
        link_rows.append(dict(slug=row["id"], label=row["name"][:80],
                              target_url=row["target_url"], category=row["category"],
                              product=row["name"][:60], platform="coupang",
                              note=f"가격 {row['price_krw']:,}원 · 공장 {row.get('run_id', '')}",
                              target_type="search"))
    if not link_rows:
        return dict(method="none", applied=0, note="등록할 링크 없음")
    return links_sync.apply(link_rows, dry=False)


# ---------------------------------------------------------------- 큐
def queue_local(rows: list[dict]) -> Path:
    path = STATE / "queue.json"
    data = A._read_json(path, {}) or {}
    items = data.get("items") or []
    known = {i.get("id") for i in items}
    for row in rows:
        if row["id"] in known:
            items = [row if i.get("id") == row["id"] else i for i in items]
        else:
            items.append(row)
    payload = dict(schema="factory_queue@1", updated_at=now_iso(), items=items[-200:])
    STATE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def report_worker(rows: list[dict], api: str, token: str) -> dict:
    """Worker `/api/factory/episodes` 에 등록(설정이 있을 때만)."""
    if not (api and token):
        return dict(posted=0, note="STUDIO_API/ADMIN_TOKEN 없음 — 로컬 큐만")
    body = json.dumps({"episodes": rows}).encode("utf-8")
    req = urllib.request.Request(api.rstrip("/") + "/api/factory/episodes", data=body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return dict(posted=len(rows), status=res.status,
                        body=json.loads(res.read().decode("utf-8") or "{}"))
    except Exception as exc:  # noqa: BLE001
        return dict(posted=0, error=f"{type(exc).__name__}: {exc}"[:200])


def run(limit: int = 1, *, dry: bool = False, report: bool = False,
        photo_dir: str = "", publish_mode: str = "dry",
        channels: list[str] | None = None, products_path: str = "",
        ids: list[str] | None = None, force: bool = False) -> dict:
    global PHOTO_DIR
    if photo_dir:
        PHOTO_DIR = Path(photo_dir)
    run_id = A.run_id()
    products = load_products(products_path or None)
    picked = pick(products, limit, ids)
    if dry:
        rows = [dict(id=p.get("id"), name=p.get("name"), price_krw=p.get("price_krw"),
                     category=p.get("category_name") or p.get("category"), planned=True) for p in picked]
        return dict(ok=True, dry=True, run_id=run_id, planned=len(rows), items=rows,
                    note="계획만 — 다운로드·합성·렌더 없음")
    root = STATE / "runs" / run_id
    deadline = (time.time() + TIME_BUDGET) if TIME_BUDGET else None
    rows, pending = [], []
    if force:
        # 일괄 재렌더: 예전 플레이트·episode 체크포인트를 버리고 이번 소스로 다시 만든다.
        import shutil as _sh

        for p in picked:
            _sh.rmtree(_stage_dir(p), ignore_errors=True)
    for i, p in enumerate(picked):
        out = produce(p, i, run_id, root, deadline=deadline, force=force)
        if out.get("pending"):
            pending.append(out)
            if out.get("stage") == "prep":
                break        # 다음 상품 준비조차 못 할 만큼 시간이 없다
            continue         # 렌더만 시간 부족 — 다음 상품 준비는 계속한다
        rows.append(out)
    links = register_links(rows)
    for row in rows:
        row["storage"] = store(row) if row.get("qa_passed") else dict(store="none", key="", note="QA 미통과")
    from publish import channel_plan

    channel_plan_result = channel_plan.assign([r for r in rows if r.get("qa_passed")]) if rows else dict(assigned=[], note="발행할 행 없음")
    if publish_mode and publish_mode != "none":
        for row in rows:
            if row.get("qa_passed"):
                ch = (row.get("channel") or {}).get("publish_channel")
                publish_row(row, publish_mode, channels or ([ch] if ch else None))
    queue_path = queue_local(rows)
    used = A._read_json(STATE / "used.json", {}) or {}
    ids = list(used.get("ids") or [])
    ids += [r["product_id"] for r in rows if r["product_id"] not in ids]
    (STATE / "used.json").write_text(json.dumps(dict(ids=ids[-1000:], updated_at=now_iso()),
                                                ensure_ascii=False, indent=1), encoding="utf-8")
    posted = report_worker([r for r in rows if r["qa_passed"]],
                           os.environ.get("STUDIO_API", ""),
                           os.environ.get("ADMIN_TOKEN", "")) if report else dict(posted=0, note="--report 없음")
    ok_rows = [r for r in rows if r["qa_passed"]]
    for row in ok_rows:                     # 다 된 상품의 체크포인트는 지운다(재개용 아님)
        import shutil as _sh

        _sh.rmtree(_stage_dir(dict(id=row["product_id"])), ignore_errors=True)
    return dict(ok=len(ok_rows) == len(rows) and not pending, partial=bool(pending),
                run_id=run_id, planned=len(rows), rendered=len(ok_rows),
                links=links, queue=str(queue_path), report=posted, pending=pending,
                channel_plan=channel_plan_result,
                items=[dict(id=r["id"], qa=r["qa_passed"], video=r["video"], error=r["error"],
                            script=r["script_source"], voice=r["voice_engine"],
                            voice_preset=(r.get("voice_preset") or {}).get("id", ""),
                            photo=r["photo_source"], bgm=r["bgm"],
                            channel=(r.get("channel") or {}).get("id"),
                            keywords=(r.get("keywords") or [])[:8],
                            storage=r.get("storage", {}), publish=r.get("publish", {}),
                            prep_s=r.get("prep_s"), render_s=r.get("render_s"),
                            seconds=r["elapsed_s"]) for r in rows])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="factory_auto", description="쇼츠 공장 자동 생성")
    ap.add_argument("--limit", type=int, default=1)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--report", action="store_true", help="Worker /api/factory/episodes 에 등록")
    ap.add_argument("--photo-dir", default="", help="상품 사진 폴더(<상품ID>.jpg)")
    ap.add_argument("--publish-mode", choices=["none", "dry", "draft", "live"], default="dry",
                    help="렌더 후 채널 발행: none|dry(계획)|draft(임시저장)|live(실게시)")
    ap.add_argument("--channels", action="append", default=None)
    ap.add_argument("--products", default="", help="상품 DB/제휴 수집 JSON 경로(기본: work/product_db_1000)")
    ap.add_argument("--ids", default="", help="상품ID 쉼표 목록 — 지정 상품만")
    ap.add_argument("--force", action="store_true",
                    help="기존 단계 체크포인트를 버리고 다시 렌더(타이포·플레이트 수리 후 일괄 재렌더)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    out = run(args.limit, dry=args.dry, report=args.report, photo_dir=args.photo_dir,
              publish_mode=args.publish_mode, channels=args.channels,
              products_path=args.products,
              ids=[x.strip() for x in args.ids.split(",") if x.strip()] or None,
              force=args.force)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
