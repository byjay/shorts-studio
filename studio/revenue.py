"""Revenue layer: turn a render into a funnel, and gate it before it ships.

The benchmark against the Play top 10 ended with one uncomfortable fact: those
apps monetise the *editor* (CapCut Pro $9.99/mo, VLLO $6.49, KineMaster $8.99,
HeyGen $29, Pollo credits). Shorts Studio does not sell an editor — it sells
finished Shorts — so its money has to come from the thing the editor apps cannot
give away: a verified script → video → publish loop that costs $0 to run.

This module makes the funnel explicit and testable, per Short:

    hook (0-2 s) → retention beat (2-12 s) → proof → CTA end-card (last 20 %)

It also writes the offer ladder and the KPI targets so every episode is judged
on retention and conversion, not just on ffmpeg passing QA. No network, no API.
"""
from __future__ import annotations

import json

# What "good" looks like on a 15-25 s vertical Short, from published platform
# guidance rather than our own vanity metrics.
KPI_TARGETS = {
    "hold_3s": 0.70,        # share still watching at 3 s (hook works)
    "avg_view_ratio": 1.10,  # average views per viewer (loop/replay)
    "completion": 0.35,     # watched to the end
    "cta_ctr": 0.015,       # link taps / views
    "follow_rate": 0.004,   # follows / views
    "cost_per_short_usd": 0.0,  # the $0 rule: free tiers only
}

# Offer ladder: nothing here charges a card; each rung is a different asset.
OFFER_LADDER = [
    dict(rung=0, name="무료 미끼", asset="기출 1회차 + 쇼츠 1편", goal="저장·팔로우",
         price_usd=0.0),
    dict(rung=1, name="리드 확보", asset="10편 묶음 · 이메일/알림 구독", goal="구독 전환",
         price_usd=0.0),
    dict(rung=2, name="구독", asset="주 5편 자동 제작(대행)", goal="월 구독",
         price_usd=29.0),
    dict(rung=3, name="템플릿 팩", asset="프리셋·전환·훅 팩 (1회 결제)", goal="일회 구매",
         price_usd=19.0),
]

# Zero-cost distribution: each channel's one job, in order of effort.
CHANNELS = [
    dict(name="youtube_shorts", job="검색 유입 · 롱테일", cost="free"),
    dict(name="instagram_reels", job="도달 · 저장", cost="free"),
    dict(name="tiktok", job="바이럴 확산", cost="free"),
    dict(name="naver_blog", job="검색 자산 · CTA 링크", cost="free"),
]


def funnel_blocks(total_s: float, hook_s: float = 2.0) -> list[dict]:
    """Time-boxed structure the editor enforces: hook, value, proof, CTA."""
    total_s = max(6.0, float(total_s))
    cta = max(2.5, total_s * 0.2)
    value_end = max(hook_s + 3.0, total_s - cta - 2.0)
    return [
        dict(stage="hook", start=0.0, end=min(hook_s, total_s), goal="3초 이탈 막기",
             rule="첫 문장에 숫자·반전·질문 중 하나"),
        dict(stage="value", start=hook_s, end=value_end, goal="끝까지 보게 만들기",
             rule="2.5초마다 화면 전환, 자막은 음성과 동기"),
        dict(stage="proof", start=value_end, end=max(value_end, total_s - cta),
             goal="믿게 만들기", rule="검증된 사실 1개 이상(클레임 ID)"),
        dict(stage="cta", start=max(0.0, total_s - cta), end=total_s,
             goal="행동 유도", rule="CTA 1개만, 첫 3초 안에 약속한 것과 동일"),
    ]


def audit(short: dict, claims: list[dict] | None = None,
          banned: list[str] | None = None) -> dict:
    """Gate a Short for funnel correctness before it is published."""
    issues: list[str] = []
    hook = str(short.get("hook") or "").strip()
    cta = str(short.get("cta") or "").strip()
    scenes = short.get("scenes") or []
    duration = float(short.get("duration_s") or 0) or sum(
        max(1.15, len(str(s.get("line") or "")) / 7.0) for s in scenes)

    if not hook:
        issues.append("훅 없음")
    elif len(hook.replace(" ", "")) > 30:
        issues.append(f"훅이 김({len(hook)}자)")
    if not cta:
        issues.append("CTA 없음")
    if cta and cta in hook:
        issues.append("CTA가 훅과 동일(약속 반복)")
    if duration and duration < 8:
        issues.append("8초 미만: 리텐션 측정 불가")
    if len(scenes) < 4:
        issues.append("장면 4개 미만: 2.5초 컷 리듬 불가")
    if scenes and not (scenes[-1].get("line") or "").strip() and not (scenes[-1].get("onscreen") or "").strip():
        issues.append("마지막 장면에 CTA 문구 없음")
    if claims is not None:
        ids = set(str(c.get("id")) for c in claims if str(c.get("status", "")).lower() == "ok")
        used = [str(x) for x in (short.get("claim_ids") or [])]
        if used and not (set(used) & ids):
            issues.append("검증된 클레임 ID 미사용")
    for b in (banned or []):
        if b and (b in hook or b in cta or any(b in str(s.get("onscreen") or "") for s in scenes)):
            issues.append(f"금지 표현: {b}")
    return {"ok": not issues, "issues": issues, "duration_s": round(duration, 1)}


def plan(short: dict, platform: str = "universal") -> dict:
    """The whole money path for one episode, in one JSON object."""
    duration = float(short.get("duration_s") or 15.2)
    blocks = funnel_blocks(duration)
    cta = str(short.get("cta") or "").strip()
    return {
        "short_id": short.get("id"),
        "platform_ui": platform,
        "duration_s": duration,
        "funnel": blocks,
        "hook": short.get("hook"),
        "cta": cta,
        "cta_at_s": round(blocks[-1]["start"], 2),
        "claims": short.get("claim_ids") or [],
        "kpi_targets": KPI_TARGETS,
        "offer_ladder": OFFER_LADDER,
        "channels": CHANNELS,
        "zero_cost": True,
        "gate": audit(short),
    }


def write_plans(shorts: list[dict], path: str, platform: str = "universal") -> dict:
    plans = [plan(s, platform) for s in shorts]
    bad = [p for p in plans if not p["gate"]["ok"]]
    doc = {"platform": platform, "count": len(plans), "blocked": len(bad),
           "kpi_targets": KPI_TARGETS, "plans": plans}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return doc
