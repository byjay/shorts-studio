"""네이버 채널 공통 — 공식 업로드 API가 없어 저장 세션 + 브라우저로만 된다.

이 파일이 지키는 선
- 기본은 dry-run: 브라우저를 열지 않는다(사용자 계정에 아무 일도 일어나지 않는다).
- mode="draft": 업로드 후 **임시저장**까지만. 네이버가 제공하는 정상 경로다.
- mode="live": 등록 버튼까지 누른다. 계정 제재 위험이 있어 사람이 명시해야 한다.
- 성공 판정은 화면 신호(URL 변화·토스트 문구)로만 한다. 못 보면 UNCONFIRMED + 스크린샷.
- 셀렉터는 네이버 개편으로 언제든 바뀐다 → publish/config/channels.json 에서 고친다.

사실 관계(2026-11-30)
- 네이버 블로그 글쓰기 오픈 API: 2020-05-06 종료(개발자센터 공지).
- 네이버 클립: 공식 업로드 API 없음. PC 웹 https://clipcreators.naver.com/web 에서 업로드.
- 네이버 API 이용약관 7.3(12): 자동화 수단으로 접근 범위를 넘는 호출 금지.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass

from .base import ChannelResult, Outcome
from .browser import SessionBrowserChannel, require_video  # noqa: F401  (재수출)

STATE_DIR = os.environ.get("PUBLISH_STATE_DIR", os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "state"))
SHOT_DIR = os.path.join(STATE_DIR, "publish_shots")
CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "config", "channels.json")


@dataclass
class NaviConfig:
    """채널별 URL·셀렉터 묶음(파일에서 읽고, 없으면 코드 기본값)."""

    url: str = ""
    upload: list[str] = None
    file_input: list[str] = None
    text_area: list[str] = None
    title: list[str] = None
    tags: list[str] = None
    ad_toggle: list[str] = None
    ai_toggle: list[str] = None
    draft_button: list[str] = None
    publish_button: list[str] = None
    confirm_button: list[str] = None
    success_markers: list[str] = None
    live_markers: list[str] = None
    # 게시 후 댓글·고정(2026-12) — 셀렉터는 `/{probe}` 로 내 댓글 앞부분을 넣을 수 있다.
    clip_link: list[str] = None
    comment_open: list[str] = None
    comment_box: list[str] = None
    comment_submit: list[str] = None
    pin_menu: list[str] = None
    pin_item: list[str] = None
    pin_confirm: list[str] = None
    pinned_markers: list[str] = None

    def __post_init__(self):
        for field_name in ("upload", "file_input", "text_area", "title", "tags", "ad_toggle",
                           "ai_toggle", "draft_button", "publish_button", "confirm_button",
                           "success_markers", "live_markers", "clip_link", "comment_open",
                           "comment_box", "comment_submit", "pin_menu", "pin_item",
                           "pin_confirm", "pinned_markers"):
            if getattr(self, field_name) is None:
                setattr(self, field_name, [])


def channel_config(name: str) -> NaviConfig:
    defaults = {
        "naver_clip": NaviConfig(
            url="https://clipcreators.naver.com/web",
            upload=["text=업로드", "button:has-text('업로드')"],
            file_input=["input[type=file]"],
            text_area=["textarea", "[contenteditable=true]", "div.se-text-paragraph"],
            title=[],
            tags=["input[placeholder*='태그']"],
            ad_toggle=["text=광고・협찬 설정", "text=광고·협찬 설정"],
            ai_toggle=["text=AI 활용"],
            draft_button=["text=임시저장"],
            publish_button=["text=등록"],
            confirm_button=["button:has-text('등록')", "text=확인"],
            success_markers=["등록되었습니다", "저장되었습니다", "임시저장"],
            # live 판정은 "임시저장" 같은 편집기 버튼 이름을 성공으로 읽지 않는다.
            live_markers=["등록되었습니다", "등록이 완료"],
            clip_link=["a[href*='/v/']", "a[href*='clip.naver.com']"],
            comment_open=["text=댓글", "button:has-text('댓글')"],
            comment_box=["textarea[placeholder*='댓글']", "input[placeholder*='댓글']",
                         "[contenteditable=true][data-placeholder*='댓글']",
                         "textarea[placeholder*='comment' i]"],
            comment_submit=["button:has-text('등록')", "button:has-text('게시')", "text=등록"],
            pin_menu=["div:has-text('{probe}') button[aria-label*='더보기']",
                      "button[aria-label*='더보기']", "button[aria-label*='More']"],
            pin_item=["text=PICK", "div[role='menuitem']:has-text('PICK')", "text=고정"],
            pin_confirm=[],
            pinned_markers=["PICK", "고정된 댓글", "고정됨"],
        ),
        "naver_blog": NaviConfig(
            url="https://blog.naver.com/{blog_id}/postwrite",
            upload=[], file_input=[],
            title=[".se-title-text", ".se-edit-area .se-text-paragraph", "textarea.se-title-text"],
            text_area=[".se-component-content", ".se-text-paragraph", "[contenteditable=true]"],
            tags=["#tagInput", "input[placeholder*='태그']"],
            draft_button=["text=임시저장", "button:has-text('임시저장')"],
            publish_button=["text=발행", "button:has-text('발행')"],
            confirm_button=["button:has-text('발행')", "text=확인"],
            success_markers=["발행되었습니다", "저장되었습니다"],
        ),
    }
    cfg = defaults.get(name, NaviConfig())
    try:
        with open(CONFIG, encoding="utf-8") as fh:
            overrides = (json.load(fh).get(name) or {})
    except (OSError, ValueError):
        overrides = {}
    for key, value in overrides.items():
        if hasattr(cfg, key):
            setattr(cfg, key, value)
    return cfg


class BrowserChannel(SessionBrowserChannel):
    """네이버 저장 세션 공통(성공은 화면 문구로 판정)."""

    session_channel = "naver_clip"     # blog/clip 모두 NAVER_SESSION 하나를 쓴다

    def __init__(self, page_factory=None, session_path: str | None = None,
                 headless: bool = True, timeout_ms: int = 60_000,
                 config: NaviConfig | None = None):
        super().__init__(page_factory=page_factory, session_path=session_path,
                         headless=headless, timeout_ms=timeout_ms,
                         config=config or channel_config(self.name))

    def _success_seen(self, page, markers=None) -> str:
        body = self._body(page)
        for marker in (markers if markers is not None
                       else (getattr(self.config, "success_markers", None) or [])):
            if marker in body:
                return marker
            if self._wait_text(page, marker, timeout=2_000):
                return marker
        return ""

    def _result_from_page(self, page, mode: str, tag: str, detail: str) -> ChannelResult:
        marker = self._success_seen(page)
        shot = self._shot(page, tag)
        if marker:
            return ChannelResult(self.name, self.label, Outcome.OK,
                                 detail=f"{detail} · 화면 신호 '{marker}'",
                                 url=page.url, evidence=f"screen marker '{marker}' at {page.url}",
                                 screenshot=shot)
        return ChannelResult(self.name, self.label, Outcome.UNCONFIRMED,
                             detail=detail + " · 성공 신호를 못 봤다(화면 확인 필요)",
                             url=page.url, evidence="성공 신호 없음", screenshot=shot)
