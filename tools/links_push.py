#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""🔗 go.codeb.app 링크를 D1(HUB_DB `links`)에 바로 넣는다.

왜 (2026-12-02 존 님 "쇼핑 링크 왜 안 해?")
  공장이 만든 영상의 설명·고정댓글 CTA 는 `https://go.codeb.app/<slug>` 를 가리키는데,
  그 슬러그가 D1 `links` 에 없어서 **404** 였다(실측: `go.codeb.app/cp-4286076-1-47l-4-1bec60` → 404,
  `go.codeb.app/v3-clean-drop` → 302). `publish/links_sync.py` 는 DASH_PIN 이 없으면 J-Hub
  스냅샷에만 병합하고 "커밋·푸시 후 배포"를 기다리는데, 무인 파이프라인에는 그 배포가 없다.
  여기서는 Cloudflare REST API 로 D1 에 **직접** 쓴다(배포 대기 없음).

사용
    CLOUDFLARE_API_TOKEN=... python3 tools/links_push.py rows.json
    # 또는 factory_auto.register_links() 가 자동 호출

정직 규칙
  - 제휴 링크가 없으면 상품 페이지로 연결하고 note 에 그 사실을 적는다(제휴로 위장하지 않는다).
  - 없는 URL 은 만들지 않는다. 빈 target_url 은 건너뛰고 그 건수를 보고한다.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
ACCT_KEYS = ("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN")
HUB_DB = os.environ.get("HUB_DB_ID") or "4b14eaa6-25cf-4604-859b-93215548b3bc"
SECRET = Path("/workspace/work/.secrets/cloudflare.env")


def creds() -> tuple[str, str]:
    acct, token = os.environ.get("CLOUDFLARE_ACCOUNT_ID", ""), os.environ.get("CLOUDFLARE_API_TOKEN", "")
    if acct and token:
        return acct, token
    if SECRET.exists():
        for line in SECRET.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("CLOUDFLARE_ACCOUNT_ID=") and not acct:
                acct = line.split("=", 1)[1].strip()
            elif line.startswith("CLOUDFLARE_API_TOKEN=") and not token:
                token = line.split("=", 1)[1].strip()
    return acct, token


def d1(acct: str, token: str, sql: str, params: list | None = None) -> dict:
    body = json.dumps({"sql": sql, "params": params or []}).encode()
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{acct}/d1/database/{HUB_DB}/query",
        data=body, method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def push(rows: list[dict]) -> dict:
    acct, token = creds()
    if not (acct and token):
        return dict(method="none", applied=0, failed=len(rows),
                    note="Cloudflare 자격증명 없음 — go.codeb.app 등록 건너뜀")
    now = datetime.now(KST).replace(microsecond=0).isoformat()
    applied, failed, notes = 0, 0, []
    for row in rows:
        slug, target = str(row.get("slug") or "").strip(), str(row.get("target_url") or "").strip()
        if not slug or not target.startswith("http"):
            failed += 1
            continue
        kind = "affiliate" if "link.coupang.com" in target else "product"
        sql = ("INSERT INTO links (slug,label,target_url,category,product,platform,note,active,created_at,updated_at)"
               " VALUES (?,?,?,?,?,?,?,1,?,?)"
               " ON CONFLICT(slug) DO UPDATE SET label=excluded.label, target_url=excluded.target_url,"
               " category=excluded.category, product=excluded.product, platform=excluded.platform,"
               " note=excluded.note, updated_at=excluded.updated_at")
        try:
            out = d1(acct, token, sql, [
                slug, str(row.get("label") or row.get("product") or slug)[:80], target,
                str(row.get("category") or "")[:40], str(row.get("product") or "")[:60],
                str(row.get("platform") or "coupang"),
                (f"[{kind}] " + str(row.get("note") or ""))[:200], now, now])
            if out.get("success"):
                applied += 1
            else:
                failed += 1
                notes.append(str(out.get("errors"))[:120])
        except Exception as exc:  # noqa: BLE001
            failed += 1
            notes.append(f"{type(exc).__name__}")
    return dict(method="d1", applied=applied, failed=failed,
                evidence="POST d1/{hub}/query HUB_DB links", note=" · ".join(notes[:3]) or "즉시 반영")


def main(argv=None) -> int:
    argv = argv or sys.argv[1:]
    if not argv:
        print("rows.json 경로가 필요하다", file=sys.stderr)
        return 2
    rows = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    out = push(rows if isinstance(rows, list) else rows.get("rows") or [])
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["applied"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
