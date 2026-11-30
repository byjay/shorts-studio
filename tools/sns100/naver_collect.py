#!/usr/bin/env python3
"""네이버 VIEW 검색 상위 노출 글 수집기 (2026-11-30).

- 입력: 키워드 목록
- 출력: work/sns100/raw/naver_<kw>.html + naver_blog.json
- 기록: 노출 순위, 블로그명, 제목, 날짜, 본문 미리보기, 실제 URL
값은 네이버가 서버렌더한 HTML에서만 뽑는다(추정 없음).
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
ROOT = Path(__file__).parent
RAW = ROOT / "raw"

KEYWORDS = [
    "자취 꿀템", "자취 살림", "쿠팡 꿀템 추천", "가전 추천", "원룸 살림",
    "전기기사 실기", "자격증 공부법", "공부 자극", "미니멀 살림", "주방 살림",
    "쿠팡 파트너스", "냉장고 정리", "싱크대 정리", "건조기 추천", "공기청정기 추천",
    "전기기사 필기", "전기산업기사", "자격증 합격 후기", "다이소 꿀템", "살림 템 추천",
]
POST_RE = re.compile(
    r"^https://(?:blog\.naver\.com/([A-Za-z0-9_\-]+)/|([a-z0-9\-]+)\.tistory\.com/|cafe\.naver\.com/([A-Za-z0-9_\-]+)/)(\d+)")


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", "ignore")


def parse(html: str, keyword: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    # 결과 컨테이너: data-meta-area="urB_boR" 하위에서 순서대로 등장
    rows: list[dict] = []
    seen: set[str] = set()
    for area in soup.select('[data-meta-area="urB_boR"]'):
        title_a = None
        for a in area.find_all("a", href=True):
            if not POST_RE.match(a["href"]):
                continue
            if a.find("span", class_=lambda c: c and "uY_CjAKfbvMaqxUO" in c):
                title_a = a
                break
        if not title_a:
            continue
        url = title_a["href"].split("?")[0]
        if url in seen:
            continue
        seen.add(url)
        m = POST_RE.match(url)
        blog = m.group(1) or m.group(2) or ("cafe:" + (m.group(3) or ""))
        title = title_a.get_text(" ", strip=True).replace("새 창 열림", "").strip()
        # 블로그명: 프로필 영역 첫 a 텍스트
        bname = ""
        prof = area.select_one('[data-nlog-area="urB_boR.b.profile"] span.sds-comps-text')
        if prof:
            bname = prof.get_text(" ", strip=True)
        date = ""
        for sp in area.select("a span.sds-comps-text"):
            t = sp.get_text(strip=True)
            if re.search(r"(\d{4}\.\d{2}\.\d{2}\.|\d+일 전|\d+주 전|\d+시간 전|어제|방금)", t):
                date = t
                break
        body = ""
        for sp in area.select("span.sds-comps-text-ellipsis-2"):
            t = sp.get_text(" ", strip=True)
            if t and t != title:
                body = t
                break
        rows.append(dict(keyword=keyword, rank=len(rows) + 1, url=url, blog=blog,
                         blog_name=bname, title=title, date=date, snippet=body[:200]))
    return rows


def main() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    out = []
    for kw in KEYWORDS:
        q = urllib.parse.quote(kw)
        url = f"https://search.naver.com/search.naver?where=view&query={q}&sort=sim"
        try:
            html = fetch(url)
        except Exception as e:  # noqa: BLE001
            print(f"[fail] {kw}: {e}", file=sys.stderr)
            continue
        (RAW / f"naver_{kw.replace(' ', '_')}.html").write_text(html, encoding="utf-8")
        rows = parse(html, kw)
        print(f"{kw}: {len(rows)} posts")
        out.extend(rows)
        time.sleep(1.2)
    (ROOT / "naver_blog.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"total {len(out)}")


if __name__ == "__main__":
    main()
