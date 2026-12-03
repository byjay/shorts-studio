"""고정댓글 재시도 — 큐 한 건을 **그 채널에서 되는 방법으로만** 다시 시도한다.

채널마다 고정이 되는 곳이 다르다(2026-12 확인)
- youtube / youtube_studio : 저장된 스튜디오 세션으로 시청 화면에서 댓글 작성·고정
- instagram_web            : 저장된 인스타 세션으로 릴스 화면에서 댓글 작성, 고정은 웹 미지원
- naver_clip               : 저장된 네이버 세션으로 클립 화면에서 댓글 작성, PICK 은 앱 전용
- instagram (Graph API)    : 댓글은 API 로 달았지만 **고정 API 가 없다** → 앱에서 사람이 한다.
                             여기서는 다시 시도하지 않고 그 사실만 돌려준다(중복 댓글 금지).

`post_comment_and_pin()` 은 이미 올라간 영상·릴스·클립 주소에 대해 댓글·고정을 한 번
시도한다(`python publish_all.py comment --channel … --url …`).
"""
from __future__ import annotations

import re

from . import pin_queue, sessions


def link_in_text(text: str) -> str:
    """댓글 본문에서 제품 링크(첫 http 주소)를 꺼낸다 — 재시도에는 job 이 없다."""
    match = re.search(r"https?://[^\s]+", str(text or ""))
    return match.group(0).rstrip(".,)") if match else ""


def _browser_channel(name: str, page_factory=None, session_path: str = "", headless: bool = True):
    from .channels import build

    channel = build(name, page_factory=page_factory, headless=headless)
    path = session_path or sessions.session_path(channel.session_channel)
    channel.session_path = path
    return channel


def retry_row(row: dict, *, headless: bool = True, page_factory=None,
              session_path: str = "") -> dict:
    """큐 한 건 재시도. {"status","detail","comment_posted"} 를 돌려준다."""
    channel = row.get("channel") or "youtube"
    post_id = str(row.get("video_id") or "")
    text = str(row.get("text") or "")
    link = link_in_text(text)
    url = str(row.get("url") or "") or pin_queue.default_url(channel, post_id)
    already = bool(row.get("comment_posted"))

    if channel in ("youtube", "youtube_studio"):
        from .channels.youtube_studio import pin_comment_with_session

        path = session_path or sessions.session_path("youtube_studio")
        if not path:
            return {"status": "no_session", "detail": "스튜디오 세션이 없다 — "
                    "python publish_all.py session export --channel youtube_studio",
                    "comment_posted": already}
        return pin_comment_with_session(post_id, text, session_path=path, headless=headless,
                                        page_factory=page_factory, post=not already, link=link)

    if channel in ("instagram_web", "naver_clip"):
        if not url:
            return {"status": "no_post", "detail": "게시물 주소가 없어 다시 시도할 수 없다",
                    "comment_posted": already}
        try:
            browser = _browser_channel(channel, page_factory=page_factory,
                                       session_path=session_path, headless=headless)
        except KeyError:
            return {"status": "no_post", "detail": f"모르는 채널: {channel}", "comment_posted": already}
        info = browser.attach_by_url(url, text, link or "", post_id=post_id, queue=False,
                                     post=not already, headless=headless)
        return {"status": info["pin"], "detail": info.get("detail", ""),
                "comment_posted": bool(info["comment"] == "posted" or already),
                "comment": info["comment"]}

    if channel == "instagram":
        return {"status": "api_no_pin",
                "detail": ("Instagram Graph API 에는 댓글 고정 기능이 없다 — 인스타그램 앱에서 "
                           f"댓글을 길게 눌러 '댓글 고정(Pin)' 하고 큐를 닫는다: {url or post_id}"),
                "comment_posted": already}

    return {"status": "no_pin_ui", "detail": f"{channel} 채널의 고정 재시도 방법이 없다",
            "comment_posted": already}


def post_comment_and_pin(channel: str, post_url: str, text: str, *, link: str = "",
                         headless: bool = True, page_factory=None,
                         session_path: str = "", job_id: str = "", queue: bool = True) -> dict:
    """이미 올라간 게시물에 댓글·고정을 한 번 시도한다(수동 후속·게시 직후 공용)."""
    if channel in ("instagram_web", "naver_clip"):
        browser = _browser_channel(channel, page_factory=page_factory,
                                   session_path=session_path, headless=headless)
        return browser.attach_by_url(post_url, text, link or link_in_text(text), job_id=job_id,
                                     headless=headless, queue=queue)
    if channel == "instagram":       # API 는 댓글까지 — 고정은 앱
        return {"text": text, "link": bool(link), "comment": "skipped", "comment_id": "",
                "pin": "api_no_pin", "post_url": post_url,
                "post_id": "", "detail": "API 로는 고정할 수 없다 — 앱에서 고정한다"}
    raise ValueError(f"지원하지 않는 채널: {channel} (instagram_web, naver_clip, instagram)")
