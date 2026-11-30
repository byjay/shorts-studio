"""어필리에이트 링크 → `go.codeb.app` 반영 — 무인 경로 두 가지.

D1 `links` 표가 정본이지만, 그 표에 쓰려면 `DASH_PIN`(대시보드 API)이나
`wrangler`+Cloudflare 토큰이 필요하다. 밤에 도는 파이프라인에는 그 키가 없을 수
있으므로, **키가 없으면 스냅샷 커밋 경로**로 내려간다:

  1) API 경로      `DASH_URL` + `DASH_PIN` → POST /api/dash/links (즉시 반영)
  2) 스냅샷 경로   `repos/gisablog/blog/dash/data/snapshot.json` 의 `links` 에 병합
                   → 커밋·푸시하면 Worker 가 `/go/:slug` 에서 스냅샷을 읽는다
                   (D1 에 같은 슬러그가 있으면 D1 이 이긴다 — 기존 동작)

두 경로 모두 **없는 값을 만들지 않는다**. 목적지가 '쿠팡 검색'인 링크는
`target_type=search`, `target_note` 에 그 사실을 적는다(제휴 링크로 위장하지 않는다).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
WORKSPACE = Path(__file__).resolve().parents[3]
GISABLOG = Path(os.environ.get("GISABLOG_DIR") or (WORKSPACE / "repos" / "gisablog"))
SNAPSHOT = GISABLOG / "blog" / "dash" / "data" / "snapshot.json"


def now_iso() -> str:
    return datetime.now(KST).replace(microsecond=0).isoformat()


def snapshot_row(row: dict) -> dict:
    """파이프라인 링크 행 → J-Hub 스냅샷 링크 행(기존 스키마에 맞춘다)."""
    note = str(row.get("note") or "")
    return {
        "slug": row["slug"],
        "label": str(row.get("label") or row.get("product") or row["slug"])[:80],
        "category": str(row.get("category") or "")[:40],
        "category_name": str(row.get("category") or "")[:40],
        "product": str(row.get("product") or row.get("label") or "")[:60],
        "platform": str(row.get("platform") or "coupang"),
        "target_url": row["target_url"],
        "target_type": str(row.get("target_type") or "search"),
        "target_note": ("쿠팡 검색 목적지 — 파트너스 링크 발급 전 정직 표기"
                        if str(row.get("target_url", "")).startswith("https://www.coupang.com/")
                        else ""),
        "evidence_grade": "C",
        "commission_rate_pct": None,
        "note": note[:200],
        "channels": ["yt", "ig", "nv"],
        "source": "autopilot_pipeline",
        "updated_at": now_iso(),
    }


def merge_snapshot(rows: list[dict], path: Path | str | None = None, *,
                   dry: bool = False) -> dict:
    """스냅샷 링크 목록에 병합한다(같은 슬러그는 갱신, 나머지는 그대로 둔다)."""
    path = Path(path or SNAPSHOT)
    out = dict(method="snapshot", path=str(path), exists=path.exists(),
               added=0, updated=0, unchanged=0, error="")
    if not path.exists():
        out["error"] = f"스냅샷이 없다: {path}"
        return out
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"스냅샷을 읽지 못했다: {type(exc).__name__}"
        return out
    links = data.get("links")
    if not isinstance(links, list):
        out["error"] = "snapshot.json 에 links 배열이 없다"
        return out
    index = {str(l.get("slug") or ""): l for l in links if isinstance(l, dict)}
    for row in rows:
        new = snapshot_row(row)
        old = index.get(new["slug"])
        if old is None:
            links.append(new)
            index[new["slug"]] = new
            out["added"] += 1
            continue
        changed = {k: v for k, v in new.items() if old.get(k) != v and v not in ("", None)}
        if not changed:
            out["unchanged"] += 1
            continue
        changed["updated_at"] = now_iso()
        old.update(changed)
        out["updated"] += 1
    if not dry and (out["added"] or out["updated"]):
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
        out["written"] = True
    out["applied"] = out["added"] + out["updated"]
    out["requires_deploy"] = True
    out["note"] = ("gisablog 커밋·푸시 후 Pages 배포가 끝나면 /go/<slug> 가 열린다"
                   if out["applied"] else "바뀐 링크 없음")
    return out


def push_api(rows: list[dict], base: str, pin: str) -> dict:
    from crawlers.d1 import push_api as _push   # 기존 구현 재사용(URL·PIN 규약 동일)

    return _push(rows, base, pin)


def apply(rows: list[dict], *, dry: bool = False, path: Path | str | None = None,
          base: str = "", pin: str = "") -> dict:
    """D1 API 가 있으면 API, 없으면 스냅샷 병합. 어느 쪽인지 결과에 남긴다."""
    base = base or os.environ.get("DASH_URL", "")
    pin = pin or os.environ.get("DASH_PIN", "")
    if base and pin and not dry:
        try:
            result = push_api(rows, base, pin)
            return dict(method="api", applied=int(result.get("ok") or 0),
                        failed=int(result.get("failed") or 0),
                        evidence=f"POST {base.rstrip('/')}/api/dash/links",
                        requires_deploy=False, note="D1 즉시 반영", raw=result)
        except Exception as exc:  # noqa: BLE001 — API 실패는 스냅샷 경로로 내려간다
            fallback = merge_snapshot(rows, path, dry=dry)
            fallback.update(method="snapshot", api_error=f"{type(exc).__name__}: {exc}"[:200])
            return fallback
    return merge_snapshot(rows, path, dry=dry)
