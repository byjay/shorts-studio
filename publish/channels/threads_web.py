"""스레드 웹 게시 — 공식 API 토큰이 없을 때 저장 세션으로 올린다.

공식 Threads API(`publish/channels/meta.py`)가 1순위다. 이 채널은 토큰이 없거나
앱 검수 전이라 API 가 막혔을 때, 사람이 로그인해 둔 threads.com 세션으로
같은 글(본문·링크·해시태그+첨부 영상)을 올린다.

사실 관계(2026-12-01)
- 웹: https://www.threads.com — 왼쪽 내비 '새 스레드' → 편집기 → '게시'
- 본문 500자, 링크 5개. 영상은 파일 선택으로 첨부된다(플랫폼이 변환).
- 게시 성공은 '게시됨' 토스트 또는 /post/<code> 주소로만 판정한다.

주의: 같은 글을 API 와 웹으로 동시에 올리면 중복 게시된다. 오케스트레이터는
채널 이름이 다르므로(threads vs threads_web) 둘 중 하나만 켠다.
"""
from __future__ import annotations

import re

from ..config_loader import load
from .base import ChannelResult, Outcome
from .browser import SessionBrowserChannel

POST_URL = re.compile(r"/post/([A-Za-z0-9_-]{5,})")

DEFAULTS = {
    "compose": ["div[role='button']:has-text('새 스레드')", "[aria-label*='새 스레드']",
                "[aria-label='Create']", "svg[aria-label='새 스레드']"],
    "editor": ["div[contenteditable='true'][role='textbox']", "div[contenteditable='true']",
               "p[data-contents='true']"],
    "attach": ["input[type=file]"],
    "post_button": ["div[role='button']:has-text('게시')", "div[role='button']:has-text('Post')"],
    "success_markers": ["게시됨", "게시물이 게시", "Posted", "Your thread was posted"],
}


class ThreadsWebChannel(SessionBrowserChannel):
    name = "threads_web"
    label = "Threads 웹"
    needs_video = False
    session_channel = "threads"
    home_url = "https://www.threads.com/"

    def __init__(self, page_factory=None, session_path: str | None = None,
                 headless: bool = True, timeout_ms: int = 90_000, config=None):
        super().__init__(page_factory=page_factory, session_path=session_path,
                         headless=headless, timeout_ms=timeout_ms,
                         config=config or load(self.name, url=self.home_url, defaults=DEFAULTS))

    def _text(self, job) -> str:
        text = job.caption_for("threads").strip()
        if job.link and job.link not in text:
            text = f"{text}\n\n{job.link}"
        return text

    def plan(self, job) -> dict:
        text = self._text(job)
        return dict(url=self.config.url or self.home_url, chars=len(text),
                    has_video=bool(job.video and not job.text_only),
                    video=job.video if (job.video and not job.text_only) else "",
                    link=job.link, text=text)

    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False,
                mode: str = "") -> ChannelResult:
        mode = mode or ("dry" if dry_run else ("live" if allow_publish else "draft"))
        plan = self.plan(job)
        if len(plan["text"]) > 500:
            return self._result(Outcome.FAILED,
                                f"Threads 본문 {len(plan['text'])}자 — 한도 500자")
        if mode != "live":
            # 스레드 웹에는 '임시저장' 상태가 없다 — 초안만 만들면 게시와 구분되지 않는다.
            return self._result(Outcome.DRY_RUN,
                                (f"스레드 웹 게시 계획({mode}): {plan['chars']}자 · "
                                 f"{'영상 첨부' if plan['has_video'] else '글만'} · 링크 {'있음' if job.link else '없음'}"),
                                payload=plan, evidence="dry-run — 브라우저를 열지 않았다")

        outcome, why = self.preflight(job)
        if outcome is not Outcome.OK:
            return self._result(outcome, why)

        with self.page() as page:
            try:
                self._goto(page, plan["url"])
                if self._logged_out(page):
                    return self._result(Outcome.NEEDS_SESSION,
                                        f"스레드 로그인 화면이 떴다: {page.url}",
                                        screenshot=self._shot(page, "login"))
                self._first(page, self.config.compose, "click")
                self._fill_editable(page, self.config.editor, plan["text"])
                if plan["has_video"]:
                    self._soft(page, self.config.attach, "file", value=plan["video"])
                self._click_post(page)
                marker = self._success_marker(page)
                post_id, url = self._post_ref(page)
                shot = self._shot(page, "posted")
                if not (marker or post_id):
                    return ChannelResult(self.name, self.label, Outcome.UNCONFIRMED,
                                         detail="게시 버튼까지 눌렀지만 성공 신호를 못 봤다",
                                         url=page.url, evidence="성공 신호 없음", screenshot=shot)
                return self._success_result(
                    detail=(f"스레드 게시 완료{(' · 화면 신호 ' + marker) if marker else ''}"),
                    url=url or page.url, remote_id=post_id,
                    evidence=f"marker={marker or '-'} post={post_id or '-'}", screenshot=shot,
                    payload=dict(plan, post_id=post_id))
            except Exception as exc:  # noqa: BLE001
                from ..http import PublishError
                if isinstance(exc, PublishError):
                    return self._result(Outcome.FAILED, str(exc), screenshot=self._shot(page, "error"))
                raise

    def _click_post(self, page) -> None:
        """모달의 '게시' 버튼을 누른다(내비의 같은 글자 버튼 오클릭 방지: 마지막 것)."""
        try:
            page.locator(", ".join(self.config.post_button)).last.click(timeout=8_000)
            return
        except Exception:  # noqa: BLE001 — locator 미지원(테스트 더미) 또는 못 찾음
            pass
        self._first(page, self.config.post_button, "click")

    def _success_marker(self, page) -> str:
        body = self._body(page)
        for marker in self.config.success_markers:
            if marker in body:
                return marker
        return ""

    def _post_ref(self, page) -> tuple[str, str]:
        m = POST_URL.search(getattr(page, "url", "") or "")
        if m:
            return m.group(1), f"https://www.threads.com/post/{m.group(1)}"
        for selector in ("a[href*='/post/']",):
            try:
                href = page.get_attribute(selector, "href")
            except Exception:  # noqa: BLE001
                href = ""
            if href:
                m = POST_URL.search(href)
                if m:
                    return m.group(1), f"https://www.threads.com{href}" if href.startswith("/") else href
        m = POST_URL.search(self._body(page))
        return (m.group(1), f"https://www.threads.com/post/{m.group(1)}") if m else ("", "")
