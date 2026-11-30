"""저장 세션(Playwright storage_state)으로만 동작하는 채널의 공통 부분.

공식 업로드 API가 없거나 토큰을 아직 못 받은 채널(유튜브 스튜디오·스레드 웹·
네이버·티스토리)은 **사람이 1회 로그인해 남긴 브라우저 세션**으로만 움직인다.
이 모듈은 그 공통 동작만 담는다.

선(지키는 것)
- 기본은 dry-run: 브라우저를 열지 않는다(계정에 아무 일도 일어나지 않는다).
- 성공 판정은 플랫폼이 준 id/URL, 또는 화면의 성공 신호로만 한다. 못 보면 UNCONFIRMED
  + 스크린샷(사람이 확인할 수 있게).
- 셀렉터는 `publish/config/channels.json` 에서 고친다(사이트 개편 대응).
- 세션 쿠키를 읽어 출력·로그에 남기지 않는다. 경로와 만료만 말한다.
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager

from .. import sessions
from ..http import PublishError
from .base import Channel, ChannelResult, Outcome

STATE_DIR = os.environ.get("PUBLISH_STATE_DIR", os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "state"))
SHOT_DIR = os.path.join(STATE_DIR, "publish_shots")

LOGIN_HINTS = ("login", "signin", "sign-in", "nidlogin", "accounts.google.com",
               "auth", "checkpoint", "challenge")


class SessionBrowserChannel(Channel):
    """세션 파일 하나로 도는 브라우저 채널."""

    session_channel = ""          # publish/sessions.py 의 키
    home_url = ""

    def __init__(self, page_factory=None, session_path: str | None = None,
                 headless: bool = True, timeout_ms: int = 60_000, config=None,
                 slow_mo_ms: int = 0):
        self.page_factory = page_factory
        self.session_path = (session_path if session_path is not None
                             else (sessions.session_path(self.session_channel)
                                   if self.session_channel else ""))
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.config = config
        self.slow_mo_ms = slow_mo_ms

    # -- 준비 상태 ------------------------------------------------------
    def preflight(self, job) -> tuple[Outcome, str]:
        if self.page_factory is not None:
            return Outcome.OK, ""            # 테스트·주입 경로
        try:
            import playwright  # noqa: F401
        except ImportError:
            return Outcome.NEEDS_CONFIG, ("playwright 미설치 — pip install playwright && "
                                          "playwright install chromium")
        state = sessions.inspect(self.session_channel, self.session_path)
        if not state["exists"]:
            return Outcome.NEEDS_SESSION, (state["note"] or "저장 세션이 없다") + \
                f" · {sessions.save_hint(self.session_channel)}"
        if state["expired"]:
            return Outcome.NEEDS_SESSION, (f"세션 쿠키 만료({state['soonest_expiry']}) — "
                                           f"{sessions.save_hint(self.session_channel)}")
        return Outcome.OK, ""

    def session_state(self) -> dict:
        return sessions.inspect(self.session_channel, self.session_path)

    # -- 브라우저 ------------------------------------------------------
    @contextmanager
    def page(self):
        if self.page_factory is not None:
            yield self.page_factory()
            return
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=self.headless, slow_mo=self.slow_mo_ms or 0)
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

    # -- 화면 동작 ------------------------------------------------------
    @staticmethod
    def _first(scope, selectors: list[str], action: str, value: str | None = None) -> str:
        """셀렉터 후보를 순서대로 시도한다. 모두 실패하면 무엇을 못 했는지 남긴다."""
        errors = []
        for selector in selectors or []:
            try:
                if action == "click":
                    scope.click(selector, timeout=8_000)
                elif action == "fill":
                    scope.fill(selector, value or "", timeout=8_000)
                elif action == "file":
                    scope.set_input_files(selector, value or "", timeout=8_000)
                elif action == "check":
                    scope.click(selector, timeout=5_000)
                elif action == "select":
                    scope.select_option(selector, label=value or "", timeout=5_000)
                elif action == "press":
                    scope.press(selector, value or "Enter", timeout=5_000)
                else:
                    raise ValueError(f"모르는 동작: {action}")
                return selector
            except Exception as exc:  # noqa: BLE001 — 한 셀렉터 실패는 다음 후보로
                errors.append(f"{selector}: {type(exc).__name__}")
        raise PublishError(f"{action} 실패 — 시도한 셀렉터 {len(selectors)}개 ({'; '.join(errors[:3])})")

    def _soft(self, scope, selectors: list[str], action: str,
              value: str | None = None) -> str:
        """있으면 누르고, 없으면 빈 문자열(선택 단계용)."""
        try:
            return self._first(scope, selectors, action, value)
        except PublishError:
            return ""

    def _fill_editable(self, scope, selectors: list[str], text: str) -> str:
        """contenteditable/textarea 를 채운다. fill 이 막히면 클릭 후 키보드로 입력."""
        try:
            return self._first(scope, selectors, "fill", value=text)
        except PublishError:
            pass
        last_error = ""
        for selector in selectors or []:
            try:
                scope.click(selector, timeout=6_000)
                if hasattr(scope, "type"):
                    scope.type(selector, text, delay=15)
                elif hasattr(scope, "press_sequentially"):   # Playwright 1.38+
                    scope.press_sequentially(text, delay=15)
                else:
                    raise PublishError("키보드 입력 수단이 없다")
                return selector
            except Exception as exc:  # noqa: BLE001
                last_error = f"{selector}: {type(exc).__name__}"
        raise PublishError(f"본문 입력 실패 — {last_error}")

    def _body(self, page) -> str:
        try:
            return page.inner_text("body") or ""
        except Exception:  # noqa: BLE001
            return ""

    def _wait_selector(self, page, selectors: list[str], timeout: int = 15_000) -> str:
        """셀렉터 중 하나가 나타날 때까지 기다린다(없으면 빈 문자열)."""
        for selector in selectors or []:
            try:
                page.wait_for_selector(selector, timeout=timeout)
                return selector
            except Exception:  # noqa: BLE001
                continue
        return ""

    def _wait_text(self, page, text: str, timeout: int = 4_000) -> bool:
        try:
            page.wait_for_selector(f"text={text}", timeout=timeout)
            return True
        except Exception:  # noqa: BLE001
            return False

    def _shot(self, page, tag: str) -> str:
        os.makedirs(SHOT_DIR, exist_ok=True)
        path = os.path.join(SHOT_DIR, f"{self.name}-{tag}-{time.strftime('%Y%m%d-%H%M%S')}.png")
        try:
            page.screenshot(path=path, full_page=False)
            return path
        except Exception:  # noqa: BLE001
            return ""

    def _logged_out(self, page) -> bool:
        url = (getattr(page, "url", "") or "").lower()
        return any(hint in url for hint in LOGIN_HINTS) and "youtube.com/watch" not in url

    def _logged_in(self, page) -> bool:
        return not self._logged_out(page)

    def _goto(self, page, url: str) -> None:
        page.goto(url, wait_until="domcontentloaded")
        if self.slow_mo_ms:
            time.sleep(min(self.slow_mo_ms / 1000, 2))

    # -- 결과 ----------------------------------------------------------
    def _success_result(self, *, detail: str, url: str = "", remote_id: str = "",
                        evidence: str, screenshot: str = "", payload: dict | None = None
                        ) -> ChannelResult:
        return ChannelResult(self.name, self.label, Outcome.OK, detail=detail,
                             remote_id=remote_id, url=url, evidence=evidence,
                             screenshot=screenshot, payload=payload or {})

    def _unconfirmed(self, page, detail: str, tag: str = "unconfirmed") -> ChannelResult:
        return ChannelResult(self.name, self.label, Outcome.UNCONFIRMED,
                             detail=detail + " · 성공 신호를 못 봤다(화면 확인 필요)",
                             url=getattr(page, "url", ""), evidence="성공 신호 없음",
                             screenshot=self._shot(page, tag))


def require_video(job) -> tuple[Outcome, str]:
    if not job.video:
        return Outcome.FAILED, "영상 파일이 없다"
    if not os.path.exists(job.video):
        return Outcome.FAILED, f"영상 파일 경로가 없다: {job.video}"
    return Outcome.OK, ""
