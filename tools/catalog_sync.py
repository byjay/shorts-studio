#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""🗂️ 카탈로그 동기화 — 워커(shorts-crawler/factory)의 상품 카탈로그를 로컬 DB 옆으로 가져온다.

왜 필요한가 (2026-12-03 실측)
  워커 D1 에는 사진 있는 상품 279개(이름·가격·리뷰수·CDN 사진)가 있는데, 렌더러가 읽는
  로컬 `data/products_1000.json`(1,059건)에는 그중 일부가 없어 오늘 18편 중 9편이
  `product_not_in_db` 로 실패했다. 큐는 워커 카탈로그를 보고 작업을 만들지만, 렌더는
  로컬 DB 만 보기 때문다.

  이 스크립트가 워커 카탈로그(D1 `media_products`+`media_images`)와 렌더 큐
  (`/api/jobs/next`: 이름·사진 주소가 실려 있다)를 읽어 `data/products_live.json` 에
  모은다. `factory_auto.load_products()` 가 이 파일을 **빈 칸만 채우는** 오버레이로 합치므로
  기존 상품의 가격·제휴 링크를 덮어쓰지 않는다.

사용
    python3 tools/catalog_sync.py                 # 카탈로그 전체 + 대기 작업
    python3 tools/catalog_sync.py --ids 7506054272,319688139
    python3 tools/catalog_sync.py --ensure 319688139 --name "..." --image "https://..."

정직 규칙
  - 워커가 준 값만 쓴다. 없는 가격을 0 으로 '확인된 가격'처럼 만들지 않고, 비어 있으면 비워 둔다.
  - 이미 있는 값(로컬 DB 의 가격·제휴 링크)을 빈 값으로 덮지 않는다(merge 는 채우기만).
  - 실패해도 렌더는 계속된다(종료코드 0, 마지막 줄에 이유를 남긴다).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parents[1]
KST = timezone(timedelta(hours=9))
OUT = Path(os.environ.get("FACTORY_LIVE_PRODUCTS") or (REPO / "data" / "products_live.json"))
#: 이 D1 이 크롤러·공장·운영 워커의 공용 DB 다(wrangler.toml `DB`).
D1_ID = os.environ.get("CLOUDFLARE_D1_ID", "").strip() or "7c3c643c-2654-481b-a7dc-683b9d4f5955"
FACTORY_URL = os.environ.get("FACTORY_URL", "https://shorts-factory.designssir.workers.dev")


def now_iso() -> str:
    return datetime.now(KST).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------- 자격증명
def _env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip().strip("'\"")
    except OSError:
        return {}
    return out


def cf_creds() -> tuple[str, str]:
    """(account_id, api_token) — 환경변수 우선, 없으면 work/.secrets/cloudflare.env."""
    acct = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if acct and token:
        return acct, token
    env = _env_file(WORKSPACE / "work" / ".secrets" / "cloudflare.env")
    return acct or env.get("CLOUDFLARE_ACCOUNT_ID", ""), token or env.get("CLOUDFLARE_API_TOKEN", "")


def factory_token() -> str:
    tok = os.environ.get("FACTORY_TOKEN", "").strip()
    if tok:
        return tok
    for p in (WORKSPACE / "work" / ".secrets" / "shorts-factory.token",
              Path("/workspace/work/.secrets/shorts-factory.token")):
        try:
            return p.read_text(encoding="utf-8").strip()
        except OSError:
            continue
    return ""


# ---------------------------------------------------------------- 수집
def d1_query(sql: str, params: list | None = None) -> list[dict]:
    acct, token = cf_creds()
    if not (acct and token):
        raise RuntimeError("cloudflare 자격증명 없음")
    url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{D1_ID}/query"
    body: dict = {"sql": sql}
    if params:
        body["params"] = params
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + token,
                                          "Content-Type": "application/json",
                                          "User-Agent": "Mozilla/5.0 shorts-studio catalog-sync"})
    with urllib.request.urlopen(req, timeout=60) as r:
        payload = json.loads(r.read() or b"{}")
    if not payload.get("success", True):
        raise RuntimeError(f"D1 오류 {str(payload.get('errors'))[:160]}")
    rows: list[dict] = []
    for block in payload.get("result") or []:
        rows.extend(block.get("results") or [])
    return rows


def fetch_catalog(ids: list[str] | None = None) -> list[dict]:
    """D1 카탈로그 — 사진이 붙은 상품(기본) 또는 지정 상품. 가격·리뷰수·CDN 사진을 함께."""
    where = "WHERE p.product_id IN (%s)" % ",".join("?" * len(ids)) if ids else "WHERE p.has_image=1"
    sql = f"""SELECT p.product_id AS id, p.name, p.price_krw, p.review_count, p.rating,
                     p.source_url,
                     (SELECT i.cdn_url FROM media_images i
                       WHERE i.product_id=p.product_id AND i.status='ok' LIMIT 1) AS image_url
              FROM media_products p {where}"""
    rows = d1_query(sql, list(ids or []))
    for r in rows:
        r["source"] = "d1:media_products"
        r["updated_at"] = now_iso()
    return rows


def fetch_jobs(limit: int = 60) -> list[dict]:
    """렌더 큐의 작업 — 상품ID·이름·사진 주소. 가격은 큐에 없다(비워 둔다)."""
    tok = factory_token()
    if not tok:
        return []
    req = urllib.request.Request(f"{FACTORY_URL}/api/jobs/next?n={int(limit)}",
                                 headers={"Authorization": "Bearer " + tok,
                                          "User-Agent": "Mozilla/5.0 shorts-studio catalog-sync"})
    with urllib.request.urlopen(req, timeout=30) as r:
        jobs = (json.loads(r.read() or b"{}").get("jobs") or [])
    out = []
    for j in jobs:
        if not j.get("product_id"):
            continue
        out.append(dict(id=str(j["product_id"]), name=j.get("product_name") or "",
                        image_url=j.get("image_url") or "", price_krw=None,
                        source="factory:jobs", updated_at=now_iso()))
    return out


# ---------------------------------------------------------------- 병합
def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, (int, float)) and v == 0)


def merge_row(old: dict | None, new: dict) -> dict:
    """새 값이 **실제로 있을 때만** 덮는다. 기존 가격·제휴 링크를 0/빈 값으로 지우지 않는다."""
    out = dict(old or {})
    for key, value in new.items():
        if key in ("source", "sources"):
            continue
        if _blank(value):
            out.setdefault(key, value)      # 빈 값은 '없을 때만' 채운다
            continue
        out[key] = value                     # 실제 값은 최신 워커 값으로 갱신
    srcs = set(out.get("sources") or [])
    if new.get("source"):
        srcs.add(str(new["source"]))
    out["sources"] = sorted(srcs)
    return out


def load_live() -> dict[str, dict]:
    try:
        data = json.loads(OUT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    rows = data.get("products") or []
    return {str(r.get("id") or r.get("product_id")): r for r in rows if r.get("id") or r.get("product_id")}


def save_live(rows: dict[str, dict], note: str = "") -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(schema="products_live@1", updated_at=now_iso(),
                   source="shorts-crawler D1(media_products/media_images) + shorts-factory /api/jobs/next",
                   count=len(rows), note=note,
                   products=sorted(rows.values(), key=lambda r: str(r.get("id"))))
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, OUT)
    return len(rows)


def ensure_product(pid: str, *, name: str = "", image_url: str = "", price=None,
                   url: str = "", source: str = "factory:job") -> dict:
    """잡 하나로 즉석 상품 레코드를 만든다 — 로컬·워커 어디에도 없을 때의 마지막 그물.

    가격을 모르면 비워 둔다(0원이라고 만들지 않는다). 이미 있는 값은 건드리지 않는다.
    """
    pid = str(pid or "").strip()
    if not pid:
        raise ValueError("product id 없음")
    rows = load_live()
    new = dict(id=pid, name=name or "", image_url=image_url or "", source=source,
               updated_at=now_iso())
    if price not in (None, "", 0, "0"):
        try:
            new["price_krw"] = int(float(price))
        except (TypeError, ValueError):
            pass
    if url:
        new["product_url"] = url
    elif any(rank in str(image_url) for rank in ("coupang",)):
        new["product_url"] = f"https://www.coupang.com/vp/products/{pid}"
    merged = merge_row(rows.get(pid), new)
    merged["id"] = pid
    rows[pid] = merged
    save_live(rows, note="ensure_product")
    return merged


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="워커 카탈로그 → data/products_live.json")
    ap.add_argument("--ids", default="", help="상품ID 쉼표 목록(기본: 사진 있는 전체)")
    ap.add_argument("--jobs", type=int, default=60, help="렌더 큐에서 이름·사진을 보충할 작업 수(0=끔)")
    ap.add_argument("--ensure", default="", help="이 상품ID 를 즉석 레코드로 보장")
    ap.add_argument("--name", default="")
    ap.add_argument("--image", default="")
    ap.add_argument("--url", default="")
    a = ap.parse_args(argv)

    if a.ensure:
        row = ensure_product(a.ensure, name=a.name, image_url=a.image, url=a.url)
        print(f"즉석 상품 등록 {a.ensure} · {row.get('name') or '(이름 없음)'} · "
              f"가격 {row.get('price_krw') or '(미확인)'} · {OUT}")
        return 0

    ids = [x.strip() for x in a.ids.split(",") if x.strip()]
    rows = load_live()
    before = len(rows)
    errors: list[str] = []
    added = updated = 0
    collected: list[dict] = []
    try:
        collected += fetch_catalog(ids or None)
    except Exception as exc:  # noqa: BLE001 — 실패는 이유만 남기고 계속
        errors.append(f"catalog:{type(exc).__name__}:{str(exc)[:120]}")
    if a.jobs:
        try:
            jobs = fetch_jobs(a.jobs)
            if ids:
                jobs = [j for j in jobs if j["id"] in set(ids)]
            collected += jobs
        except Exception as exc:  # noqa: BLE001
            errors.append(f"jobs:{type(exc).__name__}:{str(exc)[:120]}")

    for row in collected:
        pid = str(row.get("id") or "")
        if not pid:
            continue
        had = pid in rows
        rows[pid] = merge_row(rows.get(pid), row)
        rows[pid]["id"] = pid
        if had:
            updated += 1
        else:
            added += 1

    if not collected and not rows:
        print("카탈로그를 못 가져왔다 — " + (" · ".join(errors) or "원인 미상"))
        return 0
    total = save_live(rows, note=";".join(errors)[:300])
    print(f"카탈로그 동기화: 상품 {total}개 (신규 {added} · 갱신 {updated} · 이전 {before}) · {OUT}"
          + (f" · 실패 {len(errors)}건({errors[0]})" if errors else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
