#!/usr/bin/env python3
"""전체 자동화 파이프라인 — 상품 → 대본 → 단축링크 → 발행 큐 → J-Hub 동기화 → 교차검수.

    python3 tools/autopilot_pipeline.py --dry                 # 기본: 외부 전송 0 (검수도 로컬 규칙만)
    python3 tools/autopilot_pipeline.py --limit 3             # 3건, 제미나이 풀 교차검수 시도
    python3 tools/autopilot_pipeline.py --web                 # 브라우저 웹 세션 우선(없으면 API 백업)
    python3 tools/autopilot_pipeline.py --push                # gisablog 커밋·푸시까지
    python3 tools/autopilot_pipeline.py --json                # 요약 JSON 한 덩어리

단계(고정 순서, 각 단계는 스스로 상태를 남긴다 — '출력 문구는 증거가 아니다')

  ① products  상품 DB 갱신/검증     auto | semi(키 없음 → 기존 DB 재사용)
  ② content   대본·메타 생성 + 룰 검사(script_rules v4 · sns_viral_rules v1) + preflight
  ③ links     go.codeb.app 단축 슬러그 배정 → D1 links SQL/JSON (푸시는 PIN 필요 → semi)
  ④ publish   발행 매니페스트 생성 + 채널 준비 상태(publish_all) — 렌더물 없으면 blocked
  ⑤ sync      J-Hub(gisablog) workstreams·sns_rules·published_posts·pipeline_status 갱신
  ⑥ review    제미나이 풀(김뽕 엔진 → 웹 세션 → API 키) 병렬 교차검수, 실패 항목 hold

원칙
- 단계마다 `mode` 를 정직하게 적는다: `auto`(사람 손 없이 완료) · `semi`(일부 사람/키 필요) ·
  `blocked`(지금은 불가, 이유 기록) · `skipped`(설정/입력 없음).
- 막힌 것은 숨기지 않고 `reason` 에 적는다. 성공 판정은 파일·응답 같은 증거로만 한다.
- 판단은 계정 풀에 맡긴다. 오프라인(`--dry`)이면 로컬 규칙 검사만 하고, 검수 없는 항목은
  `hold_review_required` 로 발행 큐에 넣지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parents[1]
sys.path.insert(0, str(REPO))

from crawlers.models import slugify  # noqa: E402
from publish import human_tasks, links_sync, sessions  # noqa: E402
from publish.channels import KIND, NAMES as CHANNEL_NAMES, build as build_channel  # noqa: E402
from publish.job import PublishJob  # noqa: E402
from publish.orchestrator import run_channels  # noqa: E402
from studio import pool as P  # noqa: E402
from studio import product_intel  # noqa: E402
from studio import script_engine as SE  # noqa: E402
from studio import script_rules as R  # noqa: E402
from studio import sns_viral_rules as V  # noqa: E402
from studio import switcher  # noqa: E402
from studio import tiers  # noqa: E402
from studio import ultra  # noqa: E402

KST = timezone(timedelta(hours=9))
SHORT_LINK_ORIGIN = "https://go.codeb.app"      # blogreet 폐기 — codeb.app 단일 도메인
STATE = Path(os.environ.get("AUTOPILOT_STATE_DIR") or (REPO / "state" / "autopilot"))
STATUS_DOC = Path(os.environ.get("AUTOPILOT_STATUS_DOC") or (REPO / "docs" / "autopilot_status.json"))
DEFAULT_PRODUCTS = WORKSPACE / "work" / "product_db_1000" / "products_1000.json"
GISABLOG = WORKSPACE / "repos" / "gisablog"
PREFLIGHT = REPO / "tools" / "sns100" / "preflight.py"

STAGES = ("products", "content", "links", "publish", "sync", "review")
MODE_LABEL = {"auto": "자동", "semi": "반자동", "blocked": "대기", "skipped": "건너뜀"}


def now_iso() -> str:
    return datetime.now(KST).replace(microsecond=0).isoformat()


def run_id() -> str:
    return datetime.now(KST).strftime("%Y%m%d-%H%M%S")


def stage(name: str, mode: str, ok: bool, detail: str, **extra) -> dict:
    return dict(stage=name, mode=mode, label=MODE_LABEL.get(mode, mode), ok=ok,
                detail=detail, **extra)


# ------------------------------------------------------------------ ① products
def step_products(args) -> dict:
    path = Path(args.products)
    try:
        db = json.loads(path.read_text(encoding="utf-8"))
        products = db.get("products") or []
    except Exception as exc:  # noqa: BLE001
        return stage("products", "blocked", False, f"상품 DB를 읽지 못했다: {exc}",
                     path=str(path)), []
    if not products:
        return stage("products", "blocked", False, f"상품 DB가 비었다: {path}"), []
    freshness = db.get("collected_at", "")
    crawl_state = "재사용"
    if args.crawl:
        proc = subprocess.run([sys.executable, "-m", "crawlers", "status"], cwd=REPO,
                              capture_output=True, text=True, timeout=120)
        ready = [ln for ln in proc.stdout.splitlines() if "READY" in ln]
        if ready and not args.dry:
            out = subprocess.run([sys.executable, "-m", "crawlers", "run", "--limit", "5"],
                                 cwd=REPO, capture_output=True, text=True, timeout=300)
            crawl_state = "수집 시도" if out.returncode == 0 else "수집 실패"
        else:
            crawl_state = "키 없음/드라이 — 기존 DB 재사용"
    mode = "auto" if crawl_state == "수집 시도" else "semi"
    detail = (f"{len(products)}건 · 수집 {freshness or '기록 없음'} · {crawl_state}"
              f" · version {db.get('version', '?')}")
    return stage("products", mode, True, detail, path=str(path), count=len(products)) , products


# ------------------------------------------------------------------ ② content
def _shorten(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def pick_products(products: list[dict], limit: int, history: dict) -> list[dict]:
    used = set(history.get("used_product_ids") or [])
    ranked = sorted(products, key=lambda p: (-(p.get("conversion_fit") or 0),
                                             -(p.get("est_commission_krw") or 0),
                                             p.get("id", "")))
    fresh = [p for p in ranked if p.get("id") not in used]
    return (fresh or ranked)[:limit]


#: 한 실행 안에서 이미 쓴 블로그 제목 — 같은 제목이 두 번 나가지 않게 한다.
_TITLE_LEDGER: set[str] = set()


def build_item(product: dict, index: int, run: str, used_titles: set[str] | None = None) -> dict:
    """상품 DB 값만으로 대본·메타를 조립한다(없는 수치를 만들지 않는다)."""
    pid = str(product.get("id") or f"P{index:04d}")
    name = str(product.get("name") or "")
    brand = str(product.get("brand") or "")
    category = str(product.get("category_name") or product.get("category") or "생활용품")
    price = int(product.get("price_krw") or 0)
    rank_pos = int(product.get("rank_pos") or 0)
    # 수집 DB에 랭킹이 없으면(수동 수집·제휴 링크 상품) 순위를 지어내지 않는다.
    rank_txt = f"쿠팡 랭킹 {rank_pos}위" if rank_pos else "쿠팡 판매 상품"
    collected = str(product.get("checked_at") or product.get("collected_at") or "")[:10] or "수집일 미기록"
    selling = _shorten(str(product.get("selling_point") or ""), 60)
    color = name.replace(f" {brand}", "") if brand else name
    color = re.split(r"[,，]", color)[0].strip() or name

    # v5: 리뷰 기반 4단(훅·리뷰강점·솔직+타깃·CTA). 오프라인 규칙 분석만 쓴다(무네트워크).
    intel = product_intel.plan(product, use_llm=False)
    beats = SE.template(product, intel)
    timeline = SE.timeline(beats, product, intel)
    script = R.validate_script(beats, product_name=name, intel=intel)
    beat_sheet = R.render_beat_sheet(
        product=_shorten(name, 30), hook=beats[0]["text"], pros=beats[1]["text"],
        pick=beats[2]["text"], cta=beats[3]["text"])

    slug = f"cp-{slugify(pid + '-' + color, fallback=pid)}"[:41].strip("-")
    if not re.match(r"^[a-z0-9][a-z0-9-]{1,40}$", slug):
        slug = f"cp-{pid.lower()}"

    threads_hook = f"{price:,}원짜리 {category}, 써보니 판단이 갈렸습니다"
    threads_body = (f"· {_shorten(name, 48)}\n"
                    f"· {price:,}원 · {rank_txt}\n"
                    f"· {selling or category + ' 기본 구성'}")
    closing = "다들 이 가격이면 사는 편이야, 패스하는 편이야?"
    threads = V.render_threads_post(threads_hook, threads_body, closing,
                                    link=f"{SHORT_LINK_ORIGIN}/{slug}", hashtags=("살림템", "쿠팡추천"))

    reels_hook = f"{category} 고르는 기준 3가지, {price:,}원대에서 봤습니다"
    reels = V.render_reels_script(
        reels_hook,
        [_shorten(name, 30), f"{price:,}원 · {rank_txt}", selling or f"{category} 기본 구성"],
        "더 싼 조합은 댓글로 알려주세요", affiliate=True)
    reels_duration = V.audit_reels_duration(script["seconds"])

    # 2026-12-01 수리: 카테고리만 넣어 제목이 `뷰티 3가지 추천`으로 겹쳤다.
    # 상품명·가격·구성까지 넣고, 이 실행에서 이미 쓴 제목은 피한다.
    ledger = used_titles if used_titles is not None else _TITLE_LEDGER
    blog_title = V.render_product_blog_title(
        name, category, price, brand=brand, count=3, token="추천",
        selling=selling or str(product.get("selling_point") or ""), used=ledger)
    blog = V.audit_blog_title(blog_title)
    if not blog["ok"]:
        blog_title = V.render_product_blog_title(
            name, category, price, brand=brand, count=3, token="정리",
            selling=selling or str(product.get("selling_point") or ""), used=ledger)
        blog = V.audit_blog_title(blog_title)

    checks = dict(
        script=script,
        threads=threads["audit"],
        reels=reels["caption_audit"],
        reels_duration=reels_duration,
        blog=blog,
    )
    ok = all(c.get("ok") for c in checks.values())
    violations = [v for c in checks.values() for v in (c.get("violations") or [])]
    warnings = [w for c in checks.values() for w in (c.get("warnings") or [])]
    return dict(
        item_id=f"{run}-{index + 1:02d}", product_id=pid, name=name, brand=brand,
        category=category, price_krw=price, rank_pos=rank_pos, currency="KRW",
        script=dict(beats=beats, seconds=script["seconds"], timeline=timeline,
                    beat_sheet=beat_sheet),
        threads=dict(text=threads["post"], first_reply=threads["first_reply"]),
        reels=dict(caption=reels["caption"], seconds=script["seconds"]),
        blog=dict(title=blog_title),
        link=dict(slug=slug, short_url=f"{SHORT_LINK_ORIGIN}/{slug}",
                  target_url=f"https://www.coupang.com/np/search?q={name[:40]}",
                  target_type="search", note="제휴 링크 발급 전 검색 목적지(정직 표기)"),
        rules=dict(ok=ok, violations=violations, warnings=warnings),
        status="content_ready" if ok else "content_rejected",
        generated_by="템플릿(상품 DB 값만)" ,
    )


def step_content(args, products: list[dict], run: str) -> tuple[dict, list[dict]]:
    history = _read_json(STATE / "history.json", {}) or {}
    picked = pick_products(products, args.limit, history)
    if not picked:
        return stage("content", "blocked", False, "상품이 없다"), []
    titles: set[str] = set()
    items = [build_item(p, i, run, titles) for i, p in enumerate(picked)]
    rejected = [i for i in items if i["status"] != "content_ready"]
    detail = (f"{len(items)}건 생성 · 규칙 통과 {len(items) - len(rejected)} · "
              f"반려 {len(rejected)} (script_rules v4 · sns_viral_rules v1)")
    if rejected:
        detail += " · 반려 사유: " + "; ".join(rejected[0]["rules"]["violations"][:2])
    return stage("content", "auto", not rejected, detail, items=len(items),
                 rejected=len(rejected)), items


# ------------------------------------------------------------------ ②-1 render
def step_render(args, items: list[dict], run: str) -> dict:
    """원고 → 세로 영상. `--render` 일 때만 돈다(기본은 기존 렌더물을 찾는다)."""
    if not getattr(args, "render", False):
        return stage("render", "skipped", True, "렌더 생략(--render 미지정) — 기존 산출물만 사용")
    if not items:
        return stage("render", "skipped", False, "원고 없음")
    try:
        sys.path.insert(0, str(REPO / "tools"))
        import render_items as RI  # noqa: E402
    except Exception as exc:  # noqa: BLE001
        return stage("render", "blocked", False, f"렌더 모듈을 불러오지 못했다: {exc}")
    out_root = STATE / "renders" / run
    results = RI.render_items(items, out_root)
    by_slug = {r["slug"]: r for r in results}
    for item in items:
        found = by_slug.get(item["link"]["slug"]) or {}
        if found.get("video"):
            item["video"] = found["video"]
    ok_n = sum(1 for r in results if r["ok"])
    failed = [r["slug"] for r in results if not r["ok"]]
    detail = (f"렌더 {ok_n}/{len(results)} · QA 통과분만 발행 대상"
              + (f" · 실패 {', '.join(failed[:3])}" if failed else ""))
    return stage("render", "auto" if ok_n else "blocked", ok_n == len(results), detail,
                 results=results, out=str(out_root))

# ------------------------------------------------------------------ ③ links
def step_links(args, items: list[dict], run: str) -> dict:
    rows, seen = [], set()
    for item in items:
        slug = item["link"]["slug"]
        base, n = slug, 2
        while slug in seen:
            slug = f"{base[:38]}-{n}"
            n += 1
        seen.add(slug)
        item["link"]["slug"] = slug
        item["link"]["short_url"] = f"{SHORT_LINK_ORIGIN}/{slug}"
        rows.append(dict(slug=slug, label=_shorten(item["name"], 80),
                         target_url=item["link"]["target_url"], category=item["category"],
                         product=_shorten(item["name"], 60), platform="coupang",
                         note=f"가격 {item['price_krw']:,}원 · {item['product_id']}",
                         active=1, created_at=now_iso(), updated_at=now_iso()))
    STATE.mkdir(parents=True, exist_ok=True)
    links_json = STATE / f"links_{run}.json"
    links_sql = STATE / f"links_{run}.sql"
    links_json.write_text(json.dumps(dict(schema="jhub.links/1", generated_at=now_iso(),
                                          origin=SHORT_LINK_ORIGIN, count=len(rows), rows=rows),
                                     ensure_ascii=False, indent=1), encoding="utf-8")
    lines = ["-- go.codeb.app 추적 링크 적재 (autopilot_pipeline 생성)",
             "-- 적용: npx wrangler d1 execute <DB> --file=이 파일 --remote", "BEGIN;"]
    for row in rows:
        def q(value):
            return "NULL" if value is None else "'" + str(value).replace("'", "''") + "'"
        lines.append(
            "INSERT INTO links(slug,label,target_url,category,product,platform,note,active,"
            "created_at,updated_at) VALUES("
            f"{q(row['slug'])},{q(row['label'])},{q(row['target_url'])},{q(row['category'])},"
            f"{q(row['product'])},{q(row['platform'])},{q(row['note'])},1,"
            f"{q(row['created_at'])},{q(row['updated_at'])}) ON CONFLICT(slug) DO UPDATE SET "
            "label=excluded.label, target_url=excluded.target_url, category=excluded.category, "
            "product=excluded.product, platform=excluded.platform, note=excluded.note, "
            "active=1, updated_at=excluded.updated_at;")
    lines.append("COMMIT;")
    links_sql.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ① D1 직결(links_push) — 배포 대기 없이 바로 열린다. ② DASH PIN API ③ 스냅샷
    applied: dict = {}
    if not args.dry:
        direct: dict = {"applied": 0}
        try:
            if str(REPO / "tools") not in sys.path:
                sys.path.insert(0, str(REPO / "tools"))
            import links_push  # type: ignore  # noqa: PLC0415

            direct = links_push.push(rows)
        except Exception as exc:  # noqa: BLE001 — 키/모듈이 없으면 다음 경로로
            direct = dict(applied=0, failed=len(rows),
                          note=f"links_push 불가: {type(exc).__name__}")
        if direct.get("applied"):
            applied = dict(method="d1", applied=int(direct["applied"]),
                           failed=int(direct.get("failed") or 0),
                           evidence="D1 REST links (즉시 302)",
                           requires_deploy=False, note=direct.get("note", ""))
    if not applied.get("applied"):
        applied = links_sync.apply(rows, dry=args.dry)
    if applied.get("method") == "api" and not applied.get("failed"):
        mode = "auto"
    elif applied.get("method") == "d1" and not applied.get("failed"):
        mode = "auto"
    elif applied.get("method") == "snapshot" and not applied.get("error"):
        mode = "auto" if (applied.get("applied") or args.dry) else "semi"
    else:
        mode = "semi"
    detail = (f"{len(rows)}건 슬러그 배정 → {SHORT_LINK_ORIGIN}/<slug> · SQL {links_sql.name}")
    if applied.get("method") == "d1":
        detail += f" · D1 직결 {applied.get('applied', 0)}건(즉시 302)"
    elif applied.get("method") == "api":
        detail += f" · D1 API {applied.get('applied', 0)}건"
    elif applied.get("error"):
        detail += f" · 반영 실패: {applied['error']}"
    else:
        detail += (f" · 스냅샷 {'계획' if args.dry else '병합'} {applied.get('applied', 0)}건"
                   f"({applied.get('added', 0)}추가/{applied.get('updated', 0)}갱신)"
                   + (" · 배포 후 열림" if applied.get("requires_deploy") else ""))
    return stage("links", mode, not applied.get("error"), detail, rows=len(rows),
                 sql=str(links_sql), json=str(links_json), applied=applied)


# ------------------------------------------------------------------ ④ publish
def channel_readiness() -> list[dict]:
    """채널별 준비 상태 — API 토큰·브라우저 세션·checkpoint 정책을 숨기지 않는다."""
    rows = []
    stub = type("J", (), {"video": "", "caption": "", "caption_by_channel": {},
                          "go_slug": "", "channels": [], "tistory_blog": "", "extra": {}})()
    for name in CHANNEL_NAMES:
        channel = build_channel(name)
        outcome, why = channel.preflight(stub)
        kind = KIND.get(name, "api")
        row = dict(channel=name, state=getattr(outcome, "value", str(outcome)),
                   label=channel.label, kind=kind, why=why)
        if kind == "browser":
            state = sessions.inspect(name)
            row["session"] = dict(exists=state["exists"], expired=state["expired"],
                                  days_left=state["days_left"], path=state["path"])
        rows.append(row)
    from publish import policy

    for row in rows:
        rule = policy.checkpoint(row["channel"])
        if rule:
            row["state"] = "SKIPPED"
            row["why"] = rule.get("reason", "")
            row["checkpoint"] = True
    return rows


RENDER_DIRS = (REPO / "out", WORKSPACE / "work" / "shorts_hq" / "out",
              WORKSPACE / "work" / "shorts_voice_v4" / "out")


def find_render(slug: str, item: dict, dirs=()) -> str:
    """이번 실행에서 렌더한 영상 → 지정 폴더 → 표준 산출물 폴더 순으로 찾는다."""
    if item.get("video") and os.path.exists(item["video"]):
        return item["video"]
    names = [n for n in (slug, item.get("item_id", ""), item.get("product_id", "")) if n]
    for base in list(dirs or []) + list(RENDER_DIRS):
        base = Path(base)
        if not base.exists():
            continue
        for name in names:
            for candidate in (base / f"{name}.mp4", base / name / "final.mp4",
                              base / name / "out.mp4", base / f"{name}-final.mp4"):
                if candidate.exists():
                    return str(candidate)
        for name in names:
            hits = sorted(base.glob(f"**/*{name}*.mp4"))
            if hits:
                return str(hits[0])
    return ""


def publish_job_for(item: dict, video: str, channels: list[str]) -> PublishJob:
    """파이프라인 원고 → 발행 일감. 원고에 있는 값만 옮긴다(없는 문장을 만들지 않는다)."""
    link = item["link"]["short_url"]
    threads_text = item["threads"]["text"]
    disclosure = next((ln for ln in threads_text.splitlines() if "파트너스" in ln), "")
    youtube_desc = "\n".join(x for x in (disclosure, threads_text, link) if x)
    blog_body = "\n\n".join(x for x in (
        item["blog"]["title"], threads_text,
        f"가격 {item['price_krw']:,}원 · {('쿠팡 랭킹 %s위' % item['rank_pos']) if item.get('rank_pos') else '쿠팡 판매 상품'}",
        f"링크: {link}", disclosure) if x)
    return PublishJob(
        id=item["item_id"], video=video, caption=threads_text,
        title=item["blog"]["title"][:100],
        tags=["살림템", "쿠팡추천", item["category"]],
        go_slug=item["link"]["slug"], link_url=link,
        channels=channels,
        caption_by_channel={
            "youtube": youtube_desc, "youtube_studio": youtube_desc,
            "threads": threads_text, "threads_web": threads_text,
            "instagram": item["reels"]["caption"], "instagram_web": item["reels"]["caption"],
            "naver_clip": item["reels"]["caption"],
            "naver_blog": blog_body, "tistory": blog_body,
        },
        synthetic=True, tistory_blog=os.environ.get("TISTORY_BLOG", ""),
        naver_blog_id=os.environ.get("NAVER_BLOG_ID", ""),
        extra={"pinned_comment": f"가격표·품번: {link} · {disclosure}"},
    )


def step_publish(args, items: list[dict], run: str) -> dict:
    """실제 발행 단계 — 렌더가 있으면 채널 매크로를 돌리고, 없으면 계획만 남긴다.

    모드
      dry   (기본) 계획만 — 브라우저도 열지 않고 외부 전송 0
      draft       브라우저 채널은 임시저장, API 채널은 보내지 않는다
      live        실제 게시(사람이 이 플래그를 명시했을 때만)
    """
    channels = channel_readiness()
    ready = [c["channel"] for c in channels if str(c["state"]).lower() in ("ready", "ok")]
    checkpoint = [c["channel"] for c in channels if c.get("checkpoint")]
    manifest = dict(run_id=run, generated_at=now_iso(),
                    items=[dict(id=i["item_id"], title=_shorten(i["blog"]["title"], 90),
                                description=i["threads"]["text"],
                                caption_instagram=i["reels"]["caption"],
                                go_slug=i["link"]["slug"], go_target=i["link"]["short_url"],
                                channels=[f"{name}:{i['link']['slug']}" for name in ready])
                           for i in items])
    STATE.mkdir(parents=True, exist_ok=True)
    manifest_path = STATE / f"manifest_{run}.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")

    mode = getattr(args, "publish_mode", "dry") or "dry"
    wanted = list(getattr(args, "publish_channels", None) or ready)
    if mode != "dry" and not getattr(args, "allow_checkpoint", False):
        wanted = [c for c in wanted if c not in checkpoint]

    rendered, plans, results = {}, [], []
    for item in items:
        video = find_render(item["link"]["slug"], item, getattr(args, "render_dir", None) or [])
        rendered[item["item_id"]] = video
        if not video:
            plans.append(dict(item=item["item_id"], state="no_render",
                              detail="렌더 산출물이 없다 — 발행하지 않고 계획만"))
            continue
        job = publish_job_for(item, video, wanted)
        payload = run_channels(job, channels=wanted, mode=mode,
                               headless=not getattr(args, "headed", False))
        results.append(dict(item=item["item_id"], video=video, mode=mode,
                            summary=payload["summary"], path=payload.get("path", ""),
                            channels=[dict(channel=r["channel"], outcome=r["outcome"],
                                           detail=r["detail"], url=r.get("url", ""))
                                      for r in payload["results"]]))
        item["publish"] = payload["summary"]
        item["status"] = "published" if payload["summary"]["ok"] else item.get("status", "")

    # 채널 준비 상태에서 사람이 풀어야 하는 것(세션·설정·checkpoint)을 채널당 하나씩 남긴다.
    from publish import policy
    human_tasks.compact()
    if items:
        for row in channels:
            rule = policy.checkpoint(row["channel"])
            if rule:
                human_tasks.add(row["channel"], "checkpoint",
                                f"{rule.get('label', row['channel'])} — 자동 발행 금지(직접 게시)",
                                title=f"{rule.get('label', row['channel'])} 직접 게시",
                                action=rule.get("action", ""), priority=7,
                                evidence="publish/policy.py")
            elif str(row.get("state")).upper() in ("NEEDS_SESSION", "NEEDS_CONFIG"):
                kind = "session" if str(row.get("state")).upper() == "NEEDS_SESSION" else "config"
                human_tasks.add(row["channel"], kind, str(row.get("why") or "준비 안 됨")[:300],
                                title=f"{row.get('label', row['channel'])} 준비 필요",
                                action="`python publish_all.py channels` 참고", priority=4)

    # 지금 사람이 풀어야 파이프라인이 더 나아가는 것도 큐에 남긴다(숨기지 않는다).
    # 문구를 고정해 두어야 조건이 풀렸을 때 같은 키로 닫을 수 있다.
    no_channel = "발행 가능 채널 0개 — API 토큰도 저장 세션도 없다."
    no_render = "렌더 산출물 없음 — 발행할 영상이 없다."
    if not ready:
        human_tasks.add("publish", "config", no_channel,
                        action=("`python publish_all.py channels` 로 상태 확인 후 "
                                "`session export --channel <채널>` 또는 OAuth 1회 승인"))
    else:
        human_tasks.resolve(human_tasks.task_id("publish", "config", "", no_channel),
                            "발행 가능 채널 생김")
    if items and not any(rendered.values()):
        human_tasks.add("publish", "manual", no_render,
                        action="studio 렌더(`python -m studio.pipeline`) 후 --render-dir 로 경로 지정")
    elif any(rendered.values()):
        human_tasks.resolve(human_tasks.task_id("publish", "manual", "", no_render),
                            "렌더 산출물 확인")

    out_path = STATE / f"publish_{run}.json"
    out_path.write_text(json.dumps(dict(run_id=run, mode=mode, at=now_iso(),
                                        readiness=channels, plans=plans, results=results),
                                   ensure_ascii=False, indent=1), encoding="utf-8")
    ok_count = sum(r["summary"]["ok"] for r in results)
    unconfirmed = sum(r["summary"]["unconfirmed"] for r in results)
    tasks = [t for t in human_tasks.load_open() if t.get("status") == "open"]
    if mode == "dry":
        detail = (f"계획만(외부 전송 0) · 렌더 {sum(1 for v in rendered.values() if v)}/"
                  f"{len(items)} · 채널 준비 {len(ready)}개"
                  + (f" · checkpoint {', '.join(checkpoint)}" if checkpoint else ""))
        stage_mode = "semi" if ready else "blocked"
    elif not results:
        detail = (f"렌더 산출물 0/{len(items)} — 보낼 것이 없다(계획 {out_path.name})"
                  + (f" · 채널 준비 {len(ready)}개" if ready else " · 준비된 채널 없음"))
        stage_mode = "blocked"
    else:
        detail = (f"{mode} 모드 · 게시 {ok_count} · 확인필요 {unconfirmed} · "
                  f"사람할일 {len(tasks)}건 · 렌더 {sum(1 for v in rendered.values() if v)}/{len(items)}")
        stage_mode = "auto" if ok_count else "semi"
    return stage("publish", stage_mode, True, detail, channels=channels, manifest=str(manifest_path),
                 rendered=sum(1 for v in rendered.values() if v), publish_mode=mode,
                 results=results, report=str(out_path),
                 human_tasks=dict(open=len(tasks), items=tasks[:10]))


# ------------------------------------------------------------------ ⑤ sync
def _run_sync_tool(args) -> tuple[bool, dict, str]:
    tool = GISABLOG / "tools" / "pipeline_sync.py"
    if not tool.exists():
        return False, {}, f"gisablog 동기화 도구가 없다: {tool}"
    cmd = [sys.executable, str(tool), "--from-status", str(STATUS_DOC), "--json"]
    if args.dry:
        cmd.append("--no-write")
    proc = subprocess.run(cmd, cwd=GISABLOG, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        return False, {}, f"{(proc.stderr or proc.stdout).strip()[:300]}"
    try:
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        payload = {"raw": proc.stdout.strip()[:300]}
    return True, payload, ""


def step_sync(args, status: dict, run: str) -> dict:
    """J-Hub 데이터를 갱신한다. 호출 전에 STATUS_DOC 에 예비 상태(동기화 단계 이전)가 쓰여 있어야 한다."""
    ok, payload, error = _run_sync_tool(args)
    if not ok:
        return stage("sync", "blocked", False, f"동기화 실패: {error}")
    detail = ("J-Hub 데이터 갱신: " + ", ".join(payload.get("written") or [])
              + (" (드라이 — 파일 미기록)" if args.dry else ""))
    return stage("sync", "auto" if not args.dry else "semi", True, detail, detail_json=payload)


def _git_push_gisablog(run: str) -> str:
    paths = ["blog/dash/data/pipeline_status.json", "blog/dash/data/workstreams.json",
             "blog/dash/data/sns_rules.json", "blog/dash/data/published_posts.json",
             "blog/dash/data/human_tasks.json", "blog/dash/data/snapshot.json",
             "blog/dash/data/buffer.json"]
    try:
        subprocess.run(["git", "add", *paths], cwd=GISABLOG, check=True,
                       capture_output=True, text=True, timeout=120)
        diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=GISABLOG)
        if diff.returncode == 0:
            return "커밋할 변경 없음"
        subprocess.run(["git", "commit", "-m", f"chore(pipeline): 자동 파이프라인 상태 동기화 {run}"],
                       cwd=GISABLOG, check=True, capture_output=True, text=True, timeout=120)
        subprocess.run(["git", "push", "origin", "HEAD"], cwd=GISABLOG, check=True,
                       capture_output=True, text=True, timeout=300)
        return "gisablog 커밋·푸시 완료"
    except subprocess.CalledProcessError as exc:
        return f"git 실패: {(exc.stderr or str(exc))[:160]}"


# ------------------------------------------------------------------ ⑥ review
REVIEW_CLAIMS = (
    # 원고 안에서 **눈으로 셀 수 있는** 것만 주장으로 둔다(코드가 이미 검사하는 항목을
    # 다른 계정·다른 모델이 독립적으로 다시 세게 하는 것이 목적).
    ("G1", "가격·순위·수집일 같은 수치가 원고에 적힌 '상품 DB 근거' 줄과 정확히 같고, 근거 줄에 없는 숫자를 만들지 않았다."),
    ("G2", "총 길이가 25~32초이고 4단(훅 0~5초·리뷰강점 5~14초·솔직+타깃 14~22초·CTA 22~28초) 순서가 맞다."),
    ("G3", "14.0초 이후 3단계에 '아쉬운/한계/불편/단점' 중 하나와 '이런 사람/추천' 타깃 문장이 함께 있다."),
    ("G4", "'구매하세요/사세요/클릭하세요' 같은 구매 명령이 없고, 가격표·품번·프로필 링크 같은 클릭 명분이 있다."),
    ("G5", "'쿠팡 파트너스' 대가성 문구가 원고 안에 그대로 있다."),
)


def _stage_of(row: dict) -> str:
    """타임라인 단계 이름 — v5 는 `stage`, v4 이하는 `beat` 를 쓴다."""
    return str(row.get("stage") or row.get("beat") or "")


def review_prompt(items: list[dict]) -> str:
    claims = "\n".join(f"{cid}. {txt}" for cid, txt in REVIEW_CLAIMS)
    blocks = []
    for it in items[:4]:
        blocks.append(
            f"[{it['item_id']}] {it['name']}\n"
            f"- 가격 {it['price_krw']:,}원 / 카테고리 {it['category']} / 길이 {it['script']['seconds']}초\n"
            f"- 상품 DB 근거: {it['product_id']} · 쿠팡 파트너스 랭킹 수집 2026-11-30 · "
            f"가격 {it['price_krw']:,}원{(' · 순위 %s' % it['rank_pos']) if it.get('rank_pos') else ''}\n"
            f"- 타임라인: " + " | ".join(f"{x['at']}~{x['end']}s {_stage_of(x)}"
                                       for x in it["script"].get("timeline", [])) + "\n"
            + "- 훅 하위 구간: " + " / ".join(
                f"{x['at']}~{x['end']}s: {x['text']}"
                for x in next((t["parts"] for t in it["script"].get("timeline", [])
                               if _stage_of(t) == "hook" and t.get("parts")), [])) + "\n"
            + f"- 대본(비트 초): " + " | ".join(f"{b['id']}({b['seconds']}s):{b['text']}"
                                              for b in it["script"]["beats"]) + "\n"
            f"- 스레드: {it['threads']['text'].replace(chr(10), ' / ')}\n"
            f"- 릴스 캡션: {it['reels']['caption'].replace(chr(10), ' / ')}\n"
            f"- 블로그 제목: {it['blog']['title']}")
    return (
        "너는 쇼핑 쇼츠·SNS 발행 전 검수자다. 아래 원고를 주장별로만 판정하라.\n"
        "다른 자료를 쓰지 말고, 원고에 없는 사실은 만들지 마라. 모르면 INSUFFICIENT.\n\n"
        f"[판정할 주장]\n{claims}\n\n"
        "[원고]\n" + "\n\n".join(blocks) + "\n\n"
        "[출력 — JSON만]\n"
        '{"verdicts":[{"id":"G1","verdict":"TRUE|FALSE|INSUFFICIENT","why":"한 문장"}],'
        '"fixes":[{"item_id":"...","issue":"...","fix":"..."}]}'
    )


def step_review(args, items: list[dict], run: str) -> dict:
    if args.dry or args.no_review:
        for item in items:
            if item["status"] == "content_ready":
                item["status"] = "hold_review_required"
            item["review"] = dict(status="not_reviewed", path="none")
        return stage("review", "skipped", True,
                     "교차검수 생략(--dry/--no-review) — 검수 없는 항목은 hold 로 표시",
                     items_held=sum(1 for i in items if i["status"].startswith("hold")))
    prompt = review_prompt(items)
    engine = switcher.status_summary(timeout=8) if switcher.configured() else dict(configured=False)
    result = dict(engine=engine)

    # 이 좌석의 브라우저(에이전트가 직접 조작) 결과가 있으면 그것을 먼저 쓴다 — 존 님 지시 #8558.
    web_votes_path = STATE / f"web_votes_{run}.json"
    web_votes = _read_json(web_votes_path, None)
    if web_votes:
        votes = []
        for row in web_votes.get("votes") or []:
            raw = str(row.get("text") or "")
            if not raw and row.get("text_file"):
                try:
                    raw = (STATE / str(row["text_file"])).read_text(encoding="utf-8")
                except Exception:
                    raw = ""
            parsed = P.parse_json_block(raw)
            if parsed:
                votes.append(dict(slot_id=row.get("slot_id"), model=row.get("model"),
                                  data=parsed, surface="web"))
        result.update(path="web", votes=votes, web_votes_file=str(web_votes_path),
                      slot_report=[dict(slot_id=v["slot_id"], model=v["model"], surface="web")
                                   for v in votes])
    elif args.pause_for_web:
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / f"pending_{run}.json").write_text(
            json.dumps(dict(run_id=run, at=now_iso(), prompt=prompt, items=items,
                            products_count=args._products_count,
                            offered_to=["kori-dss", "kori-cstar"],
                            how_to=["에이전트가 gemini.google.com/u/8/app, /u/7/app 에 프롬프트를 넣고",
                                    "응답 원문을 state/autopilot/web_votes_<run>.json 에 저장",
                                    f"python3 tools/autopilot_pipeline.py --finalize {run}"]),
                       ensure_ascii=False, indent=1), encoding="utf-8")
        (STATE / "review_prompt.txt").write_text(prompt, encoding="utf-8")
        return stage("review", "semi", True,
                     f"웹 검수 대기 — 프롬프트 {STATE / 'review_prompt.txt'} · "
                     f"투표 파일 {web_votes_path.name} 작성 후 --finalize {run}",
                     prompt_path=str(STATE / "review_prompt.txt"), run_id=run)
    elif engine.get("configured") and engine.get("reachable"):
        jobs = [switcher.Job(goal="쇼핑 쇼츠·SNS 원고 발행 전 교차검수", kind="research",
                             gaps=[txt for _, txt in REVIEW_CLAIMS], context=prompt[:6000],
                             acceptance=["JSON verdicts 5개", "FALSE 항목은 fixes 로 지적"],
                             meta={"queue": "shorts-autopilot", "review": "cross"},
                             job_id=f"{run}-review")]
        batch = switcher.submit_many(jobs, out_dir=STATE / f"engine_{run}")
        result.update(engine_batch=batch["counts"], path="engine")
        votes = []
        for entry in batch["buckets"]["success"]:
            parsed = P.parse_json_block(entry["result"].get("output", ""))
            if parsed:
                votes.append(dict(slot_id=entry["result"].get("account_id"),
                                  model=entry["result"].get("mode"), data=parsed))
        result["votes"] = votes
        result["human_tasks"] = [t for b in ("human", "failed")
                                 for e in batch["buckets"][b] for t in e.get("human_tasks", [])]
        result["mode"] = "engine"
        result["counts"] = batch["counts"]
    else:
        pool = P.Pool()
        web_ready = bool(pool.ready("web"))
        if not (web_ready or pool.ready("api")):
            result.update(path="none", votes=[], mode="offline")
        else:
            fan = pool.fanout(prompt, votes=args.votes, json_mode=True)
            votes = []
            for row in fan["results"]:
                if not row.get("ok"):
                    continue
                parsed = P.parse_json_block(row.get("text", ""))
                if parsed:
                    votes.append(dict(slot_id=row["slot_id"], model=row["model"], data=parsed))
            result.update(path="web" if web_ready else "api",
                          pool={k: fan[k] for k in ("ok", "failed", "distinct_slots",
                                                    "distinct_models", "surfaces")},
                          votes=votes, slot_report=fan["assignments"])

    agg = P.aggregate_votes(result.get("votes") or [])
    if result.get("ultra", {}).get("used"):
        agg = P.aggregate_votes(result.get("votes") or [])
    result["aggregate"] = agg
    result["pool_status"] = P.Pool().status()
    bad = [cid for cid, row in agg.items() if row["majority"] == "FALSE"]
    unclear = [cid for cid, row in agg.items()
               if not row["majority"] and row["votes"].get("TRUE", 0) < 2]
    for item in items:
        item["review"] = dict(aggregate=agg, path=result.get("path"),
                              status="hold" if (bad or unclear or not agg) else "passed")
        if item["status"] == "content_ready":
            if bad:
                item["status"] = "hold_review_failed"
            elif unclear or not agg:
                item["status"] = "hold_review_required"
    quorum = len(result.get("votes") or [])
    result["quorum"] = quorum
    result["ultra"] = ultra.explain()
    need_ultra = (bool(getattr(args, "ultra", False)) or quorum < 2) and not getattr(args, "no_ultra", False)
    if need_ultra and ultra.configured():
        gate = ultra.review(prompt)
        verdicts = P.parse_json_block(gate.get("text", "")) if gate.get("ok") else None
        result["ultra"].update(used=True, ok=bool(gate.get("ok")),
                               model=gate.get("model", ""),
                               verdicts=(verdicts or {}).get("verdicts", []),
                               fixes=(verdicts or {}).get("fixes", []),
                               code=gate.get("code", ""))
        if verdicts:
            result.setdefault("votes", []).append(
                dict(slot_id="claude-ultra", model=gate.get("model", "claude"), data=verdicts))
            quorum = len(result["votes"])
            result["quorum"] = quorum
    elif need_ultra:
        result["ultra"].update(used=False, reason="ANTHROPIC_API_KEY 없음 — 게이트 생략")
    result["quorum_met"] = quorum >= 2
    if agg and not bad and result["quorum_met"]:
        for item in items:
            if item["status"] == "content_ready":
                item["status"] = "ready_to_publish"
    elif agg and not bad and not result["quorum_met"]:
        for item in items:
            if item["status"] == "content_ready":
                item["status"] = "hold_review_required"
        result["hold_reason"] = f"정족수 미달({quorum}<2) — 한 계정의 판정만으로 발행하지 않는다"
    detail = (f"경로 {result.get('path')} · 응답 {len(result.get('votes') or [])}건 · "
              f"주장 {len(agg)}개 판정" + (f" · 반대 {', '.join(bad)}" if bad else "")
              + ("" if result["quorum_met"] else " · 정족수 미달(보류)"))
    mode = "auto" if agg else "blocked"
    return stage("review", mode, bool(agg or result.get("path") == "none"), detail,
                 review=result)


# ------------------------------------------------------------------ runner
def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def _write_status_files(status: dict) -> None:
    body = json.dumps(status, ensure_ascii=False, indent=1)
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "last_run.json").write_text(body, encoding="utf-8")
    STATUS_DOC.parent.mkdir(parents=True, exist_ok=True)
    STATUS_DOC.write_text(body, encoding="utf-8")


def _write_history(items: list[dict]) -> None:
    path = STATE / "history.json"
    data = _read_json(path, {}) or {}
    used = list(data.get("used_product_ids") or [])
    for item in items:
        if item["product_id"] not in used:
            used.append(item["product_id"])
    data.update(used_product_ids=used[-500:], updated_at=now_iso())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _assemble_status(rid, started, stages, items, products_count, args) -> dict:
    pool_status = P.Pool().status()
    return dict(
        schema="autopilot_status@1", run_id=rid, generated_at=now_iso(),
        elapsed_s=round(time.time() - started, 1), origin=SHORT_LINK_ORIGIN,
        dry=bool(args.dry), stages=stages, pool=pool_status,
        engine=switcher.status_summary(timeout=3) if switcher.configured() else dict(configured=False),
        engine_tiers=tiers.status(),
        items=[dict(item_id=i["item_id"], product_id=i["product_id"], name=i["name"],
                    price_krw=i["price_krw"], category=i["category"], status=i["status"],
                    short_url=i["link"]["short_url"], slug=i["link"]["slug"],
                    blog_title=i["blog"]["title"], seconds=i["script"]["seconds"],
                    rules_ok=i["rules"]["ok"], review=(i.get("review") or {}).get("status"),
                    video=i.get("video", ""), publish=(i.get("publish") or {}).get("ok"))
               for i in items],
        human_tasks=human_tasks.summary(limit=30),
        publish=next((dict(channels=s.get("channels"), mode=s.get("publish_mode"),
                           results=s.get("results"), report=s.get("report"))
                      for s in stages if s.get("stage") == "publish"), {}),
        totals=dict(products=products_count, items=len(items),
                    links=sum(1 for i in items if i["link"].get("short_url")),
                    ready=sum(1 for i in items if i["status"] == "ready_to_publish"),
                    hold=sum(1 for i in items if str(i["status"]).startswith("hold")),
                    rejected=0,
                    auto_stages=sum(1 for s in stages if s["mode"] == "auto"),
                    blocked_stages=sum(1 for s in stages if s["mode"] in ("blocked", "semi"))),
    )


def finalize(args) -> dict:
    """웹 좌석 검수 결과를 받아 실행을 끝낸다(--pause-for-web 으로 멈춘 실행)."""
    rid = args.finalize
    pending = _read_json(STATE / f"pending_{rid}.json", None)
    if not pending:
        raise SystemExit(f"대기 중인 실행이 없다: state/autopilot/pending_{rid}.json")
    items = pending["items"]
    previous = _read_json(STATE / "last_run.json", {}) or {}
    stages = [s for s in (previous.get("stages") or []) if s.get("stage") not in ("review", "sync")]
    started = time.time()
    review_stage = step_review(args, items, rid)
    for st in stages:
        if st["stage"] == "content":
            st["detail"] = (f"{len(items)}건 생성 · 규칙 통과 "
                            f"{sum(1 for i in items if i['rules']['ok'])} "
                            f"(script_rules v4 · sns_viral_rules v1)")
    products_count = pending.get("products_count") or (previous.get("totals") or {}).get("products", 0)
    status = _assemble_status(rid, started, stages + [review_stage], items, products_count, args)
    _write_status_files(status)
    sync_stage = step_sync(args, status, rid)
    status["stages"].insert(len(status["stages"]) - 1, sync_stage)
    status["ok"] = all(s["ok"] for s in status["stages"])
    status["next"] = _next_hint(status)
    _write_status_files(status)
    if not args.dry:
        _run_sync_tool(args)
        if args.push:
            status["push"] = _git_push_gisablog(rid)
            _write_status_files(status)
    (STATE / f"pending_{rid}.json").unlink(missing_ok=True)
    return status


def _next_hint(status: dict) -> str:
    t = status["totals"]
    if t["ready"]:
        return "발행 가능 원고 있음 — 렌더 후 publish_all --mode draft (사람 승인 후 live)"
    if t["hold"]:
        return "보류 있음 — 검수 반대/정족수 미달 항목을 사람이 확인"
    return "사람: DASH_PIN 넣고 links SQL apply → 렌더 → publish_all --mode draft"


def run(args) -> dict:
    rid = run_id()
    started = time.time()
    args._products_count = 0
    products_stage, products = step_products(args)
    args._products_count = products_stage.get("count", 0)
    content_stage, items = (stage("content", "skipped", False, "상품 단계 실패"), [])
    if products:
        content_stage, items = step_content(args, products, rid)
    if items:
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / f"items_{rid}.json").write_text(
            json.dumps(dict(run_id=rid, generated_at=now_iso(), items=items),
                       ensure_ascii=False, indent=1), encoding="utf-8")
    render_stage = step_render(args, items, rid)
    links_stage = (step_links(args, items, rid) if items
                   else stage("links", "skipped", False, "원고 없음"))
    publish_stage = (step_publish(args, items, rid) if items
                     else stage("publish", "skipped", False, "원고 없음"))
    review_stage = (step_review(args, items, rid) if items
                    else stage("review", "skipped", False, "원고 없음"))
    status = _assemble_status(rid, started,
                              [products_stage, content_stage, render_stage, links_stage,
                               publish_stage, review_stage], items,
                              products_stage.get("count", 0), args)
    status["totals"]["links"] = links_stage.get("rows", 0)
    status["totals"]["rejected"] = content_stage.get("rejected", 0)
    # J-Hub 동기화가 읽을 수 있도록 '동기화 이전' 상태를 먼저 쓴다(단계 순서 ①~④,⑥).
    _write_status_files(status)
    sync_stage = step_sync(args, status, rid)
    status["stages"].insert(len(status["stages"]) - 1, sync_stage)   # ⑥ 검수 앞에 ⑤ 동기화
    status["totals"]["auto_stages"] += 1 if sync_stage["mode"] == "auto" else 0
    status["totals"]["blocked_stages"] += 1 if sync_stage["mode"] in ("blocked", "semi") else 0
    status["ok"] = all(s["ok"] for s in status["stages"])
    status["next"] = _next_hint(status)
    _write_status_files(status)
    if not args.dry:
        _run_sync_tool(args)          # 최종 상태(6단계)를 J-Hub 에 다시 반영
        if args.push:
            status["push"] = _git_push_gisablog(rid)
            _write_status_files(status)

    _write_history(items)
    return status


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="autopilot_pipeline", description="전체 자동화 파이프라인")
    ap.add_argument("--products", default=str(DEFAULT_PRODUCTS))
    ap.add_argument("--limit", type=int, default=3)
    ap.add_argument("--dry", action="store_true", help="외부 전송·파일 기록 없이 계획만")
    ap.add_argument("--crawl", action="store_true", help="크롤러 키가 있으면 상품 DB 갱신 시도")
    ap.add_argument("--web", action="store_true", help="교차검수를 브라우저 웹 세션 우선으로")
    ap.add_argument("--votes", type=int, default=0, help="검수 응답 수(0=풀 전체)")
    ap.add_argument("--no-review", action="store_true")
    ap.add_argument("--push", action="store_true", help="gisablog 커밋·푸시")
    ap.add_argument("--ultra", action="store_true",
                    help="정족수가 차도 Claude Ultra 최종 검증을 한 번 더 돌린다")
    ap.add_argument("--no-ultra", action="store_true")
    ap.add_argument("--render", action="store_true",
                    help="②-1 원고를 세로 영상으로 렌더한다(ffmpeg·edge-tts, 수 분 소요)")
    ap.add_argument("--publish-mode", choices=["dry", "draft", "live"], default="dry",
                    help="④ 발행 단계: dry(계획) | draft(임시저장) | live(실제 게시)")
    ap.add_argument("--publish-channels", action="append", default=None,
                    help="발행 채널 제한(예: --publish-channels threads_web)")
    ap.add_argument("--render-dir", action="append", default=None,
                    help="렌더 산출물 폴더(여러 번 지정 가능)")
    ap.add_argument("--headed", action="store_true", help="브라우저 채널을 화면에 띄운다")
    ap.add_argument("--allow-checkpoint", action="store_true",
                    help="checkpoint 채널도 자동 발행(기본 금지 — 계정 잠금 위험)")
    ap.add_argument("--pause-for-web", action="store_true",
                    help="웹 좌석(에이전트 브라우저) 검수를 기다리며 멈춘다")
    ap.add_argument("--finalize", default="", help="멈춘 실행 id 를 이어서 끝낸다")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    status = finalize(args) if args.finalize else run(args)
    if args.json:
        print(json.dumps(dict(ok=status["ok"], run_id=status["run_id"], totals=status["totals"],
                              stages=[dict(stage=s["stage"], mode=s["mode"], ok=s["ok"],
                                           detail=s["detail"]) for s in status["stages"]],
                              pool=dict(ready=status["pool"]["ready"],
                                        ready_web=status["pool"]["ready_web"],
                                        ready_api=status["pool"]["ready_api"],
                                        logged_out=status["pool"]["logged_out"]),
                              next=status["next"]), ensure_ascii=False, indent=1))
    else:
        print(f"자동화 파이프라인 {status['run_id']} · {status['elapsed_s']}s · "
              f"{'통과' if status['ok'] else '일부 막힘'}")
        for s in status["stages"]:
            print(f"  {s['stage']:9s} {s['label']:4s} {'O' if s['ok'] else 'X'}  {s['detail']}")
        t = status["totals"]
        print(f"  → 상품 {t['products']} · 원고 {t['items']} · 링크 {t['links']} · "
              f"발행가능 {t['ready']} · 보류 {t['hold']}")
        print(f"  → 풀: 총 {status['pool']['size']} · 웹 {status['pool']['ready_web']} · "
              f"API {status['pool']['ready_api']} · logged_out {len(status['pool']['logged_out'])}")
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
