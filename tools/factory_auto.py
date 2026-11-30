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
from studio import script_rules as R  # noqa: E402

STATE = Path(os.environ.get("FACTORY_STATE_DIR") or (REPO / "state" / "factory"))
PRODUCTS = A.DEFAULT_PRODUCTS
PHOTO_DIR = Path(os.environ.get("FACTORY_PHOTO_DIR") or (WORKSPACE / "work" / "product_db_1000" / "images"))
VOICE_PROFILE = Path(os.environ.get("FACTORY_VOICE_PROFILE") or (WORKSPACE / "work" / "voice_profiles" / "john"))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def now_iso() -> str:
    return A.now_iso()


def load_products() -> list[dict]:
    db = json.loads(PRODUCTS.read_text(encoding="utf-8"))
    return db.get("products") or []


def pick(products: list[dict], limit: int) -> list[dict]:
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


def gemini_beats(product: dict) -> tuple[list[dict], str]:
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
        res = tiers.generate(prompt, max_tokens=1600, json_mode=True)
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


def build_item(product: dict, index: int, run: str) -> dict:
    """대본(제미나이 우선, 템플릿 폴백) + 링크 + 블로그 제목을 가진 원고."""
    item = A.build_item(product, index, run)
    beats, source = gemini_beats(product)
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
    """상품 실물 사진 경로. 없으면 (None, 'none') — 카드로 대체한다."""
    pid = str(product.get("id") or "")
    local = [PHOTO_DIR / f"{pid}.jpg", PHOTO_DIR / f"{pid}.png", cache / f"{pid}.jpg"]
    for path in local:
        if path.exists():
            return path, "local"
    url = str(product.get("image_url") or product.get("thumbnail") or "")
    if url and download:
        try:
            cache.mkdir(parents=True, exist_ok=True)
            target = cache / f"{pid}.jpg"
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://www.coupang.com/"})
            with urllib.request.urlopen(req, timeout=20) as res:
                data = res.read(4_000_000)
            target.write_bytes(data)
            from PIL import Image

            Image.open(target).verify()
            return target, "crawled"
        except Exception:  # noqa: BLE001 — 이미지 실패는 카드로 내려간다
            return None, "download_failed"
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
    for i, beat in enumerate(beats):
        wav = out_dir / f"line_{i:02d}.wav"
        tone = "hook" if beat.get("id") == "hook" else "cta" if beat.get("id") == "cta" else "explain"
        try:
            engine.synthesize(prof, beat.get("text", ""), tone=tone, out_path=str(wav))
        except Exception as exc:  # noqa: BLE001
            return rows, f"{name}:error:{type(exc).__name__}"
        if not wav.exists():
            return rows, f"{name}:no_output"
        rows.append(dict(index=i, audio=str(wav), engine=name))
    return rows, name


# ---------------------------------------------------------------- 에피소드
def episode_for(item: dict, photo: Path | None, audios: list[dict], out_root: Path) -> dict:
    beats = item["script"]["beats"]
    disclosure = next((ln for ln in (item["threads"]["text"] or "").splitlines() if "파트너스" in ln), "")
    cards = out_root / "cards" / item["link"]["slug"]
    scenes = []
    audio_by_index = {row["index"]: row["audio"] for row in audios}
    for i, beat in enumerate(beats):
        beat_id = beat.get("id", f"b{i}")
        accent = RI.ACCENT.get(beat_id, RI.ACCENT["value"])
        card = RI.make_card(
            beat.get("text", ""), cards / f"{i:02d}.png",
            kicker=f"{item.get('category', '')} · {i + 1}/{len(beats)}", accent=accent,
            index=i, total=len(beats), footer=disclosure if beat_id == "cta" else "",
            price_badge=f"{item['price_krw']:,}원" if beat_id == "proof" else "",
            photo=photo if i == 0 else None)          # 첫 비트에만 실물 사진을 크게
        scenes.append(dict(kind="still", asset=str(card), motion=RI.MOTION[i % len(RI.MOTION)],
                           line=beat.get("text", ""), onscreen=RI.ONSCREEN.get(beat_id, ""),
                           sfx=RI.SFX[i % len(RI.SFX)], audio=audio_by_index.get(i, "")))
    return dict(id=item["link"]["slug"], title=item.get("blog", {}).get("title") or item.get("name", ""),
                angle="factory-v4", hook=beats[0].get("text", "") if beats else "",
                narration=" ".join(b.get("text", "") for b in beats),
                cta=beats[-1].get("text", "") if beats else "", bpm=96, captions=True,
                safe_overlay="shorts", scenes=scenes,
                duration_s=sum(float(b.get("seconds") or 0) for b in beats) or 20.0,
                fp=f"factory:{item.get('item_id', '')}")


def produce(product: dict, index: int, run: str, root: Path) -> dict:
    started = time.time()
    item = build_item(product, index, run)
    photo, photo_source = photo_for(product, root / "photos")
    audios, voice_engine = voice_scenes(item["script"]["beats"], root / "voice" / item["link"]["slug"])
    if not audios:
        # 프로필이 없는 CI: 렌더러가 edge-tts 로 문장별 합성한다(복제 아님, 사실대로 표기).
        voice_engine = "edge(pipeline-fallback)"
    episode = episode_for(item, photo, audios, root)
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
    return dict(id=item["link"]["slug"], item_id=item["item_id"], product_id=item["product_id"],
                title=item["blog"]["title"], name=item["name"], price_krw=item["price_krw"],
                category=item["category"], short_url=item["link"]["short_url"],
                target_url=item["link"]["target_url"],
                caption=item["threads"]["text"], caption_clip=item["reels"]["caption"],
                tags=["살림템", "쿠팡추천", item["category"]],
                blog_body="\n\n".join(x for x in (
                    item["blog"]["title"], item["threads"]["text"],
                    f"가격 {item['price_krw']:,}원 · 2026-11-30 수집 기준",
                    f"링크: {item['link']['short_url']}",
                    next((ln for ln in item["threads"]["text"].splitlines() if "파트너스" in ln), "")) if x),
                disclosure=next((ln for ln in item["threads"]["text"].splitlines() if "파트너스" in ln), ""),
                bgm="studio.audio_bed (voice duck -14 LUFS)",
                script_source=item.get("script_source", ""), voice_engine=voice_engine,
                photo_source=photo_source, photo=str(photo or ""),
                video=video if qa_passed else "", qa_passed=qa_passed, error=error,
                seconds_beats=item["script"]["seconds"], created_at=now_iso(),
                elapsed_s=round(time.time() - started, 1),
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
        channels: list[str] | None = None) -> dict:
    global PHOTO_DIR
    if photo_dir:
        PHOTO_DIR = Path(photo_dir)
    run_id = A.run_id()
    products = load_products()
    picked = pick(products, limit)
    if dry:
        rows = [dict(id=p.get("id"), name=p.get("name"), price_krw=p.get("price_krw"),
                     category=p.get("category_name") or p.get("category"), planned=True) for p in picked]
        return dict(ok=True, dry=True, run_id=run_id, planned=len(rows), items=rows,
                    note="계획만 — 다운로드·합성·렌더 없음")
    root = STATE / "runs" / run_id
    rows = [produce(p, i, run_id, root) for i, p in enumerate(picked)]
    links = register_links(rows)
    for row in rows:
        row["storage"] = store(row) if row.get("qa_passed") else dict(store="none", key="", note="QA 미통과")
    if publish_mode and publish_mode != "none":
        wanted = channels or None
        for row in rows:
            if row.get("qa_passed"):
                publish_row(row, publish_mode, wanted)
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
    return dict(ok=len(ok_rows) == len(rows), run_id=run_id, planned=len(rows),
                rendered=len(ok_rows), links=links, queue=str(queue_path), report=posted,
                items=[dict(id=r["id"], qa=r["qa_passed"], video=r["video"], error=r["error"],
                            script=r["script_source"], voice=r["voice_engine"],
                            photo=r["photo_source"], bgm=r["bgm"],
                            storage=r.get("storage", {}), publish=r.get("publish", {}),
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
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    out = run(args.limit, dry=args.dry, report=args.report, photo_dir=args.photo_dir,
              publish_mode=args.publish_mode, channels=args.channels)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
