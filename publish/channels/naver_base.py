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
import time
from contextlib import contextmanager
from dataclasses import dataclass

from ..http import PublishError
from .base import Channel, ChannelResult, Outcome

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

    def __post_init__(self):
        for field_name in ("upload", "file_input", "text_area", "title", "tags", "ad_toggle",
                           "ai_toggle", "draft_button", "publish_button", "confirm_button",
                           "success_markers"):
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
        ),
        "naver_blog": NaviConfig(
            url="https://blog.naver.com/{blog_id}/postwrite",
            upload=[],
            file_input=[],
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


class BrowserChannel(Channel):
    """Playwright 저장 세션으로만 동작하는 채널의 공통 부분."""

    def __init__(self, page_factory=None, session_path: str | None = None,
                 headless: bool = True, timeout_ms: int = 60_000, config: NaviConfig | None = None):
        self.page_factory = page_factory
        self.session_path = session_path or os.environ.get("NAVER_SESSION", "")
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.config = config or channel_config(self.name)

    # -- 설정 확인 -----------------------------------------------------
    def preflight(self, job) -> tuple[Outcome, str]:
        if self.page_factory is not None:
            return Outcome.OK, ""          # 테스트·주입 경로: 브라우저·세션 확인을 건너뛴다
        try:
            import playwright  # noqa: F401
        except ImportError:
            return Outcome.NEEDS_CONFIG, "playwright 미설치 — pip install playwright && playwright install chromium"
        if not self.session_path:
            return Outcome.NEEDS_SESSION, (
                "NAVER_SESSION(저장 세션 JSON)이 없다. 로그인 상태를 export 한 파일 경로를 준다. "
                "`python publish_all.py session check --session <파일>` 로 유효성부터 확인.")
        if not os.path.exists(self.session_path):
            return Outcome.NEEDS_SESSION, f"세션 파일이 없다: {self.session_path}"
        return Outcome.OK, ""

    # -- 브라우저 ------------------------------------------------------
    @contextmanager
    def page(self):
        if self.page_factory is not None:
            yield self.page_factory()
            return
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=self.headless)
            context = browser.new_context(storage_state=self.session_path,
                                          locale="ko-KR", timezone_id="Asia/Seoul",
                                          viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.set_default_timeout(self.timeout_ms)
            try:
                yield page
            finally:
                context.close()
                browser.close()

    # -- 화면 동작 -----------------------------------------------------
    @staticmethod
    def _first(page, selectors: list[str], action: str, value: str | None = None) -> str:
        """셀렉터 후보를 순서대로 시도한다. 모두 실패하면 무엇을 못 했는지 남긴다."""
        errors = []
        for selector in selectors or []:
            try:
                if action == "click":
                    page.click(selector, timeout=8_000)
                elif action == "fill":
                    page.fill(selector, value or "", timeout=8_000)
                elif action == "file":
                    page.set_input_files(selector, value or "", timeout=8_000)
                elif action == "check":
                    page.click(selector, timeout=5_000)
                return selector
            except Exception as exc:  # noqa: BLE001 — 셀렉터 하나 실패는 다음 후보로
                errors.append(f"{selector}: {type(exc).__name__}")
        raise PublishError(f"{action} 실패 — 시도한 셀렉터 {len(selectors)}개 ({'; '.join(errors[:3])})")

    def _shot(self, page, tag: str) -> str:
        os.makedirs(SHOT_DIR, exist_ok=True)
        path = os.path.join(SHOT_DIR, f"{self.name}-{tag}-{time.strftime('%Y%m%d-%H%M%S')}.png")
        try:
            page.screenshot(path=path, full_page=False)
            return path
        except Exception:  # noqa: BLE001
            return ""

    def _logged_in(self, page) -> bool:
        url = (page.url or "").lower()
        return not ("nidlogin" in url or "login.naver.com" in url or "/login" in url)

    def _success_seen(self, page) -> str:
        try:
            body = page.inner_text("body") or ""
        except Exception:  # noqa: BLE001
            body = ""
        for marker in self.config.success_markers:
            if marker in body:
                return marker
            try:
                page.wait_for_selector(f"text={marker}", timeout=2_000)
                return marker
            except Exception:  # noqa: BLE001
                continue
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


def require_video(job) -> tuple[Outcome, str]:
    if not job.video:
        return Outcome.FAILED, "영상 파일이 없다"
    if not os.path.exists(job.video):
        return Outcome.FAILED, f"영상 파일 경로가 없다: {job.video}"
    return Outcome.OK, ""
