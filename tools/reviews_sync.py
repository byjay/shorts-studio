#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""🩺 리뷰 동기화 — 크롤러(R2/D1)에 쌓인 **실구매 리뷰 원문**을 상품 DB 옆 캐시로 가져온다.

왜 필요한가 (2026-12-02 존 님 지적 "리뷰 내용도 없어")
  크롤러는 리뷰를 D1(`media_reviews`)·R2 에 쌓고 있었지만(57건), 렌더러가 읽는 상품 DB
  (`data/products_*.json`)에는 리뷰 칸이 없었다. 그래서 대본 엔진이 `review_basis=info` 로
  내려앉아 "리뷰에서"라는 말을 못 하고, 리뷰 인용 장면도 안 나왔다.
  이 스크립트가 원문을 받아 `data/reviews_cache.json` 에 넣으면 `factory_auto.load_products()`
  가 상품에 `reviews` 를 붙이고, 엔진이 `review_basis=reviews` 로 올라간다.

사용
    FACTORY_TOKEN은 필요 없다(크롤러 토큰).
    CRAWLER_TOKEN=$(cat /workspace/work/.secrets/shorts-crawler.token) \
      python3 tools/reviews_sync.py
    python3 tools/reviews_sync.py --file reviews.json     # 이미 받아 둔 응답으로 갱신

정직 규칙
  - 받은 원문만 넣는다. 비어 있으면 기존 캐시를 지우지 않고 그대로 둔다(있던 리뷰를 잃지 않게).
  - 리뷰를 지어내지 않는다. 상품당 최대 12건, 400자까지만 쓴다.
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
CACHE = Path(os.environ.get("FACTORY_REVIEWS_CACHE") or (REPO / "data" / "reviews_cache.json"))
BASE = os.environ.get("CRAWLER_URL", "https://shorts-crawler.designssir.workers.dev")
TOKEN = os.environ.get("CRAWLER_TOKEN", "")
KST = timezone(timedelta(hours=9))


def fetch(ids: list[str] | None = None) -> dict:
    q = ("?ids=" + ",".join(ids)) if ids else ""
    req = urllib.request.Request(BASE + "/api/reviews" + q)
    req.add_header("Authorization", "Bearer " + TOKEN)
    req.add_header("User-Agent", "Mozilla/5.0 shorts-studio reviews-sync")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def normalize(by_product: dict) -> dict:
    out: dict[str, list[str]] = {}
    for pid, rows in (by_product or {}).items():
        texts = []
        for row in rows or []:
            # 크롤러는 {text,rating,created_at} 을 주고, 캐시는 이미 문자열 목록이다.
            text = str((row.get("text") if isinstance(row, dict) else row) or "").strip().replace("\n", " ")
            if len(text) >= 12 and text not in texts:
                texts.append(text[:400])
        if texts:
            out[str(pid)] = texts[:12]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="", help="이미 받아 둔 /api/reviews 응답 JSON")
    ap.add_argument("--ids", default="", help="상품ID 쉼표 목록(기본: 전체)")
    a = ap.parse_args(argv)
    if a.file:
        payload = json.loads(Path(a.file).read_text(encoding="utf-8"))
    else:
        if not TOKEN:
            print("CRAWLER_TOKEN 이 필요하다 (work/.secrets/shorts-crawler.token)", file=sys.stderr)
            return 2
        payload = fetch([x for x in a.ids.split(",") if x.strip()] or None)
    if not payload.get("ok"):
        print("크롤러 응답 실패:", json.dumps(payload, ensure_ascii=False)[:300], file=sys.stderr)
        return 1
    fresh = normalize(payload.get("by_product") or {})
    if not fresh:
        print("받은 리뷰가 없다 — 기존 캐시를 그대로 둔다(빈 값으로 덮지 않는다)")
        return 1
    old = {}
    if CACHE.exists():
        try:
            old = (json.loads(CACHE.read_text(encoding="utf-8")) or {}).get("by_product") or {}
        except ValueError:
            old = {}
    merged = {k: v for k, v in normalize(old).items()}
    merged.update(fresh)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps({
        "schema": "reviews_cache@1",
        "updated_at": datetime.now(KST).replace(microsecond=0).isoformat(),
        "source": BASE + "/api/reviews",
        "reviews": payload.get("count"),
        "products": len(merged),
        "by_product": merged,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"리뷰 캐시 갱신: 상품 {len(merged)}개 · {CACHE} (신규/갱신 {len(fresh)}개 상품, "
          f"총 {sum(len(v) for v in merged.values())}건)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
