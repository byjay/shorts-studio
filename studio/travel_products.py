"""여행 노선에 맞는 쿠팡 여행 준비물 매칭 + 설명란·고정댓글 문안.

원칙
- **없는 링크를 만들지 않는다.** 파트너스 링크는 호출자가 발급해 `link=` 로 넘긴다.
  넘기지 않으면 링크 없이 문안만 만든다(검색 URL 은 내부 메타로만 남긴다).
- 대가성 문구는 `publish.affiliate.ensure_description` 이 보장한다(중복 삽입 없음).
- 상품은 노선 성격(국내선·단거리·장거리·해변·겨울)에 맞춰 3~4개만 고른다. 많이 넣으면 광고로 읽힌다.

    from studio import travel_products as TP
    items = TP.recommend("busan", "jeju", 299, "domestic")
    desc  = TP.description_block(ep, items, link="https://go.codeb.app/travel-busan-jeju")
"""
from __future__ import annotations

import urllib.parse
from datetime import datetime, timedelta, timezone

from studio import travel_data as TD

KST = timezone(timedelta(hours=9))
DISCLOSURE = "이 영상은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."

#: tag → 상품. `why` 는 자막/설명에 그대로 쓰는 한 줄 이유다.
CATALOG: dict[str, dict] = {
    "carry_on": {"name": "기내용 캐리어 20인치", "why": "국내선도 기내 반입으로 수하물 찾는 시간을 아낍니다",
                 "search": "기내용 캐리어 20인치"},
    "neck_pillow": {"name": "메모리폼 목베개", "why": "단거리도 창가에서 자면 목이 남습니다",
                    "search": "메모리폼 목베개 여행"},
    "power_bank": {"name": "20000mAh 보조배터리", "why": "하루 종일 찍는 여행 영상엔 대용량이 필수입니다",
                   "search": "보조배터리 20000mAh"},
    "adapter": {"name": "해외 멀티 어댑터", "why": "나라마다 콘센트가 달라 하나로 묶어 두면 편합니다",
                "search": "해외 멀티 어댑터"},
    "noise_canceling": {"name": "노이즈캔슬링 이어폰", "why": "장거리 기내 소음을 줄여 줍니다",
                        "search": "노이즈캔슬링 이어폰"},
    "compression_bag": {"name": "압축 파우치 세트", "why": "캐리어 부피를 절반으로 줄입니다",
                        "search": "여행 압축 파우치"},
    "dry_bag": {"name": "방수 드라이백", "why": "해변에서 젖은 수영복과 장비를 따로 담습니다",
                "search": "방수 드라이백"},
    "sunscreen": {"name": "선크림 SPF50+", "why": "해안도로 드라이브엔 자외선이 생각보다 강합니다",
                  "search": "선크림 SPF50"},
    "resort_dress": {"name": "리조트 원피스", "why": "리조트에서 저녁 약속엔 한 벌이면 충분합니다",
                     "search": "리조트 원피스"},
    "hand_warmer": {"name": "핫팩 30매", "why": "영하의 아침 야외 촬영에 손이 먼저 굳습니다",
                    "search": "핫팩 대용량"},
    "travel_umbrella": {"name": "초경량 접이식 우산", "why": "섬 지역은 소나기가 잦습니다",
                        "search": "초경량 접이식 우산"},
    "action_cam": {"name": "액션캠 마운트 세트", "why": "해안도로 드라이브를 흔들림 없이 담습니다",
                   "search": "액션캠 마운트"},
}

#: 노선 성격별 기본 태그(앞에서부터 우선)
PROFILE_TAGS: dict[str, list[str]] = {
    "domestic": ["carry_on", "neck_pillow", "power_bank"],
    "asia_short": ["adapter", "carry_on", "neck_pillow", "compression_bag"],
    "longhaul": ["adapter", "noise_canceling", "neck_pillow", "compression_bag", "power_bank"],
    "beach": ["dry_bag", "sunscreen", "carry_on", "resort_dress"],
    "winter": ["hand_warmer", "neck_pillow", "compression_bag"],
}

_TAG_EXTRA = {
    "jeju": ["travel_umbrella"],
    "okinawa": ["sunscreen"],
    "bali": ["dry_bag"],
    "hawaii": ["action_cam"],
}


def _city_tags(key: str) -> set[str]:
    return set((TD.city(key) or {}).get("tags") or [])


def recommend(a_key: str, b_key: str, distance_km: float, profile: str = "") -> list[dict]:
    """노선 성격 → 준비물 3~4개. 같은 노선은 항상 같은 결과(결정적)."""
    prof = profile if profile in PROFILE_TAGS else (
        "domestic" if distance_km < 500 and TD.city(a_key).get("country") == TD.city(b_key).get("country")
        else "beach" if ({"beach", "island"} & (_city_tags(a_key) | _city_tags(b_key)))
        else "longhaul" if distance_km >= 2500 else "asia_short")
    tags = list(PROFILE_TAGS[prof])
    for key in (a_key, b_key):
        for extra in _TAG_EXTRA.get(key, []):
            if extra not in tags:
                tags.append(extra)
    n = 4 if distance_km >= 2500 else 3
    picked = []
    for i, tag in enumerate(tags):
        item = CATALOG.get(tag)
        if not item:
            continue
        picked.append({"tag": tag, "name": item["name"], "why": item["why"],
                       "search_url": coupang_search_url(item["search"]),
                       "note": "여행 준비물"})
        if len(picked) >= n:
            break
    if not picked:                                     # 카탈로그가 비어도 문안은 만든다
        return []
    return picked


def coupang_search_url(query: str) -> str:
    """쿠팡 검색 목적지(파트너스 링크 아님) — 링크 동기화 행의 target_url 로만 쓴다."""
    return "https://www.coupang.com/np/search?q=" + urllib.parse.quote(query)


def link_rows(ep: dict, items: list[dict]) -> list[dict]:
    """`publish.links_sync` 에 넘길 링크 행 — 검색 목적지임을 정직하게 표기한다."""
    meta = ep.get("meta") or {}
    slug = f"travel-{meta.get('from', 'a')}-{meta.get('to', 'b')}"
    return [{
        "slug": slug, "label": f"{ep.get('route_label', '')} 여행 준비물",
        "category": "travel", "product": items[0]["name"] if items else "여행 준비물",
        "platform": "coupang", "target_url": items[0]["search_url"] if items else "",
        "target_type": "search", "note": "쿠팡 검색 목적지 — 파트너스 링크 발급 전 정직 표기",
    }]


def _bullets(items: list[dict]) -> str:
    return "\n".join(f"· {it['name']} — {it['why']}" for it in items)


def _chapters(ep: dict) -> str:
    out, t = [], 0.0
    for sc in ep.get("scenes", []):
        dur = float(sc.get("min_s") or 0)
        ch = sc.get("chapter") or sc.get("onscreen") or ""
        if ch:
            m, s = divmod(int(t), 60)
            out.append(f"{m:02d}:{s:02d} {ch}")
        t += dur
    return "\n".join(out)


def description_block(ep: dict, items: list[dict], link: str = "") -> str:
    """유튜브 설명란 — 대가성 문구·노선 요약·준비물·챕터·링크."""
    meta = ep.get("meta") or {}
    head = f"{meta.get('from_name', '')}에서 {meta.get('to_name', '')}까지, {round(float(meta.get('distance_km') or 0))} km."
    body = [head, "", "이번 여행에 챙긴 준비물", _bullets(items) if items else "· (준비물 목록 없음)"]
    chap = _chapters(ep)
    if chap:
        body += ["", "구간", chap]
    body += ["", f"영상: 항공 위성 이미지 © Esri, Maxar"]
    text = "\n".join(body).strip()
    try:
        from publish.affiliate import ensure_description

        return ensure_description(text, link, disclosure=DISCLOSURE)
    except Exception:                      # publish 패키지가 없는 환경(테스트)
        parts = [DISCLOSURE, text] + ([f"▶ 상품 링크: {link}"] if link else [])
        return "\n\n".join(p for p in parts if p)


def pinned_comment(ep: dict, items: list[dict], link: str = "") -> str:
    """고정댓글 — 쇼츠 피드에서는 설명란이 접히므로 여기가 본선이다."""
    meta = ep.get("meta") or {}
    lines = [f"{meta.get('from_name', '')} → {meta.get('to_name', '')} · {round(float(meta.get('distance_km') or 0))} km"]
    if link:
        lines.append(f"▶ 여행 준비물 링크: {link}")
    for it in items[:4]:
        lines.append(f"· {it['name']}")
    lines += ["", DISCLOSURE]
    return "\n".join(lines)[:10000]


def metadata(ep: dict, items: list[dict], link: str = "") -> dict:
    """업로드 도구가 쓰는 한 묶음(설명·고정댓글·링크행·태그)."""
    meta = ep.get("meta") or {}
    tags = ["여행", "항공촬영", meta.get("from_name", ""), meta.get("to_name", ""),
            "드론", "여행준비물", "쿠팡파트너스"]
    return {
        "title": ep.get("title", ""),
        "description": description_block(ep, items, link),
        "pinned_comment": pinned_comment(ep, items, link),
        "link_rows": link_rows(ep, items),
        "tags": [t for t in dict.fromkeys(tags) if t],
        "generated": datetime.now(KST).replace(microsecond=0).isoformat(),
    }
