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
import re
import subprocess  # noqa: F401 — render_fast() 가 구간 렌더 자식 프로세스를 띄운다
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parents[1]
KST = timezone(timedelta(hours=9))
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import autopilot_pipeline as A  # noqa: E402
import render_items as RI  # noqa: E402
from studio import korean_text as K  # noqa: E402
from studio import qa as QA  # noqa: E402
from studio import product_intel  # noqa: E402
from studio import script_engine as SE  # noqa: E402
from studio import script_rules as R  # noqa: E402
from studio.voice import presets as voice_presets  # noqa: E402

STATE = Path(os.environ.get("FACTORY_STATE_DIR") or (REPO / "state" / "factory"))
#: 단계 체크포인트 폴더(상품ID별). 한 호출이 시간 안에 못 끝내도 다음 호출이 이어서 한다.
STAGING = Path(os.environ.get("FACTORY_STAGING_DIR") or (STATE / "staging"))#: 단계별 예상 소요(초). 실측 2026-12-01 — 대본+더빙+카드 ≈ 60~70초, 렌더+QA 1편 ≈ 190~210초.
PREP_ESTIMATE = float(os.environ.get("FACTORY_PREP_ESTIMATE") or 80.0)
RENDER_ESTIMATE = float(os.environ.get("FACTORY_RENDER_ESTIMATE") or 270.0)
#: 한 호출이 쓸 수 있는 시간(초). 0 이면 제한 없음(원래 동작).
TIME_BUDGET = float(os.environ.get("FACTORY_TIME_BUDGET") or 0.0)
PRODUCTS = Path(os.environ.get("FACTORY_PRODUCTS")
                or (A.DEFAULT_PRODUCTS if Path(A.DEFAULT_PRODUCTS).exists()
                    else (REPO / "data" / "products_1000.json")))
PHOTO_DIR = Path(os.environ.get("FACTORY_PHOTO_DIR") or (WORKSPACE / "work" / "product_db_1000" / "images"))
#: 실사진이 없는 상품은 렌더하지 않는다(검은 화면은 편이 아니라 사고다). 2026-12-01 수리.
REQUIRE_PHOTO = os.environ.get("FACTORY_REQUIRE_PHOTO", "1") not in ("0", "false", "False", "")
#: 구간 병렬 렌더(2코어 박스에서 300초 안에 끝내기) — 기본 켜짐.
RENDER_PARALLEL = os.environ.get("FACTORY_RENDER_PARALLEL", "1") not in ("0", "false", "False", "")
RENDER_SEG = int(os.environ.get("FACTORY_RENDER_SEG") or 4)
RENDER_WORKERS = int(os.environ.get("FACTORY_RENDER_WORKERS") or 2)
#: 쿠팡 파트너스 웹에서 만든 단축링크 파일(사진·제휴주소가 들어 있다).
MANUAL_GLOB = os.environ.get("FACTORY_MANUAL_LINKS") or str(REPO / "data" / "products_manual_*.json")
VOICE_PROFILE = Path(os.environ.get("FACTORY_VOICE_PROFILE") or (WORKSPACE / "work" / "voice_profiles" / "john"))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def now_iso() -> str:
    return A.now_iso()


def load_products(path: str | Path | None = None) -> list[dict]:
    """상품 DB 또는 제휴 수집 파일(`crawlers/out/products_manual_*.json`).

    제휴 수집 파일은 `offers[0]` 에 실제 단축 링크·썸네일·할인율이 들어 있다 — 그 값을 그대로 쓴다.

    2026-12-01 수리: 기본 DB 1,059건은 `image_url` 이 전부 비어 렌더가 검은 화면으로 나왔다.
    기본 DB 를 읽을 때는 수동 제휴 파일(사진·단축링크 보유)을 **먼저** 합치고, 같은 상품ID 는
    사진·링크가 있는 쪽 값을 남긴다(없는 값을 추정으로 채우지 않는다).
    """
    if path:
        src = Path(path)
        db = json.loads(src.read_text(encoding="utf-8"))
        return [_normalize(p) for p in (db.get("products") or [])]

    merged: dict[str, dict] = {}
    for extra in sorted(glob.glob(MANUAL_GLOB)):
        try:
            manual = json.loads(Path(extra).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for raw in manual.get("products") or []:
            row = _normalize(raw)
            pid = str(row.get("id") or "")
            if pid:
                # 2026-12-03 수리: 예전에는 뒤 파일이 통째로 덮었다. `products_manual_20261201_cf.json`
                # 의 price_krw=0·빈 제휴링크가 앞 파일의 8,420원·단축링크를 지워, 보조배터리 대본이
                # "8,420원" 대신 가격 없이 나가고 제휴 링크도 사라졌다(실측). 이제 칸별로 채운다.
                merged[pid] = _merge_product(merged.get(pid), row)

    # 워커 카탈로그 동기화분(`tools/catalog_sync.py` → data/products_live.json).
    # D1 에는 있지만 로컬 1,059건에 없어 `product_not_in_db` 로 실패하던 상품을 여기서 메운다.
    live = Path(os.environ.get("FACTORY_LIVE_PRODUCTS") or (REPO / "data" / "products_live.json"))
    if live.exists():
        try:
            for raw in (json.loads(live.read_text(encoding="utf-8")) or {}).get("products") or []:
                pid = str(raw.get("id") or raw.get("product_id") or "")
                if not pid:
                    continue
                row = dict(raw, id=pid, product_id=pid)
                row = dict(row, image_url=large_image_url(str(row.get("image_url") or "")))
                merged[pid] = _merge_product(merged.get(pid), row) if pid in merged else row
        except (OSError, ValueError):
            pass

    base = json.loads(Path(PRODUCTS).read_text(encoding="utf-8")) if Path(PRODUCTS).exists() else {}
    if not base.get("products"):
        print(f"factory: 상품 DB 가 비었다 — 경로 {PRODUCTS}", file=sys.stderr)
    for raw in base.get("products") or []:
        row = _normalize(raw)
        pid = str(row.get("id") or "")
        if not pid:
            continue
        old = merged.get(pid)
        # 수동 제휴 행의 사진·단축링크·확인된 가격을 유지하고, 기본 DB 의 빈 칸만 채운다.
        merged[pid] = _merge_product(row, old) if old else row
    _apply_reviews(list(merged.values()))
    return _apply_photo_overlay(list(merged.values()))


def _apply_reviews(rows: list[dict]) -> None:
    """`data/reviews_cache.json`(크롤러가 모은 실구매 리뷰)을 상품의 `reviews` 로 붙인다.

    2026-12-02 존 님 "리뷰 내용도 없어" — 크롤러 D1/R2 에는 리뷰 57건이 있었지만 상품 DB 에는
    리뷰 칸이 없어 대본 엔진이 `review_basis=info` 로 내려가 있었다. 여기서 원문을 붙이면
    `studio/product_intel` 이 `review_basis=reviews` 로 올라가 리뷰 인용 장면이 나간다.
    캐시가 없으면 아무것도 바꾸지 않는다(지어내지 않는다).
    """
    cache = Path(os.environ.get("FACTORY_REVIEWS_CACHE") or (REPO / "data" / "reviews_cache.json"))
    if not cache.exists():
        return
    try:
        by_product = (json.loads(cache.read_text(encoding="utf-8")) or {}).get("by_product") or {}
    except ValueError:
        return
    for row in rows:
        if str(row.get("reviews") or "").strip():
            continue                      # 자료 파일에 이미 리뷰가 있으면 그대로 둔다
        texts = by_product.get(str(row.get("id") or "")) or []
        if texts:
            row["reviews"] = "\n".join(str(t)[:400] for t in texts[:12])
            row["review_count"] = len(texts)


def _apply_photo_overlay(rows: list[dict]) -> list[dict]:
    """`data/photos.json`(사진 창고)의 CDN 주소를 상품 `image_url` 로 붙인다.

    CDN 은 인증이 없어 GitHub Actions 에서도 내려받는다. 창고에 없는 상품은
    `image_url` 이 빈 상태로 남고, 사진 게이트가 렌더에서 건너뛴다.
    """
    path = Path(os.environ.get("FACTORY_PHOTO_OVERLAY") or (REPO / "data" / "photos.json"))
    if not path.exists():
        return rows
    try:
        items = (json.loads(path.read_text(encoding="utf-8")) or {}).get("items") or {}
    except (OSError, ValueError):
        return rows
    for row in rows:
        hit = items.get(str(row.get("id") or ""))
        if hit and hit.get("cdn"):
            row["image_url"] = hit["cdn"]
            row["photo_bank"] = dict(size=hit.get("size"), source=hit.get("source"),
                                      at=hit.get("at"))
    return rows


def _merge_product(base: dict | None, extra: dict | None) -> dict:
    """상품 두 행을 **칸별로** 합친다 — 있는 값을 빈 값으로 지우지 않는다.

    `extra`(수동 제휴·워커 카탈로그)가 우선이고, 비어 있는 칸만 `base` 로 메운다.
    가격은 0 보다 실제 값이 우선이고, 둘 다 있으면 `extra` 가 최신·검증된 값이다.
    """
    out = dict(base or {})
    for key, value in (extra or {}).items():
        blank = value is None or (isinstance(value, str) and not value.strip()) \
            or (isinstance(value, (int, float)) and value == 0)
        if blank:
            out.setdefault(key, value)
            continue
        out[key] = value
    return out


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
        reviews=(p.get("reviews") or o.get("reviews") or ""),
        review_count=int(p.get("review_count") or o.get("review_count") or 0),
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


def photo_ready(product: dict) -> bool:
    """사진이 실제로 있을 수 있는 상품인가 — 로컬 파일 또는 CDN URL(다운로드 전 판단)."""
    pid = str(product.get("id") or product.get("product_id") or "")
    if pid and any((PHOTO_DIR / f"{pid}{ext}").exists() for ext in (".jpg", ".png")):
        return True
    return bool(str(product.get("image_url") or product.get("thumbnail") or ""))


def pick(products: list[dict], limit: int, ids: list[str] | None = None) -> list[dict]:
    """이번 실행에서 렌더할 상품 — **사진이 있는 상품을 먼저** 고른다."""
    if ids:
        wanted = [str(i) for i in ids]
        chosen = [p for i in wanted for p in products
                  if str(p.get("id")) == i or str(p.get("product_id")) == i]
        # 2026-12-03: 없는 ID 를 주면 **다른 상품을 대신 렌더하지 않는다**(빈 목록).
        # 예전에는 회전 풀에서 다른 상품을 골라, 큐가 시킨 상품과 다른 영상을 그 작업의 결과로
        # 보고할 수 있었다(내용·자막 불일치). 없는 것은 없는 대로 돌려준다.
        return chosen[:limit]
    history = A._read_json(STATE / "used.json", {}) or {}
    used = set(history.get("ids") or [])
    # 2026-12-03 수리: 워커 카탈로그 동기화분(products_live.json)에는 상품명이 null 인 행이
    # 있다(327건 중 16건). 그 행은 사진 URL 이 있어 사진 게이트를 통과했고, 이름 없는 편
    # ("30,800원? 구성부터 확인해 보세요")이 자동 후보 1·2순위로 뽑혔다(실측). 자동 선택에서는
    # 이름 없는 상품을 뺀다. `ids` 로 명시한 상품은 위에서 그대로 돌려준다(대체 렌더 금지 원칙).
    products = [p for p in products if str(p.get("name") or "").strip()]
    ranked = sorted(products, key=lambda p: (0 if (not REQUIRE_PHOTO or photo_ready(p)) else 1,
                                             -(p.get("conversion_fit") or 0),
                                             -(p.get("est_commission_krw") or 0),
                                             str(p.get("id") or "")))
    fresh = [p for p in ranked if str(p.get("id")) not in used]
    pool = fresh or ranked
    if REQUIRE_PHOTO:
        ready = [p for p in pool if photo_ready(p)]
        if ready:
            pool = ready            # 사진 있는 후보 안에서만 돌린다(회전이 사진 없는 상품을 끌어오지 않게)
    if pool and os.environ.get("FACTORY_ROTATE_BY_DATE", "1") not in ("0", "false", ""):
        # CI 는 매 실행이 빈 상태다 — 날짜로 시작점을 돌려 같은 상품만 반복하지 않게 한다.
        offset = datetime.now(KST).toordinal() % len(pool)
        pool = pool[offset:] + pool[:offset]
    return pool[:limit]


# ---------------------------------------------------------------- 대본
#: 4단(훅·리뷰강점·솔직+타깃·CTA) 프롬프트와 기본 초는 `studio.script_engine` 한 곳에 있다.
DEFAULT_SECONDS = dict(SE.DEFAULT_SECONDS)
NEUTRAL_HOOK = "이 제품, 왜 요즘 보이는지 한 번 따져봤습니다"


def repair_beats(beats: list[dict], product: dict, intel: dict | None = None) -> list[dict]:
    """룰 위반만 기계적으로 고친다 — 본문은 `studio.script_engine.repair`(단일 출처)."""
    return SE.repair(beats, product, intel or {})


def engine_beats(product: dict, intel: dict | None = None) -> tuple[list[dict], str]:
    """3층 엔진(Claude → 제미나이 → 플래시)으로 4단 대본. 실패는 이유까지 남긴다.

    반환하는 source 는 실제로 답한 층과 교정 결과(`:repaired`, `:rejected:<사유>`)다.
    템플릿으로 내려가면 `template` 이라고 정직하게 적는다.
    """
    intel = intel or {}
    try:
        from studio import pool as P
        from studio import tiers

        prompt = SE.prompt_for(product, intel)
        res = tiers.generate(prompt, max_tokens=6000, json_mode=True)
        if not res.get("ok"):
            return [], f"engine_failed:{res.get('tier')}:{res.get('code')}"
        source = f"{res.get('tier')}:{res.get('engine')}"
        raw = SE.parse(res.get("text", ""))
        if len(raw) < 4:
            return [], f"{source}:unparsed"
        for candidate in (raw, SE.repair(raw, product, intel)):
            checked = R.validate_script(candidate, product_name=product.get("name", ""), intel=intel)
            if checked.get("ok"):
                tag = "" if candidate is raw else ":repaired"
                return candidate, source + tag
        bad = R.validate_script(SE.repair(raw, product, intel),
                                product_name=product.get("name", ""), intel=intel)
        return [], f"{source}:rejected:{(bad.get('violations') or ['?'])[0][:40]}"
    except Exception as exc:  # noqa: BLE001
        return [], f"engine_error:{type(exc).__name__}"


def build_item(product: dict, index: int, run: str, intel: dict | None = None) -> dict:
    """대본(3층 엔진 우선, 템플릿 폴백) + 링크 + 블로그 제목을 가진 원고."""
    item = A.build_item(product, index, run)
    if product.get("affiliate_url"):     # 제휴 단축 링크가 있으면 검색 URL 대신 그것을 쓴다
        item["link"].update(target_url=product["affiliate_url"], target_type="affiliate",
                            note="쿠팡 파트너스 단축 링크(수동 발급, 최종 승인 전)")
    beats, source = engine_beats(product, intel)
    if not beats:                       # 엔진이 없거나 룰을 못 넘으면 결정적 4단 뼈대
        beats = SE.repair(SE.template(product, intel), product, intel)
        source = f"{source}:template"
    # LLM 대본이 동종 비교를 빼먹었을 때 — 계산된 비교 한 문장만 2단계에 덧붙인다.
    beats = SE.add_peer_comparison(beats, intel)
    timeline = SE.timeline(beats, product, intel or {})
    total = round(sum(float(b["seconds"]) for b in beats), 1)
    item["script"] = dict(beats=beats, seconds=total, timeline=timeline,
                          beat_sheet=item["script"].get("beat_sheet", {}))
    item["generated_by"] = "review-4stage"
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
class _Budget(Exception):
    """이번 호출의 시간 예산을 넘었다 — 단계 사이에서 멈추고 다음 호출이 이어받는다."""


def _synth_chunks(engine, prof, line: str, tone: str, out_dir: Path, beat_i: int,
                  deadline: float | None) -> list[Path]:
    """한 줄을 12자 이하 조각으로 나눠 합성한다(조각별 캐시 = 이어서 합성).

    메모리 이유: 22자런은 hift 복호화에서 `bad_alloc`(187MB 부족)으로 죽었다(2026-12-02 실측).
    시간 이유: 조각 하나가 30~50초라, 셸 한도에 잘려도 다음 실행이 남은 조각부터 시작한다.
    """
    from studio.voice import engines as v_engines

    max_chars = int(os.environ.get("SHORTS_TTS_MAX_CHARS") or 12)
    chunks = v_engines.split_text(line, max_chars) or [line]
    pieces: list[Path] = []
    for j, text in enumerate(chunks):
        # 파일 이름은 **글자 내용**으로 짓는다 — 대본이 실행마다 조금 흔들려도(엔진 LLM),
        # 이미 합성한 조각은 그대로 재사용된다. (2026-12-02: 대본 지문으로 캐시를 지우던
        # 방식은 엔진이 문장을 바꿀 때마다 전부 날려서 진도가 안 나갔다.)
        import hashlib

        part = out_dir / f"chunk_{hashlib.sha1(text.encode()).hexdigest()[:12]}.wav"
        if not (part.exists() and part.stat().st_size > 1000):
            if deadline and time.time() > deadline:
                raise _Budget(f"line {beat_i} chunk {j}/{len(chunks)}")
            _synth_one_with_backoff(engine, prof, text, tone, part, deadline)
        pieces.append(part)
    return pieces


def _synth_one_with_backoff(engine, prof, text: str, tone: str, out: Path,
                            deadline: float | None, depth: int = 0) -> None:
    """한 조각 합성. 메모리 부족(hift_decode alloc_graph)이면 **반으로 쪼개** 다시 시도한다.

    실측(2026-12-02): 이 박스(2.5GB/2코어)에서 22자런은 hift 복호화에 187MB 를 더 요구해
    `bad_alloc` 으로 죽고, 10자런도 다른 프로세스가 메모리를 쓰는 순간에는 실패한다.
    조각을 반으로 나누면 복호화 그래프가 작아져 통계적으로 살아남는다.
    """
    try:
        engine.synthesize(prof, text, tone=tone, out_path=str(out))
        if not out.exists() or out.stat().st_size < 1000:
            raise RuntimeError("empty_audio")
        return
    except Exception as exc:  # noqa: BLE001
        low = str(exc).lower()
        memory = any(k in low for k in ("bad_alloc", "alloc_graph", "insufficient memory", "failed to allocate"))
        if memory and depth < 3 and len(text) >= 6:
            import math

            mid = max(3, math.ceil(len(text) / 2))
            left, right = text[:mid], text[mid:]
            for k, piece in enumerate((left, right)):
                if deadline and time.time() > deadline:
                    raise _Budget(f"backoff {out.name}")
                _synth_one_with_backoff(engine, prof, piece, tone, out.with_name(f"{out.stem}_b{k}.wav"),
                                        deadline, depth + 1)
            _concat_wavs([out.with_name(f"{out.stem}_b0.wav"), out.with_name(f"{out.stem}_b1.wav")], out)
            return
        raise


def _concat_wavs(pieces: list[Path], out: Path, gap_ms: int = 120) -> None:
    """조각 WAV 를 120ms 쉼으로 이어 붙인다(재인코딩 없이 PCM 합치기)."""
    from studio.voice import preprocess

    if len(pieces) == 1:
        out.write_bytes(pieces[0].read_bytes())
        return
    import numpy as np

    gap = np.zeros(int(24000 * gap_ms / 1000), dtype=np.float32)
    chunks = []
    for k, p in enumerate(pieces):
        x, _sr = preprocess.read_wav(str(p))
        chunks.append(x.astype(np.float32))
        if k != len(pieces) - 1:
            chunks.append(gap)
    preprocess.write_wav(str(out), np.concatenate(chunks), 24000)


def voice_scenes(beats: list[dict], out_dir: Path, preset: dict | None = None,
                 deadline: float | None = None) -> tuple[list[dict], str]:
    """비트별 내레이션 WAV. 복제 엔진이 없으면 edge-tts 로 폴백한다(그 사실을 반환)."""
    from studio.voice import engines, profile as vprofile

    if not (VOICE_PROFILE / "profile.json").exists():
        return [], "no_profile"
    prof = vprofile.VoiceProfile.load(str(VOICE_PROFILE))
    require_clone = os.environ.get("SHORTS_VOICE_REQUIRED", "") in ("1", "true", "True", "yes")
    try:
        engine = engines.pick_engine(prof)
    except Exception as exc:  # noqa: BLE001 — 복제 엔진이 없으면 AI 음성으로 덮지 않고 멈춘다
        return [], f"no_voice_clone:{type(exc).__name__}"
    name = type(engine).__name__
    if require_clone and name == "EdgeEngine":
        return [], "no_voice_clone:edge_blocked"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    recovered = 0
    cached = 0
    for i, beat in enumerate(beats):
        wav = out_dir / f"line_{i:02d}.wav"
        tone = "hook" if beat.get("id") == "hook" else "cta" if beat.get("id") == "cta" else "explain"
        # 호흡: 프리셋의 쉼 설정대로 절 경계에 쉼표를 넣는다(뜻은 그대로)
        # 2026-12-03: CTA 대가성 고지는 footer·설명란의 몫이다. 낭독까지 하면 같은 문장이
        # 자막에 없는데 6~10초를 먹어 영상이 32초를 넘겼다(실측 39.5초). 읽지 않는다.
        line = voice_presets.with_breath(_without_disclosure(beat.get("text", ""), R.DISCLOSURE), preset)
        # 2026-12-02: 복제 합성은 이 박스(2코어/2.5GB)에서 **짧은 조각**으로 나눠야 메모리에 들어간다.
        #   22자런이 hift 복호화에서 187MB 를 더 요구하다 `bad_alloc` 으로 죽었다(실측).
        #   12자 이하로 나누면 같은 대본이 정상 합성된다. 조각별로 파일을 남겨서 셸 한도에
        #   잘려도 다음 실행이 **이미 만든 조각**부터 이어간다.
        if wav.exists() and wav.stat().st_size > 1000 and not os.environ.get("FACTORY_FORCE_VOICE"):
            import hashlib

            stamp = out_dir / f"line_{i:02d}.src"
            want = hashlib.sha1(line.encode()).hexdigest()
            if stamp.exists() and stamp.read_text(encoding="utf-8").strip() == want:
                rows.append(dict(index=i, audio=str(wav), engine=f"{name}:cached"))
                cached += 1
                continue
        try:
            pieces = _synth_chunks(engine, prof, line, tone, out_dir, i, deadline)
            _concat_wavs(pieces, wav)
            import hashlib

            (out_dir / f"line_{i:02d}.src").write_text(hashlib.sha1(line.encode()).hexdigest(),
                                                        encoding="utf-8")
            if not wav.exists() or wav.stat().st_size < 1000:
                raise RuntimeError("empty_audio")
        except _Budget:
            raise
        except Exception as exc:  # noqa: BLE001 — 한 줄 실패로 편 전체를 버리지 않는다
            if require_clone:
                # 복제 엔진이 실패했다 — AI 음성으로 덮으면 "존 님 목소리"라고 잘못 보고하게 된다.
                return rows, f"{name}:clone_failed:{type(exc).__name__}:{str(exc)[-160:]}"
            from studio.voice.engines import EdgeEngine

            try:                      # 같은 문장을 기본 속도·음높이 AI 음성으로 한 번 더
                EdgeEngine(rate="+6%", pitch="+0Hz").synthesize(prof, line,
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
    if cached:
        name = f"{name}:cached{cached}"
    return rows, name


# ---------------------------------------------------------------- 에피소드
#: 비트별 룩 — 훅은 펀치(스냅 줌 + 플래시 컷), 나머지는 제품 스튜디오 카드.
LOOK_BY_BEAT = {"hook": "product_studio", "pros": "product_studio", "pick": "product_studio",
                "cta": "product_studio"}
#: 카메라 무빙도 비트마다 — 같은 카드가 5번 반복되지 않게.
#: 2026-12-01: 2D 프리셋 대신 **3D 카메라 무진**(cam3d.MOVES3D)을 쓴다 — 카드에는
#: 진짜 원근이 생기고 배경은 1/3 속도로 패럴랙스한다.
MOTION_BY_BEAT = {"hook": "orbit_card", "pros": "float_push", "pick": "tilt_reveal",
                  "cta": "crane_up"}
#: 2D 폴백(planes 없이 옛 경로로 렌더될 때만 쓰인다)
MOTION2D_BY_BEAT = {"hook": "snap_push", "pros": "dolly_zoom", "pick": "pull_out",
                    "cta": "push_in"}
#: 헤드라인은 대본이 아니라 '라벨'이다 — 자막(대본 전문)과 겹쳐 두 번 읽히지 않게.
#: 훅은 라벨을 비우고 자막을 크게 쓴다. 다만 2026-12-01 황금비 재조정 뒤로는
#: '크게'가 48 px 이다(자막 상한 44~50 px, 제품 카드가 화면의 주인공).
HEADLINE = {"hook": "", "pros": "리뷰가 말한 강점", "pick": "이런 사람은 무조건",
            "cta": "프로필 링크 1번"}
#: 광고식 전환 — 단계가 바뀔 때 화면이 '툭' 끊겨 리듬을 만든다.
TRANSITION_BY_BEAT = {"hook": "", "pros": "flash_punch", "pick": "whip_left", "cta": "zoom_punch"}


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


SE_STAGE_NO = {"hook": 1, "pros": 2, "pick": 3, "cta": 4}


def _highlight_for(beat: dict) -> str:
    """헤드라인 안에서 강조 박스를 그릴 낱말 — 리뷰 키워드 → 숫자 낱말(없으면 박스 없음)."""
    if beat.get("id") == "cta":
        return ""
    head = str(beat.get("headline") or "")
    for w in (beat.get("emphasis") or []):
        if w and w in head:
            return w
    for w in [x for x in head.split() if x]:
        if any(ch.isdigit() for ch in w):
            return w.strip("·,")
    return ""


def _without_disclosure(text: str, disclosure: str) -> str:
    """자막 줄에서 대가성 고지 문장을 뺀다 — CTA 프레임에 같은 문장이 두 번 찍히지 않게.

    2026-12-01 검수: CTA 장면은 `footer` 로 고지 문구를 크게 싣는데, 대본 CTA 비트에도
    같은 문장이 들어 있어 한 화면에 두 번(큰 박스 + 작은 줄) 나왔다. 고지는 footer 가
    책임지고, 자막은 상품 안내만 말한다.
    """
    line = str(text or "")
    if disclosure:
        line = line.replace(disclosure, " ")
    line = re.sub(r"쿠팡\s*파트너스[^.!?]*[.!?]?", " ", line)
    return re.sub(r"\s{2,}", " ", line).strip(" ,·-")


def episode_for(item: dict, photo: Path | None, audios: list[dict], out_root: Path,
                product: dict | None = None, intel: dict | None = None) -> dict:
    beats = item["script"]["beats"]
    product = product or {}
    intel = intel or {}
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
                           transition=TRANSITION_BY_BEAT.get(beat_id, ""),
                           line=_without_disclosure(beat.get("text", ""), disclosure)
                           or beat.get("text", ""),
                           onscreen=beat.get("headline") or HEADLINE.get(beat_id, ""),
                           highlight=_highlight_for(beat),
                           emphasis=beat.get("emphasis") or [],
                           popup=SE.popup_for(beat_id, product, intel),
                           kicker=f"{item.get('category', '')} · {SE_STAGE_NO[beat_id]}/4".strip(" ·"),
                           badge=f"{item['price_krw']:,}원" if beat_id == "pros" and item.get("price_krw") else "",
                           footer=disclosure if beat_id == "cta" else "",
                           caption_size=0,
                           sfx=RI.SFX[i % len(RI.SFX)], audio=audio_by_index.get(i, "")))
    return dict(id=item["link"]["slug"], title=item.get("blog", {}).get("title") or item.get("name", ""),
                angle="factory-v4", hook=beats[0].get("text", "") if beats else "",
                narration=" ".join(b.get("text", "") for b in beats),
                cta=beats[-1].get("text", "") if beats else "", bpm=96, captions=True,
                scenes=scenes,
                duration_s=sum(float(b.get("seconds") or 0) for b in beats) or 20.0,
                fp=f"factory:{item.get('item_id', '')}")


#: 하위 소비자(`studio.jobs`)와의 계약 — `--json` 출력 `items[]` 한 건의 모양.
#: 2026-12-01 고장: items[] 에 product_id 가 없어서 소비자가 편을 못 찾고 '결과에 없다'로
#: 전부 실패 처리했다(렌더는 성공했는데도). 이제 소비자는 이 계약을 테스트로 강제한다.
ITEMS_SCHEMA = "factory_result@2"
ITEM_REQUIRED = ("product_id", "slug", "short_id", "qa", "video", "error")


def _say(msg: str) -> None:
    """진행 상황을 stderr 로 즉시 흘린다 — CI 로그에서 27분 침묵이 생기지 않게."""
    print(f"[factory {time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _stage_dir(product: dict) -> Path:
    return STAGING / str(product.get("id") or "unknown")


def _save_stage(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def fit_audio_to_beats(audios: list[dict], beats: list[dict], *, max_ratio: float = 1.9) -> list[dict]:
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


def _seg_estimate() -> float:
    """구간 한 묶음의 **마지막 실측** × 1.15 (90~220초로 가둔다). 측정이 없으면 160초."""
    try:
        data = json.loads((STATE / "seg_estimate.json").read_text(encoding="utf-8"))
        last = float(data.get("last_s") or 0)
    except (OSError, ValueError, TypeError):
        last = 0.0
    if last <= 0:
        return 160.0
    return max(90.0, min(220.0, round(last * 1.15, 1)))


def _remember_seg_time(seconds: float) -> None:
    """구간 한 묶음 실측을 남긴다 — 다음 실행의 시간 판단에 쓴다."""
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / "seg_estimate.json").write_text(json.dumps(
            dict(last_s=round(seconds, 1), at=now_iso()), ensure_ascii=False),
            encoding="utf-8")
    except OSError:
        pass


def _seg_ok(path: Path) -> bool:
    """구간 mp4 가 **끝까지** 쓰였는지 — 잘린 mp4 는 moov atom 이 없어 ffmpeg 이 못 읽는다.

    크기만 보면 안 된다(2026-12-03 실측: 중단된 구간이 1.3MB 로 남아 '있는 것'처럼 보였지만
    이어붙이기에서 깨진다). 여기서는 ffmpeg 이 오류 없이 열 수 있는지로 판정한다.
    """
    if not path.exists() or path.stat().st_size < 50_000:
        return False
    try:
        from studio.voice import preprocess

        p = subprocess.run([preprocess.ffmpeg_bin(), "-v", "error", "-i", str(path),
                            "-f", "null", "-"], capture_output=True, text=True, timeout=90)
        return p.returncode == 0 and "moov atom not found" not in (p.stderr or "")
    except Exception:  # noqa: BLE001 — 검증 실패면 다시 그린다
        return False


def _episode_fingerprint(episode: dict) -> str:
    """구간 mp4 가 **어느 대본·연출의 영상인지** 지문.

    구간을 재사용할 때 대본이 바뀌었는데 옛 구간을 이어붙이면 자막(화면에 구운 글자)이
    새 음성과 어긋난다. 대사·초·자산 이름만으로 지문을 만들고, 지문이 같은 폴더의 구간만 쓴다.
    (run 폴더 절대경로는 실행마다 달라서 지문에 넣지 않는다.)
    """
    import hashlib

    parts = [str(episode.get("id") or "")]
    for s in episode.get("scenes") or []:
        parts.append("|".join(str(x) for x in (
            s.get("kind"), s.get("line"), s.get("seconds"),
            os.path.basename(str(s.get("asset") or "")), s.get("motion3d") or s.get("motion"),
            s.get("onscreen"), s.get("highlight"))))
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def _resume_segments(slug: str, out_dir: Path, fingerprint: str = "") -> int:
    """이전 실행(runs/*)이 남긴 **완성 구간**을 이번 run 폴더로 가져온다(이어서 렌더).

    한 호출(≈300초)에 한 편을 다 못 그리는 박스라, 실행이 끝나면 `state/runs/<run>/renders/<slug>/`
    에 seg_*.mp4 가 남는다. 다음 실행은 run 폴더가 달라도 그 구간을 재사용해야 1편을 끝낼 수 있다.
    단, **대본 지문(episode.sha1)이 같은 폴더의 구간만** 쓴다(다른 대본의 화면을 섞지 않는다).
    """
    import shutil as _sh

    out_dir.mkdir(parents=True, exist_ok=True)
    runs = STATE / "runs"
    if not runs.is_dir() or not fingerprint:
        return 0
    for d in sorted(runs.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        src = d / "renders" / slug
        if not src.is_dir() or src.resolve() == out_dir.resolve():
            continue
        stamp = src / "episode.sha1"
        try:
            if stamp.read_text(encoding="utf-8").strip() != fingerprint:
                continue          # 다른 대본의 구간 — 섞으면 자막과 음성이 어긋난다
        except OSError:
            continue              # 지문 없는 옛 폴더는 믿지 않는다
        got = 0
        for f in sorted(src.glob("seg_*.mp4")):
            dst = out_dir / f.name
            if dst.exists() and _seg_ok(dst):
                continue
            if _seg_ok(f):
                _sh.copy2(f, dst)
                got += 1
        if got:
            _say(f"이어서 렌더 {slug} — 이전 실행 구간 {got}개 재사용({d.name}, 대본 지문 일치)")
        return got
    return 0


def render_fast(episode: dict, out_dir: Path, *, seg: int | None = None,
                workers: int | None = None, deadline: float | None = None) -> dict | None:
    """구간 병렬 렌더 → 합치기 → QA. 실패하면 None(호출자가 순차 렌더로 되돌린다).

    `render_parallel.py` 를 그대로 쓴다(같은 프레임 함수·같은 QA). 300초 타임아웃 안에
    30초 편을 끝내려면 구간을 나눠 두 프로세스로 그리는 것이 기본이다.

    2026-12-03 이어서 렌더: 이 박스에서 28초 편 한 편은 구간 2묶음 × 약 192초 = 약 384초라
    한 호출에 끝나지 않는다. 그래서 ①이미 끝난 구간은 건너뛰고 ②남은 시간이 다음 묶음에
    모자라면 `pending` 을 돌려 다음 실행이 이어받는다(빈 완료를 만들지 않는다).
    """
    if not RENDER_PARALLEL:
        return None
    seg = max(1, int(seg or RENDER_SEG))
    workers = max(1, int(workers or RENDER_WORKERS))
    if seg <= 1:
        return None
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ep_path = out / "episode.json"
    ep_path.write_text(json.dumps(episode, ensure_ascii=False), encoding="utf-8")
    (out / "episode.sha1").write_text(_episode_fingerprint(episode), encoding="utf-8")
    tool = str(REPO / "tools" / "render_parallel.py")
    #: 구간 한 묶음(2개)의 실측 소요와 합치기+QA 의 소요 — 남은 시간 판단에 쓴다.
    #  실측이 크게 흔들린다(2026-12-03: 한 묶음 90~199초). 그래서 마지막 실측을 파일에 남기고
    #  다음 실행은 `마지막×1.15` 로 잡는다(처음에는 보수적 160초).
    seg_est = float(os.environ.get("FACTORY_SEG_ESTIMATE") or 0) or _seg_estimate()
    concat_est = float(os.environ.get("FACTORY_CONCAT_ESTIMATE") or 35.0)
    try:
        groups = [[str(k) for k in range(i, min(i + workers, seg))]
                  for i in range(0, seg, workers)]
        for n, group in enumerate(groups, 1):
            paths = [out / f"seg_{int(k):02d}.mp4" for k in group]
            if all(_seg_ok(p) for p in paths):
                _say(f"구간 캐시 재사용 {n}/{len(groups)} ({','.join(group)})")
                continue
            if deadline and deadline - time.time() < seg_est:
                _say(f"구간 렌더 보류 {n}/{len(groups)} — 남은 {int(deadline - time.time())}s "
                     f"< 한 묶음 {int(seg_est)}s (다음 실행이 이어받는다)")
                return dict(pending=True, stage="render", group=n, groups=len(groups))
            t0 = time.time()
            _say(f"구간 렌더 {n}/{len(groups)} ({','.join(group)}) …")
            proc = subprocess.run([sys.executable, tool, "--episode", str(ep_path),
                                   "--out", str(out), "--seg", str(seg),
                                   "--run", ",".join(group)],
                                  capture_output=True, text=True, timeout=1500)
            if proc.returncode != 0:
                raise RuntimeError(f"segment {group}: rc={proc.returncode} {(proc.stderr or '')[-200:]}")
            took = time.time() - t0
            _say(f"구간 렌더 {n}/{len(groups)} 완료 {int(took)}s")
            _remember_seg_time(took)
        if deadline and deadline - time.time() < concat_est:
            _say(f"합치기 보류 — 남은 {int(deadline - time.time())}s < {int(concat_est)}s "
                 f"(구간은 다 그렸고 다음 실행이 합치기만 한다)")
            return dict(pending=True, stage="concat", groups=len(groups))
        _say("구간 합치기 + QA …")
        done = subprocess.run([sys.executable, tool, "--episode", str(ep_path),
                               "--out", str(out), "--seg", str(seg), "--concat"],
                              capture_output=True, text=True, timeout=900)
        tail = (done.stdout or "").strip().splitlines()
        payload = json.loads(tail[-1]) if tail else {}
        if not payload.get("out"):
            raise RuntimeError(f"concat 실패: rc={done.returncode} {(done.stderr or '')[-200:]}")
        return dict(out=payload["out"], passed=bool(payload.get("passed")),
                    checks=payload.get("checks"), srt=payload.get("srt") or "",
                    srt_cues=payload.get("srt_cues"), srt_sync_delta_s=payload.get("srt_sync_delta_s"),
                    parallel=f"seg{seg}x{workers}")
    except Exception as exc:  # noqa: BLE001 — 병렬 렌더 불가 환경이면 순차로 간다
        # 왜 순차로 내려갔는지 로그에 남긴다 — 조용한 폴백은 27분 지연의 원인을 숨긴다.
        _say(f"구간 병렬 실패 → 순차 렌더: {type(exc).__name__}: {str(exc)[:200]}")
        return None


def _synth_narration(beats: list[dict], out_dir: Path) -> tuple[list[dict], str]:
    """프로필 없는 환경의 내레이션 — 비트별 edge-tts WAV 를 렌더 전에 만든다.

    `voice_scenes()`(복제 목소리)가 빈 목록을 돌려줄 때만 쓰인다. 반환하는 engine
    문자열은 ‘복제가 아니라 edge’ 라는 사실을 그대로 적는다.
    """
    from studio import pipeline as SP

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return [], f"edge:error:{type(exc).__name__}"
    rows, failed = [], 0
    for i, beat in enumerate(beats):
        # 고지문은 footer·설명란 몫 — 낭독하면 길이만 늘리고 자막과 어긋난다(2026-12-03).
        text = _without_disclosure(str(beat.get("text") or ""), R.DISCLOSURE).strip()
        if not text:
            continue
        wav = out_dir / f"v{i:02d}.wav"
        # 2026-12-03 수리: 예전에는 한 줄 실패를 그냥 넘겨 4줄 중 1줄만 있는 15.6초 영상이
        # '완료'로 나갔다(실측: edge(prep):failed3). 이제 줄마다 최대 3번 재시도하고, 마지막에는
        # 캐시 파일(wav/json/mp3)을 지우고 새로 만든다(반쯤 쓴 wav 를 캐시로 재사용하는 경우 포함).
        last = ""
        for attempt in range(3):
            try:
                if attempt == 2:
                    for p in (wav, out_dir / f"v{i:02d}.json", out_dir / f"v{i:02d}.mp3"):
                        try:
                            p.unlink()
                        except OSError:
                            pass
                SP.synth(text, str(out_dir), i)
                if wav.exists() and wav.stat().st_size > 1000:
                    break
                last = "empty_wav"
            except Exception as exc:  # noqa: BLE001 — 다음 시도로
                last = f"{type(exc).__name__}: {str(exc)[:120]}"
                time.sleep(1.0 + attempt)
        if wav.exists() and wav.stat().st_size > 1000:
            rows.append(dict(index=i, audio=str(wav), engine="edge"))
        else:
            failed += 1
            _say(f"내레이션 합성 실패 비트 {i} (3회): {last}")
    if not rows:
        return [], "edge:error:empty"
    if failed:
        # 일부 줄이 빠진 채로 렌더하면 길이·자막이 어긋난다 — 렌더러가 한 번 더 합성하게 비운다.
        _say(f"내레이션 {failed}/{len(beats)}줄 누락 — 렌더러 합성으로 넘긴다")
        return [], f"edge:error:partial({len(rows)}/{len(beats)})"
    return rows, "edge(prep)"


def _render_meta(video: str, result: dict | None = None) -> dict:
    """렌더 산출물의 사실값 — 자막 경로·크기·길이·QA 항목(없으면 잰다).

    소비자(studio.jobs)와 검수자가 영상 품질을 '주장'이 아니라 수치로 보게 하려고
    결과에 같이 실어 보낸다.
    """
    if not video or not os.path.exists(video):
        return dict(srt="", size_bytes=0, duration_s=None, checks=[])
    meta = dict(srt=os.path.splitext(video)[0] + ".srt",
                size_bytes=os.path.getsize(video), duration_s=None, checks=[])
    checks = (result or {}).get("checks")
    if checks:
        meta["checks"] = checks
    if not checks or (result or {}).get("duration_s") is None:
        try:
            probed = QA.check(video)
            meta["checks"] = probed.get("checks") or meta["checks"]
            meta["duration_s"] = probed.get("duration_s")
        except Exception as exc:  # noqa: BLE001 — 계측 실패가 렌더를 죽이지 않는다
            _say(f"qa 계측 실패 {os.path.basename(video)}: {type(exc).__name__}")
    if meta["duration_s"] is None:
        meta["duration_s"] = (result or {}).get("duration_s")
    if not os.path.exists(meta["srt"]):
        meta["srt"] = ""
    return meta


def result_item(row: dict) -> dict:
    """`run()` 의 items[] 한 건 — 신원(product_id/slug/short_id) + 품질 사실값.

    신원을 세 가지로 모두 싣는다: 소비자가 어느 키로 찾아도 같은 편을 찾게.
    """
    pid = str(row.get("product_id") or "")
    return dict(product_id=pid, slug=row.get("id") or "", id=row.get("id") or "",
                short_id=f"factory-{pid}" if pid else row.get("id") or "",
                title=row.get("title") or row.get("name") or "",
                qa=bool(row.get("qa_passed")), video=row.get("video") or "",
                srt=row.get("srt") or "", error=row.get("error") or "",
                size_bytes=row.get("size_bytes") or 0, duration_s=row.get("duration_s"),
                checks=row.get("checks") or [], script=row.get("script_source"),
                voice=row.get("voice_engine"), voice_preset=(row.get("voice_preset") or {}).get("id", ""),
                photo=row.get("photo_source"), bgm=row.get("bgm"),
                channel=(row.get("channel") or {}).get("id"),
                keywords=(row.get("keywords") or [])[:8], storage=row.get("storage", {}),
                publish=row.get("publish", {}), prep_s=row.get("prep_s"),
                render_s=row.get("render_s"), seconds=row.get("elapsed_s"))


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
    partial = A._read_json(stage / "prep_partial.json", {}) or {}
    resumed_prep = bool(prep.get("item") and prep.get("episode"))
    if not resumed_prep and deadline and deadline - time.time() < PREP_ESTIMATE \
            and not (partial.get("item") and partial.get("photo")):
        _say(f"보류 {product.get('id')} — 대본 준비할 시간이 없다(남은 {int(deadline - time.time())}s)")
        return dict(pending=True, product_id=product.get("id"), stage="prep")
    if resumed_prep:
        if REQUIRE_PHOTO and not prep.get("photo"):
            return dict(skipped="no_photo", product_id=product.get("id"),
                        photo_source=prep.get("photo_source") or "none",
                        name=product.get("name"), reason="사진 없는 상품 — 렌더 보류")
        item, episode = prep["item"], prep["episode"]
        photo = Path(prep["photo"]) if prep.get("photo") else None
        photo_source = prep.get("photo_source", "")
        voice_engine = prep.get("voice_engine", "")
        voice_preset = prep.get("voice_preset") or {}
        intel = prep.get("intel") or {}
        prep_s = float(prep.get("prep_s") or 0.0)
    else:
        t0 = time.time()
        if partial.get("item") and partial.get("photo"):
            # 2026-12-02 수리: 체크포인트가 없던 시절에는 240초 예산이 끝나면 다음 실행이
            # 대본부터 다시 생성해 문장이 달라지고, TTS 조각 캐시가 전부 빗나가 진도가 안 났다
            # (12-02 하루 렌더 0편, 18편 정체). 이제 대본·사진이 나오는 즉시 prep_partial.json
            # 에 남겨 다음 실행이 같은 대본으로 TTS 를 이어서 한다.
            item = partial["item"]
            photo = Path(partial["photo"]) if partial.get("photo") else None
            photo_source = partial.get("photo_source", "")
            voice_preset = partial.get("voice_preset") or {}
            intel = partial.get("intel") or {}
            _say(f"이어서 준비 {product.get('id')} · {str(product.get('name'))[:40]} — 대본 재사용(LLM 재생성 생략)")
        else:
            _say(f"준비 시작 {product.get('id')} · {str(product.get('name'))[:40]}")
            intel = product_intel.plan(product)
            item = build_item(product, index, run, intel)
            photo, photo_source = photo_for(product, root / "photos")
            if REQUIRE_PHOTO and not photo:
                _say(f"건너뜀 {product.get('id')} — 사진 없음({photo_source or 'none'})")
                return dict(skipped="no_photo", product_id=product.get("id"),
                            photo_source=photo_source or "none", name=product.get("name"),
                            reason="실사진 없음(수집 실패·URL 없음) — 검은 화면 방지 게이트가 보류")
            # 리뷰 유형·상품 성격에 맞는 6프리셋 중 하나(같은 상품은 항상 같은 목소리)
            voice_preset = voice_presets.apply_env(
                voice_presets.get(os.environ["FACTORY_VOICE_PRESET"]) if os.environ.get("FACTORY_VOICE_PRESET")
                else voice_presets.for_review_types(intel, product))
            _save_stage(stage / "prep_partial.json", dict(
                item=item, photo=str(photo or ""), photo_source=photo_source,
                voice_preset=voice_preset, intel=intel,
                saved_at=time.strftime("%Y-%m-%dT%H:%M:%S+09:00"),
                note="TTS 진도 보존용 체크포인트 — 대본 재생성 방지"))
        try:
            audios, voice_engine = voice_scenes(item["script"]["beats"],
                                                STATE / "voice_cache" / item["link"]["slug"],
                                                voice_preset, deadline=deadline)
        except _Budget as stop:
            _say(f"보류 {product.get('id')} — 더빙 중 시간 예산 초과({stop}) — 다음 호출이 이어서")
            return dict(pending=True, product_id=product.get("id"), stage="prep",
                        id=item["link"]["slug"], note="voice budget")
        # 2026-12-02 수리: 복제 합성이 **중간에 실패**하면 rows 가 일부만 차서
        # `not audios` 가 거짓이 되어, 아래 edge 경로를 건너뛰고 '복제 음성'인 척 렌더됐다.
        # 이제 복제 필수 모드에서는 no_profile/clone_failed/error 를 모두 건너뜀으로 처리한다.
        clone_broken = any(k in str(voice_engine) for k in ("clone_failed", "no_profile", ":error"))
        if os.environ.get("SHORTS_VOICE_REQUIRED", "") in ("1", "true", "True", "yes") \
                and (clone_broken or (not audios and str(voice_engine).startswith("no_voice_clone"))):
            _say(f"건너뜀 {product.get('id')} — 목소리 복제 실패({voice_engine})")
            return dict(skipped="no_voice_clone", product_id=product.get("id"), voice_engine=voice_engine,
                        name=product.get("name"),
                        reason="복제 엔진 합성 실패 — AI 음성으로 대체하지 않는다")
        if not audios:
            # 목소리 프로필이 없는 환경(CI) — **렌더 전에** edge-tts 로 내레이션을 만들어 둔다.
            # 2026-12-01 실측: 안 만들면 구간 병렬 렌더가 음성 없는 mix 를 만들려다
            # duck() 의 numpy percentile 이 IndexError 로 죽고, 결국 순차 렌더로 되돌아가
            # 편당 10분(실측 594s)을 썼다. 미리 만들면 병렬 경로가 그대로 산다.
            audios, voice_engine = _synth_narration(item["script"]["beats"],
                                                   root / "voice" / item["link"]["slug"])
        if audios:
            audios = fit_audio_to_beats(audios, item["script"]["beats"])
        if not audios:
            # 그래도 없으면 렌더러가 합성한다(구간 병렬 불가). 사실대로 표기.
            voice_engine = "edge(pipeline-fallback)"
        episode = episode_for(item, photo, audios, root, product=product, intel=intel)
        prep_s = round(time.time() - t0, 1)
        _say(f"준비 완료 {product.get('id')} · 사진 {photo_source} · 목소리 {voice_engine} · "
             f"대본 {item.get('script_source', '?')} · 비트 {len(item['script']['beats'])}개 · {prep_s}s")
        _save_stage(stage / "prep.json", dict(item=item, episode=episode, photo=str(photo or ""),
                                              photo_source=photo_source, voice_engine=voice_engine,
                                              voice_preset=voice_preset, intel=intel,
                                              run_dir=str(root), prep_s=prep_s))
        try:
            (stage / "prep_partial.json").unlink()
        except OSError:
            pass
    render = A._read_json(stage / "render.json", {}) or {}
    resumed_render = bool(render.get("done"))
    if not resumed_render:
        # 이전 호출이 렌더 도중에 잘려도 mp4 는 남는다 — 있으면 다시 렌더하지 않고 QA 부터 한다.
        # 2026-12-03 수리: 대본이 바뀌었는데도 **예전 대본의 mp4** 를 '이어서 렌더'로 재사용해
        # 새 대본을 만들고도 옛 영상을 완료로 보낼 수 있었다(실측). `episode.sha1` 이 같은 것만 쓴다.
        want_fp = _episode_fingerprint(episode)
        cands = sorted(glob.glob(str(STATE / "runs" / "*" / "renders" / item["link"]["slug"] /
                                     f"{item['link']['slug']}.mp4")), key=os.path.getmtime, reverse=True)
        same_fp = [c for c in cands
                   if Path(c).with_name("episode.sha1").exists()
                   and Path(c).with_name("episode.sha1").read_text(encoding="utf-8").strip() == want_fp]
        if same_fp and os.path.getsize(same_fp[0]) > 200_000:
            video = same_fp[0]
            passed = bool(QA.check(video).get("passed"))
            if passed:
                _save_stage(stage / "render.json", dict(done=True, video=video, qa_passed=True,
                                                        error="", render_s=0.0, recovered=True))
                render = A._read_json(stage / "render.json", {}) or {}
                resumed_render = True
            else:                      # 잘린 mp4 — 버리고 다시 렌더한다
                try:
                    os.remove(video)
                except OSError:
                    pass
    if not resumed_render and deadline and deadline - time.time() < RENDER_ESTIMATE:
        return dict(pending=True, product_id=product.get("id"), stage="render",
                    id=item["link"]["slug"], prep_s=prep_s)
    if resumed_render:
        video, qa_passed, error = render.get("video", ""), bool(render.get("qa_passed")), render.get("error", "")
        render_s = float(render.get("render_s") or 0.0)
        meta = dict(srt=render.get("srt") or "", size_bytes=render.get("size_bytes") or 0,
                    duration_s=render.get("duration_s"), checks=render.get("checks") or [])
        _say(f"렌더 재사용 {item['link']['slug']} — 체크포인트에서 이어감")
    else:
        t0 = time.time()
        video, qa_passed, error = "", False, ""
        _say(f"렌더 시작 {item['link']['slug']} · {item['script']['seconds']}s · 병렬={RENDER_PARALLEL}")
        try:
            out_path = root / "renders" / item["link"]["slug"]
            # 이어서 렌더: 이전 실행이 끝까지 그린 구간을 이번 run 폴더로 가져온다.
            _resume_segments(item["link"]["slug"], out_path, _episode_fingerprint(episode))
            result = render_fast(episode, out_path, deadline=deadline) or {}
            if result.get("pending"):
                _say(f"보류 {item['link']['slug']} — 구간 렌더 중 시간 예산 초과({result.get('stage')})"
                     f" — 다음 호출이 이어서 그린다")
                return dict(pending=True, product_id=product.get("id"), stage="render",
                            id=item["link"]["slug"], note=f"render:{result.get('stage')}")
            if not result.get("out"):
                # 병렬 경로를 못 쓴 환경(구간 도구 부재·실패)은 순차로 그린다 — 결과는 같다.
                from studio import pipeline as SP

                _say(f"순차 렌더로 전환 {item['link']['slug']} — 구간 병렬을 못 씀")
                result = SP.render_episode(episode, out_dir=str(out_path),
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
        meta = _render_meta(video, result if video else None)
        _save_stage(stage / "render.json", dict(done=True, video=video, qa_passed=qa_passed,
                                                error=error, render_s=render_s, **meta))
        # 2026-12-03: 렌더 폴더 옆에 prep.json 을 남긴다 — 창고로 mp4 만 옮기면
        # 품질 게이트가 photo_source 를 못 찾아 'fatal(사진 없음)'로 0점 처리된다.
        try:
            out_dir_p = Path(video).parent if video else (root / "renders" / item["link"]["slug"])
            (out_dir_p / "prep.json").write_text(json.dumps(dict(
                product_id=item.get("product_id"), name=item.get("name"),
                photo=str(photo or ""), photo_source=photo_source, voice_engine=voice_engine,
                voice_preset=voice_preset, script_source=item.get("script_source", ""),
                peer_compare=intel.get("peer_compare") or {},
                saved_at=now_iso()), ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass
        bad = ", ".join(f"{c['check']}={c['observed']}" for c in (meta.get("checks") or [])
                        if not c.get("passed"))
        _say(f"렌더 끝 {item['link']['slug']} · QA {'통과' if qa_passed else '실패'}"
             f" · {meta.get('duration_s')}s · {(meta.get('size_bytes') or 0) / 1e6:.1f}MB · {render_s}s"
             + (f" · 미달 {bad}" if bad else "") + (f" · 오류 {error}" if error and not qa_passed else ""))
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
                review_focus=(intel.get("review_focus") or intel.get("reviews_pros") or [])[:4],
                review_types=[dict(id=r.get("id"), label=r.get("label"), axis=r.get("axis"))
                              for r in (intel.get("review_types") or [])[:8]],
                review_basis=intel.get("review_basis", ""), intel_source=intel.get("source", ""),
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
                video=video, qa_passed=qa_passed, error=error,
                # QA 실패해도 mp4 는 남긴다 — 실패한 화면도 봐야 고칠 수 있다.
                srt=meta.get("srt", ""), checks=meta.get("checks") or [],
                size_bytes=meta.get("size_bytes") or 0, duration_s=meta.get("duration_s"),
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
        # 게이트(prep.json 의 photo_source)·자막을 mp4 옆에 함께 넣는다.
        src_prep = Path(row["video"]).parent / "prep.json"
        if src_prep.exists():
            shutil.copy2(src_prep, wh / "prep.json")
        src_srt = Path(str(row["video"])).with_suffix(".srt")
        if src_srt.exists():
            shutil.copy2(src_srt, wh / os.path.basename(str(src_srt)))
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
        extra={"pinned_comment": (f"가격표·품번: {row['short_url']} · {row['disclosure']}"
                                  if row.get("short_url") else row["disclosure"])})
    payload = run_channels(job, channels=channels, mode=mode,
                           headless=not os.environ.get("FACTORY_HEADED"))
    row["publish"] = payload["summary"]
    row["publish_report"] = payload.get("path", "")
    pins = {r["channel"]: (r.get("payload") or {}).get("pin")
            for r in payload["results"]
            if (r.get("payload") or {}).get("pin")}
    if pins:
        row["publish_pin"] = pins
    return dict(ok=payload["summary"]["ok"], summary=payload["summary"],
                path=payload.get("path", ""), pin=pins)


# ---------------------------------------------------------------- 링크 등록
def register_links(rows: list[dict]) -> dict:
    """공장이 만든 단축링크를 go.codeb.app 에 등록한다.

    2026-12-02 수리 — 순서를 바꿨다.
      ① D1 직결(`tools/links_push.py`) — Cloudflare 토큰이 있으면 **즉시** 열린다.
      ② DASH_URL+DASH_PIN API — J-Hub 대시보드 경로.
      ③ 스냅샷 병합 — 키가 없을 때만. 커밋·푸시·배포가 있어야 열리는 마지막 수단.
    예전에는 ③ 뿐이어서 영상 설명의 `go.codeb.app/<slug>` 가 404 였다(실측).
    """
    from publish import links_sync

    link_rows = []
    for row in rows:
        if not row.get("target_url"):
            continue
        link_rows.append(dict(slug=row["id"], label=row["name"][:80],
                              target_url=row["target_url"], category=row["category"],
                              product=row["name"][:60], platform="coupang",
                              note=f"가격 {row['price_krw']:,}원 · 공장 {row.get('run_id', '')}",
                              target_type="affiliate" if "link.coupang.com" in str(row["target_url"])
                              else "search"))
    if not link_rows:
        return dict(method="none", applied=0, note="등록할 링크 없음")
    try:
        from tools import links_push  # type: ignore
    except Exception:  # noqa: BLE001 — 단독 실행 경로
        import importlib.util

        spec = importlib.util.spec_from_file_location("links_push", Path(__file__).with_name("links_push.py"))
        links_push = importlib.util.module_from_spec(spec)  # type: ignore
        spec.loader.exec_module(links_push)  # type: ignore
    direct = links_push.push(link_rows)
    if direct.get("applied"):
        return direct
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
    want = max(1, int(limit))
    # 후보 풀은 넉넉히: 사진 없는 상품이 걸러져도 모자란 편수를 다음 후보로 채운다.
    pool = pick(products, want if ids else max(want * 4, want + 8), ids)
    if ids and not pool:
        return dict(ok=False, error="product_not_in_db", ids=list(ids or []),
                    note="로컬 상품DB(사진·가격 포함)에 없음 — 다른 상품을 대신 렌더하지 않았다",
                    schema=ITEMS_SCHEMA, run_id=run_id, planned=0, rendered=0, items=[])
    picked = pool[:want]
    if dry:
        rows = [dict(id=p.get("id"), product_id=str(p.get("id") or ""),
                     short_id=f"factory-{p.get('id')}",
                     name=p.get("name"), price_krw=p.get("price_krw"),
                     photo_ready=photo_ready(p),
                     category=p.get("category_name") or p.get("category"), planned=True) for p in picked]
        return dict(ok=True, dry=True, run_id=run_id, planned=len(rows), items=rows,
                    schema=ITEMS_SCHEMA, photo_gate=REQUIRE_PHOTO, render_parallel=RENDER_PARALLEL,
                    note="계획만 — 다운로드·합성·렌더 없음")
    root = STATE / "runs" / run_id
    deadline = (time.time() + TIME_BUDGET) if TIME_BUDGET else None
    _say(f"공장 시작 run={run_id} · 목표 {want}편 · 후보 {len(pool)}건 · 상품DB {PRODUCTS.name} · "
         f"사진게이트={REQUIRE_PHOTO} · 시간예산={int(TIME_BUDGET) if TIME_BUDGET else '없음'}")
    rows, pending, skipped = [], [], []
    if force:
        # 일괄 재렌더: 예전 플레이트·episode 체크포인트를 버리고 이번 소스로 다시 만든다.
        import shutil as _sh

        for p in pool:
            _sh.rmtree(_stage_dir(p), ignore_errors=True)
    attempts = 0
    while len(rows) < want and attempts < len(pool):
        p = pool[attempts]
        i = attempts
        attempts += 1
        out = produce(p, i, run_id, root, deadline=deadline, force=force)
        if out.get("skipped"):
            skipped.append(out)      # 실사진 없음/기타 게이트 — 다음 후보로 넘어간다
            continue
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
                schema=ITEMS_SCHEMA,
                skipped_photo=[dict(id=s.get("product_id"), name=s.get("name"),
                                    photo=s.get("photo_source")) for s in skipped],
                photo_gate=REQUIRE_PHOTO, render_parallel=RENDER_PARALLEL,
                run_id=run_id, planned=len(rows), rendered=len(ok_rows),
                links=links, queue=str(queue_path), report=posted, pending=pending,
                channel_plan=channel_plan_result,
                items=[result_item(r) for r in rows])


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
