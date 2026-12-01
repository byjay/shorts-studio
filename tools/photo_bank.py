#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""상품 실사진 창고 — 렌더 전에 '진짜 사진이 있는 상품'만 큐에 올리기 위한 도구.

2026-12-01 장애 ①: `work/product_db_1000/products_1000.json` 1,059건은 `image_url` 이
전부 비어 있어 새 편이 **검은 화면**으로 나왔다. 사진은 커밋할 수 없고(저작권·용량),
쿠팡 상품 페이지는 데이터센터 IP 를 403 으로 막는다. 그래서 두 단계로 나눈다.

 1) 수집(브라우저가 필요한 유일한 단계)
    사람(또는 브라우저를 다루는 에이전트)이 `plan` 이 준 상품 페이지를 열고
    `document.querySelector('meta[property="og:image"]').content` 값을 적는다.
    그 값을 `import-browser` 로 넣으면 여기서 CDN 기하(`1000x1000ex`)로 올려
    실제로 내려받아 크기를 확인한 뒤 `data/photos.json`(오버레이)에 기록한다.
 2) 사용(무인)
    CDN 은 인증이 필요 없어 GitHub Actions·Worker 에서도 바로 받는다.
    `factory_auto.py` 가 오버레이를 읽어 `image_url` 로 쓰고, 받기에 실패하면
    사진 게이트(`FACTORY_REQUIRE_PHOTO`)가 그 상품을 건너뛴다.

명령
    python3 tools/photo_bank.py status
    python3 tools/photo_bank.py plan --limit 20 --json
    python3 tools/photo_bank.py add --id 7869821820 --url 'https://thumbnail.coupangcdn.com/...'
    python3 tools/photo_bank.py import-browser state/photos_browser_20261201.json --json

원칙: 크기를 지어내지 않는다. 내려받아 PIL 로 연 실제 픽셀만 적는다.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parents[1]
sys.path.insert(0, str(REPO))

DB = Path(os.environ.get("FACTORY_PRODUCTS") or (WORKSPACE / "work" / "product_db_1000"
                                                 / "products_1000.json"))
OVERLAY = Path(os.environ.get("FACTORY_PHOTO_OVERLAY") or (REPO / "data" / "photos.json"))
PHOTO_DIR = Path(os.environ.get("FACTORY_PHOTO_DIR") or (WORKSPACE / "work" / "product_db_1000"
                                                          / "images"))
MANUAL_GLOB = str(REPO / "crawlers" / "out" / "products_manual_*.json")
KST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def now_iso() -> str:
    return datetime.now(KST).replace(microsecond=0).isoformat()


def load_overlay() -> dict:
    try:
        data = json.loads(OVERLAY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("schema", "photo_bank@1")
    data.setdefault("items", {})
    return data


def save_overlay(data: dict) -> Path:
    OVERLAY.parent.mkdir(parents=True, exist_ok=True)
    data["updated_at"] = now_iso()
    OVERLAY.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return OVERLAY


def large(url: str, size: int = 1000) -> str:
    """쿠팡 CDN 썸네일 기하를 `size x size` 로 올린다(원본보다 크게 요청하지 않는다)."""
    if not url:
        return url
    url = url.replace("//thumbnail", "https://thumbnail", 1) if url.startswith("//") else url
    m = re.search(r"/thumbnails/remote/(\d+)x(\d+)ex/", url)
    if m:
        return url[:m.start()] + f"/thumbnails/remote/{size}x{size}ex/" + url[m.end():]
    return url


def download(url: str, timeout: int = 25):
    """내려받아 (bytes, (w,h), mode) 를 돌려준다. 실패는 예외로."""
    import urllib.request

    from PIL import Image

    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Referer": "https://www.coupang.com/"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        data = res.read(8_000_000)
    im = Image.open(io.BytesIO(data))
    im.verify()
    im = Image.open(io.BytesIO(data))
    return data, im.size, im.mode


def _db_products() -> list[dict]:
    rows: list[dict] = []
    import glob as _glob

    for extra in sorted(_glob.glob(MANUAL_GLOB)):
        try:
            manual = json.loads(Path(extra).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for p in manual.get("products") or []:
            rows.append(dict(id=str(p.get("product_id") or ""), name=p.get("name") or "",
                             image_url=((p.get("offers") or [{}])[0].get("image_url") or "")))
    try:
        base = json.loads(DB.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        base = {}
    for p in base.get("products") or []:
        rows.append(dict(id=str(p.get("id") or ""), name=p.get("name") or "",
                         image_url=p.get("image_url") or p.get("thumbnail") or ""))
    return [r for r in rows if r["id"]]


def status() -> dict:
    overlay = load_overlay()
    products = _db_products()
    seen, have_db, have_overlay, have_local = set(), 0, 0, 0
    for p in products:
        if p["id"] in seen:
            continue
        seen.add(p["id"])
        if p["image_url"]:
            have_db += 1
        if p["id"] in overlay["items"]:
            have_overlay += 1
        if (PHOTO_DIR / f"{p['id']}.jpg").exists() or (PHOTO_DIR / f"{p['id']}.png").exists():
            have_local += 1
    ready = 0
    by_id = {}
    for p in products:
        prev = by_id.get(p["id"]) or {}
        by_id[p["id"]] = dict(id=p["id"], image_url=prev.get("image_url") or p["image_url"])
    for pid, row in by_id.items():
        if (row["image_url"] or pid in overlay["items"]
                or (PHOTO_DIR / f"{pid}.jpg").exists()
                or (PHOTO_DIR / f"{pid}.png").exists()):
            ready += 1
    return dict(total=len(seen), db_image=have_db, overlay=have_overlay, local=have_local,
                ready=ready, missing=len(seen) - ready, overlay_path=str(OVERLAY),
                photo_dir=str(PHOTO_DIR))


def plan(limit: int = 20) -> dict:
    """사진이 없는 상품 중 다음에 브라우저로 볼 목록 — og:image 를 읽을 주소를 준다."""
    overlay = load_overlay()
    todo, seen = [], set()
    for p in _db_products():
        pid = p["id"]
        if pid in seen:
            continue
        seen.add(pid)
        if p["image_url"] or pid in overlay["items"]:
            continue
        if (PHOTO_DIR / f"{pid}.jpg").exists() or (PHOTO_DIR / f"{pid}.png").exists():
            continue
        todo.append(dict(id=pid, name=p["name"],
                         page=f"https://www.coupang.com/vp/products/{pid}" if pid.isdigit() else "",
                         search=f"https://www.coupang.com/np/search?q={p['name'][:40]}",
                         js="document.querySelector('meta[property=\"og:image\"]').content"))
        if len(todo) >= limit:
            break
    return dict(count=len(todo), items=todo,
                how=("브라우저로 items[].page 를 열고 items[].js 를 실행해 나온 CDN 주소를 모아 "
                     "`photo_bank.py import-browser <json>` 로 넣는다"))


def add(pid: str, url: str, *, store_local: bool = True) -> dict:
    pid = str(pid)
    if not pid or not url:
        raise SystemExit("--id 와 --url 이 필요하다")
    candidates = [large(url, 1000), url]
    errors = []
    for cand in candidates:
        try:
            data, size, mode = download(cand)
            if max(size) < 600:
                raise ValueError(f"too small {size}")
            overlay = load_overlay()
            overlay["items"][pid] = dict(cdn=cand, size=list(size), mode=mode,
                                         source="coupang_cdn_og", at=now_iso())
            save_overlay(overlay)
            local = ""
            if store_local:
                PHOTO_DIR.mkdir(parents=True, exist_ok=True)
                target = PHOTO_DIR / f"{pid}.jpg"
                target.write_bytes(data)
                local = str(target)
            return dict(ok=True, id=pid, cdn=cand, size=list(size), bytes=len(data),
                        local=local, overlay=str(OVERLAY))
        except Exception as exc:  # noqa: BLE001 — 다음 후보(원본 URL)로
            errors.append(f"{type(exc).__name__}: {exc}"[:160])
    return dict(ok=False, id=pid, url=url, errors=errors)


def import_browser(path: str) -> dict:
    """브라우저 단계 산출물: [{"id": "...", "og_image": "..."}] 또는 {"<id>": "..."}."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = data.get("items") if isinstance(data, dict) else data
    if isinstance(rows, dict):
        rows = [dict(id=k, og_image=v) for k, v in rows.items()]
    done, failed = [], []
    for row in rows or []:
        pid = str(row.get("id") or row.get("product_id") or "")
        url = row.get("og_image") or row.get("image") or row.get("url") or ""
        result = add(pid, url)
        (done if result.get("ok") else failed).append(result)
    return dict(ok=not failed, added=len(done), failed=len(failed),
                items=done, errors=failed, status=status())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="photo_bank", description="상품 실사진 창고")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status")
    s.add_argument("--json", action="store_true")
    p = sub.add_parser("plan")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--json", action="store_true")
    a = sub.add_parser("add")
    a.add_argument("--id", required=True)
    a.add_argument("--url", required=True)
    a.add_argument("--no-local", action="store_true")
    a.add_argument("--json", action="store_true")
    i = sub.add_parser("import-browser")
    i.add_argument("path")
    i.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "status":
        out = status()
    elif args.cmd == "plan":
        out = plan(args.limit)
    elif args.cmd == "add":
        out = add(args.id, args.url, store_local=not args.no_local)
    else:
        out = import_browser(args.path)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
