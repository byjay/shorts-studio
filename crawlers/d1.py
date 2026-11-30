"""J-Hub D1 `links` 적재 — `/go/:slug` 라우터가 읽는 표에 맞춘 SQL·JSON을 만든다.

J-Hub(gisablog) `_worker.js`의 links 스키마:
    slug TEXT PRIMARY KEY, label, target_url, category, product, platform, note,
    active, created_at, updated_at
슬러그는 `^[a-z0-9][a-z0-9-]{1,40}$` 만 허용된다(한글 불가 → 해시 꼬리).

쓰는 방법 두 가지
1) SQL 파일: `npx wrangler d1 execute <DB> --file=... --remote`
2) API: 대시보드 링크 API(POST /api/dash/links)는 PIN이 필요하다 → DASH_PIN·DASH_URL 있을 때만.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from .models import Offer, now_iso, slugify

PREFIX = {"coupang": "cp", "oliveyoung": "oy", "aliexpress": "ae", "tripcom": "tr"}


def make_slug(offer: Offer, used: set[str] | None = None) -> str:
    used = used if used is not None else set()
    prefix = PREFIX.get(offer.network, offer.network[:2])
    base = slugify(offer.name, fallback=offer.network_product_id)
    slug = f"{prefix}-{base}"[:41].strip("-")
    if not slug[0].isalnum():
        slug = f"{prefix}-{slug}"[:41]
    candidate, n = slug, 2
    while candidate in used:
        tail = f"-{n}"
        candidate = slug[:41 - len(tail)].rstrip("-") + tail
        n += 1
    used.add(candidate)
    return candidate


def rows_from_offers(offers: list[Offer]) -> list[dict]:
    used: set[str] = set()
    now = now_iso()
    rows = []
    for offer in offers:
        if not offer.link:
            continue
        slug = make_slug(offer, used)
        rows.append({
            "slug": slug,
            "label": (offer.name or slug)[:80],
            "target_url": offer.link,
            "category": (offer.category or "")[:40],
            "product": (offer.name or "")[:60],
            "platform": offer.network,
            "note": (f"{offer.currency} {offer.price_native}" if offer.price_native is not None else "")[:200],
            "active": 1,
            "created_at": now,
            "updated_at": now,
            "network_product_id": offer.network_product_id,
            "price_krw": offer.price_krw,
            "commission_rate": offer.commission_rate,
        })
    return rows


def _sql_str(value) -> str:
    if value is None:
        return "NULL"
    return "'" + str(value).replace("'", "''") + "'"


def to_sql(rows: list[dict], *, table: str = "links") -> str:
    head = ("-- J-Hub D1 links 적재 (crawlers가 생성). 슬러그 충돌 시 갱신한다.\n"
            "-- 적용: npx wrangler d1 execute <DB_NAME> --file=이 파일 --remote\n")
    lines = [head, "BEGIN;"]
    for row in rows:
        lines.append(
            f"INSERT INTO {table}(slug,label,target_url,category,product,platform,note,active,"
            f"created_at,updated_at) VALUES("
            f"{_sql_str(row['slug'])},{_sql_str(row['label'])},{_sql_str(row['target_url'])},"
            f"{_sql_str(row['category'])},{_sql_str(row['product'])},{_sql_str(row['platform'])},"
            f"{_sql_str(row['note'])},1,{_sql_str(row['created_at'])},{_sql_str(row['updated_at'])}) "
            f"ON CONFLICT(slug) DO UPDATE SET label=excluded.label, target_url=excluded.target_url, "
            f"category=excluded.category, product=excluded.product, platform=excluded.platform, "
            f"note=excluded.note, active=1, updated_at=excluded.updated_at;"
        )
    lines.append("COMMIT;")
    return "\n".join(lines) + "\n"


def to_json(rows: list[dict]) -> dict:
    return {
        "schema": "jhub.links/1",
        "generated_at": now_iso(),
        "count": len(rows),
        "rows": rows,
        "how_to_apply": [
            "SQL: npx wrangler d1 execute <DB_NAME> --file=<이 파일>.sql --remote",
            "또는 대시보드 링크 탭에서 같은 slug/label/target_url로 등록(PIN 필요)",
        ],
    }


def push_api(rows: list[dict], base_url: str, pin: str, timeout: float = 20.0) -> dict:
    """J-Hub 대시보드 API로 등록(POST /api/dash/links, x-dash-pin). 실패는 그대로 알린다."""
    ok, failed = 0, []
    for row in rows:
        payload = {k: row[k] for k in ("slug", "label", "target_url", "category",
                                       "product", "platform", "note")}
        req = urllib.request.Request(
            base_url.rstrip("/") + "/api/dash/links",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("x-dash-pin", pin)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (사용자 지정 호스트)
                if 200 <= resp.status < 300:
                    ok += 1
                else:
                    failed.append({"slug": row["slug"], "status": resp.status})
        except urllib.error.HTTPError as exc:
            failed.append({"slug": row["slug"], "status": exc.code})
        except (urllib.error.URLError, TimeoutError) as exc:
            failed.append({"slug": row["slug"], "error": str(exc)})
    return {"ok": ok, "failed": failed}


def pin_from_env() -> tuple[str, str]:
    return os.environ.get("DASH_URL", "").strip(), os.environ.get("DASH_PIN", "").strip()


__all__ = ["make_slug", "rows_from_offers", "to_sql", "to_json", "push_api", "pin_from_env"]
