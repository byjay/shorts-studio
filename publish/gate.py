"""발행 전 게이트 — '올리기 전에 걸러야 하는 것'을 코드로 고정한다.

이 프로젝트의 기존 규칙(affiliate_ops)과 같은 선:
- 제휴 링크가 있으면 첫 줄에 대가성 문구가 있어야 한다.
- 가격을 쓰면 '기준일'을 함께 쓴다.
- go_slug는 형식이 맞아야 하고, 실발행에서는 실제로 열리는지 확인한다.

막는 것(blocker)과 경고(warning)를 나눈다. 경고만 있으면 올릴 수 있다.
"""
from __future__ import annotations

import re

DISCLOSURE_MARKERS = (
    "제공받습니다", "수수료를 받", "수수료를 제공", "제휴", "파트너스 활동",
)
PRICE_PATTERN = re.compile(r"\d[\d,]*\s*원")
DATE_MARKER = re.compile(r"(\d{4}[-.]\s?\d{1,2}[-.]\s?\d{1,2}|\d{1,2}월\s?\d{1,2}일)\s*(기준|확인)")
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")

LIMITS = {
    "youtube": {"title": 100, "caption": 5000},
    "youtube_studio": {"title": 100, "caption": 5000},
    "threads": {"caption": 500},
    "threads_web": {"caption": 500},
    "instagram": {"caption": 2200},
    "instagram_web": {"caption": 2200},
    "naver_clip": {"caption": 3000},
    "naver_blog": {"caption": 100000},
    "tistory": {"title": 150, "caption": 100000},
}


def _is_affiliate_link(link: str, slug: str) -> bool:
    if "/go/" in link or slug:
        return True
    return any(host in link for host in ("link.coupang.com", "s.click.aliexpress.com",
                                         "partners.agoda.com", "trip.com", "oliveyoung",
                                         "go.codeb.app", "codeb.app"))


def hoist_disclosure(job) -> list[str]:
    """대가성 문구 줄을 맨 위로 올린다(문장은 그대로, 순서만 바꾼다)."""

    def move(text: str) -> tuple[str, bool]:
        lines = text.splitlines()
        for index, line in enumerate(lines):
            if any(marker in line for marker in DISCLOSURE_MARKERS):
                if index == 0:
                    return text, False
                rest = lines[:index] + lines[index + 1:]
                return "\n".join([line, *rest]).strip(), True
        return text, False

    moved: list[str] = []
    new_base, changed = move(job.caption)
    if changed:
        job.caption = new_base
        moved.append("caption")
    for channel, text in list(job.caption_by_channel.items()):
        if not text:
            continue
        new_text, changed = move(text)
        if changed:
            job.caption_by_channel[channel] = new_text
            moved.append(channel)
    return moved


def check(job, *, allow_no_disclosure: bool = False) -> dict:
    blockers: list[str] = []
    warnings: list[str] = []

    if not job.video:
        blockers.append("영상 파일이 없다(--video 또는 매니페스트의 video).")
    if not job.caption and not job.caption_by_channel:
        blockers.append("캡션이 비었다(--caption-file).")

    link = job.link
    if job.go_slug and not SLUG_PATTERN.match(job.go_slug):
        blockers.append(f"go_slug 형식이 D1 규칙과 다르다: {job.go_slug!r} "
                        "(영문 소문자·숫자·하이픈 2~41자)")

    affiliate = _is_affiliate_link(link, job.go_slug)
    if affiliate:
        for channel in job.channels or list(LIMITS):
            text = job.caption_for(channel)
            if not text:
                continue
            head = "\n".join(text.splitlines()[:3])
            if any(marker in text for marker in DISCLOSURE_MARKERS):
                if not any(marker in head for marker in DISCLOSURE_MARKERS):
                    warnings.append(
                        f"{channel}: 대가성 문구가 본문 뒤쪽에 있다 — 쇼츠는 첫 줄만 보이므로 "
                        "맨 위로 올리는 편이 안전하다(--hoist-disclosure).")
                continue
            message = f"{channel}: 대가성 문구가 어디에도 없다(제휴 링크)."
            (warnings if allow_no_disclosure else blockers).append(message)

    for channel, limits in LIMITS.items():
        text = job.caption_for(channel)
        if not text:
            continue
        if len(text) > limits["caption"]:
            blockers.append(f"{channel}: 캡션 {len(text)}자 — 한도 {limits['caption']}자")
    if len(job.title_or_caption()) > LIMITS["youtube"]["title"]:
        blockers.append(f"제목 {len(job.title_or_caption())}자 — YouTube 한도 100자")

    for channel in job.channels:
        text = job.caption_for(channel)
        if PRICE_PATTERN.search(text) and not DATE_MARKER.search(text):
            warnings.append(f"{channel}: 가격 숫자가 있는데 기준일이 보이지 않는다 "
                            "('2026-11-30 기준' 같은 문구).")
    if job.synthetic and not job.synthetic_note_present():
        warnings.append("AI 생성 장면 표시가 캡션에 없다 — 업로드 시 플랫폼 고지 설정을 켠다"
                        "(YouTube containsSyntheticMedia, 클립 AI 활용 ON).")

    return {"ok": not blockers, "blockers": blockers, "warnings": warnings,
            "affiliate_link": affiliate, "link": link}
