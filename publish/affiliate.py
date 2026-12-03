"""설명란·고정댓글에 제품 링크와 대가성 문구를 **무조건** 넣는 한 곳.

존 님 지시(2026-12-03): "고정댓글에 무조건제품링크달아 상세내용도 자동링크안돼"

왜 채널 안에서 보장하나
- 호출자(factory_auto·autopilot_pipeline·publish_all)마다 캡션에 링크를 붙이는지가
  달랐다. 그래서 어떤 경로로 들어온 job 이든 **업로드 직전**인 채널 코드에서 한 번 더
  보장한다(YouTube API 경로·스튜디오 경로 공통).
- 링크를 '만들지'는 않는다. job.link/go_slug 가 없으면 링크 없이 두고 그 사실을
  보고한다. 없는 제품 링크를 지어내면 404 로 간다(2026-12-02 실측).
- 쇼츠 피드에서는 설명란이 접혀 링크가 눌리지 않는다. 그래서 고정댓글이 본선이고
  설명란은 시청 화면·검색 유입용으로 함께 넣는다.
"""
from __future__ import annotations

#: 공정위 심사지침 문구(존 님이 쓰는 문장 그대로).
DISCLOSURE = ("이 포스팅은 쿠팡 파트너스 활동의 일환으로, "
              "이에 따른 일정액의 수수료를 제공받습니다.")
#: gate.py 와 같은 마커 — 이미 있으면 문장을 새로 붙이지 않는다.
DISCLOSURE_MARKERS = ("제공받습니다", "수수료를 받", "수수료를 제공",
                      "파트너스 활동", "제휴")
LINK_LABEL = "▶ 상품 링크"
YOUTUBE_DESCRIPTION_LIMIT = 5000
YOUTUBE_COMMENT_LIMIT = 10_000

#: 채널별 **댓글** 길이 한도. 넘으면 링크·대가성 문구를 남기고 본문을 줄인다.
#: - youtube 10,000자(공식 문서), instagram 2,200자(공식 문서).
#: - naver_clip 은 공개된 댓글 한도가 확인되지 않아 보수적으로 500자로 둔다
#:   (본문은 100여 자라 실제로 걸리지 않는다. 넘으면 잘라서 보내고 그 사실을 보고한다).
COMMENT_LIMITS = {"youtube": YOUTUBE_COMMENT_LIMIT, "instagram": 2200,
                  "instagram_web": 2200, "naver_clip": 500}


def has_disclosure(text: str) -> bool:
    body = str(text or "")
    return any(marker in body for marker in DISCLOSURE_MARKERS)


def normalize_link(link: str) -> str:
    return str(link or "").strip().rstrip("/")


def link_present(text: str, link: str) -> bool:
    target = normalize_link(link)
    if not target:
        return False
    return target in str(text or "").replace(" ", "")


def _is_link_only_line(line: str, link: str) -> bool:
    """'링크: https://…' 처럼 링크 말고는 라벨뿐인 줄 — 중복 방지로 걷어낸다."""
    target = normalize_link(link)
    if not target:
        return False
    text = str(line or "").strip()
    if target not in text.replace(" ", ""):
        return False
    rest = text.replace(target, "").strip(" :：·-—>→[]()")
    return len(rest) <= 12


def ensure_description(text: str, link: str, *, disclosure: str = DISCLOSURE,
                       limit: int = YOUTUBE_DESCRIPTION_LIMIT) -> str:
    """설명란: 대가성 문구(맨 위) + 본문 + 제품 링크(맨 끝)를 보장한다.

    - 이미 있는 문장은 다시 붙이지 않는다(중복 방지).
    - 길이를 넘으면 **본문만** 줄이고 문구·링크는 남긴다.
    """
    target = str(link or "").strip()
    lines = str(text or "").replace("\r\n", "\n").split("\n")
    while lines and _is_link_only_line(lines[-1], target):
        lines.pop()
    body = "\n".join(lines).strip()

    prefix = "" if (has_disclosure(body) or not target) else str(disclosure or "").strip()
    tail = f"{LINK_LABEL}: {target}" if target else ""
    parts = [part for part in (prefix, body, tail) if part]
    out = "\n\n".join(parts)

    if len(out) > limit:
        reserved = sum(len(part) + 2 for part in (prefix, tail) if part)
        room = max(limit - reserved, 0)
        body = body[:room].rstrip()
        out = "\n\n".join([part for part in (prefix, body, tail) if part])
    if len(out) > limit:                    # 극단값 안전장치(링크는 절대 자르지 않는다)
        keep = max(limit - len(tail) - 2, 0)
        out = "\n\n".join([part for part in (out[:keep].rstrip(), tail) if part])
    return out


def ensure_comment(text: str, link: str, *, limit: int = YOUTUBE_COMMENT_LIMIT,
                   disclosure: str = DISCLOSURE) -> str:
    """댓글 본문에 제품 링크·대가성 문구를 보장한다(모든 채널 공통 한 곳).

    - 이미 있는 링크·문구는 다시 붙이지 않는다.
    - 링크 자체가 없으면 링크 줄도, 제휴 주장도 만들지 않는다.
    - 길이를 넘으면 본문만 줄이고 링크·문구는 꼬리에 남긴다.
    """
    link = str(link or "").strip()
    body = str(text or "").strip()
    if body and link and not link_present(body, link):
        body = f"{body}\n{link}"
    if not body:
        body = (f"가격표·품번은 여기서 확인하세요 → {link}" if link
                else "가격표·품번은 프로필 링크에서 확인하세요")
    if link and not has_disclosure(body):       # 링크 없으면 제휴 주장도 하지 않는다
        body = f"{body}\n{disclosure}".strip()
    if len(body) > limit:                   # 링크가 잘리지 않게 꼬리를 남긴다
        head = body[:max(limit - (len(link) + 80), 0)].rstrip()
        tail = "\n".join(part for part in (link, disclosure) if part)
        body = f"{head}\n{tail}".strip() if link and link not in head else head
    return body[:limit]


def comment_text(job, channel: str, *, disclosure: str = DISCLOSURE) -> str:
    """채널 한도에 맞춘 고정댓글 본문(업로드 직후 다는 그 댓글)."""
    limit = COMMENT_LIMITS.get(channel, YOUTUBE_COMMENT_LIMIT)
    return pinned_comment_text(job, disclosure=disclosure, limit=limit)


def pinned_comment_text(job, *, disclosure: str = DISCLOSURE,
                        limit: int = YOUTUBE_COMMENT_LIMIT) -> str:
    """고정댓글 본문 — 제품 링크와 대가성 문구를 보장한다.

    업로드 경로가 넘긴 문구(extra.pinned_comment)를 우선 쓰고, 그 안에 링크가
    없으면 링크를 덧붙인다. 링크 자체가 없으면 링크 줄을 만들지 않는다.
    """
    given = str(((getattr(job, "extra", {}) or {}).get("pinned_comment") or ""))
    return ensure_comment(given, str(getattr(job, "link", "") or ""),
                          limit=limit, disclosure=disclosure)


def apply_description_guarantee(job, channels=None) -> dict:
    """YouTube 설명란을 링크·대가성 문구가 든 문장으로 **되쓴다**.

    게이트(publish/gate.py)는 캡션 원문을 보므로, 발행 직전에 같은 문장으로
    맞춰 두어야 '링크는 들어갔는데 게이트가 대가성 문구 없다고 막는' 일이 없다.
    링크가 없는 job 은 건드리지 않는다.
    """
    link = str(getattr(job, "link", "") or "")
    info = {"link": link, "channels": []}
    if not link:
        return info
    wanted = list(channels or getattr(job, "channels", []) or [])
    for channel in ("youtube", "youtube_studio"):
        if wanted and channel not in wanted:
            continue
        before = job.caption_for(channel)
        after = ensure_description(before, link)
        if after != before:
            job.caption_by_channel[channel] = after
            info["channels"].append(channel)
    return info


def missing_link_note(job) -> str:
    """링크가 비었을 때 보고할 문장(지어내지 않고 사실만)."""
    return (f"제품 링크 없음 — go_slug/link_url 미지정(job={getattr(job, 'id', '') or '-'}). "
            "설명란·고정댓글에 링크를 넣지 못했다.")
