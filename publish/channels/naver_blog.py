"""네이버 블로그 업로더 — 글쓰기 API가 2020-05-06 종료됐고, 자동 발행은 약관 위험.

그래서 기본 동작이 **임시저장**이다. 사람이 블로그 화면에서 확인하고 발행한다.
mode=live 는 명시적으로 요청했을 때만 '발행' 버튼을 누른다.

사실 관계(2026-11-30)
- 블로그 오픈 API(글쓰기) 종료: developers.naver.com 공지(2020-05-06).
- 편집기는 SmartEditor ONE, 본문이 iframe(#mainFrame) 안에 있다.
- 자동화로 대량 발행하면 게시물 운영정책 위반 → 계정 제재 위험. 이 스크립트는
  하루 1편·사람 확인 전제로만 쓰는 것을 전제한다.

동작 순서
    postwrite → (iframe) 제목 → 본문 → 태그 → mode=draft면 임시저장, live면 발행+확인
"""
from __future__ import annotations

from ..http import PublishError
from .base import ChannelResult, Outcome
from .naver_base import BrowserChannel, NaviConfig


class NaverBlogChannel(BrowserChannel):
    name = "naver_blog"
    label = "네이버 블로그"

    def __init__(self, page_factory=None, session_path: str | None = None,
                 headless: bool = True, timeout_ms: int = 60_000,
                 config: NaviConfig | None = None):
        super().__init__(page_factory, session_path, headless, timeout_ms, config)

    def _editor(self, page):
        """SmartEditor는 iframe 안에 있다. frame이 없으면 page 자체를 쓴다."""
        for name in ("mainFrame", "editor"):
            try:
                frame = page.frame(name) if hasattr(page, "frame") else None
                if frame is not None:
                    return frame
            except Exception:  # noqa: BLE001
                continue
        return page

    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False,
                mode: str = "") -> ChannelResult:
        mode = mode or ("dry" if dry_run else ("live" if allow_publish else "draft"))
        blog_id = job.naver_blog_id or ""
        if not blog_id:
            return self._result(Outcome.NEEDS_CONFIG,
                                "네이버 블로그 ID가 필요하다(--naver-blog-id 또는 NAVER_BLOG_ID)")
        url = self.config.url.format(blog_id=blog_id)
        caption = job.caption_for("naver_blog")
        plan = {"url": url, "title": job.title_or_caption(), "chars": len(caption),
                "mode": mode, "has_thumbnail": bool(job.image_url)}
        if mode == "dry":
            note = "" if self.session_path else " (세션 없음 — 실제 실행 전 NAVER_SESSION 필요)"
            return self._result(Outcome.DRY_RUN,
                                f"글쓰기 계획: {url} · 제목 {plan['title'][:40]}… · {len(caption)}자{note}",
                                payload=plan, evidence="dry-run — 브라우저를 열지 않았다")

        outcome, why = self.preflight(job)
        if outcome is not Outcome.OK:
            return self._result(outcome, why)

        with self.page() as page:
            page.goto(url, wait_until="domcontentloaded")
            if not self._logged_in(page):
                return self._result(Outcome.NEEDS_SESSION,
                                    f"로그인 화면으로 보였다: {page.url}", screenshot=self._shot(page, "login"))
            try:
                editor = self._editor(page)
                self._first(editor, self.config.title, "fill", value=job.title_or_caption())
                self._first(editor, self.config.text_area, "fill", value=caption)
                for tag in job.tags_for("naver_blog")[:10]:
                    try:
                        self._first(editor, self.config.tags, "fill", value=tag)
                        editor.press(self.config.tags[0], "Enter") if hasattr(editor, "press") else None
                    except PublishError:
                        break
                if mode == "live":
                    self._first(page, self.config.publish_button, "click")
                    try:
                        self._first(page, self.config.confirm_button, "click")
                    except PublishError:
                        pass
                    return self._result_from_page(page, mode, "live", "발행 시도")
                self._first(page, self.config.draft_button, "click")
                return self._result_from_page(page, mode, "draft", "임시저장 시도")
            except PublishError as exc:
                return self._result(Outcome.FAILED, str(exc),
                                    screenshot=self._shot(page, "error"))
