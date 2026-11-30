"""티스토리 발행 — 공식 글쓰기 API 가 없어 카카오 로그인 세션으로 편집기를 조작한다.

사실 관계(2026-12-01)
- 글쓰기: `https://<블로그>.tistory.com/manage/newpost/` (PC 웹)
- 로그인: 카카오 계정. 세션 파일(`TISTORY_SESSION`)에 kakao.com 쿠키가 함께 있어야 한다.
- 본문 편집기는 TinyMCE(iframe) 또는 새 편집기(contenteditable)로 계정·시점에 따라 다르다
  → 셀렉터를 `publish/config/channels.json` 에서 고친다.
- 발행 성공은 주소(`/manage/post/<id>` 또는 `/post/<id>`) 또는 '발행되었습니다' 문구로 판정.

공개 범위: 기본은 '공개'. 비공개는 `job.privacy=private` 로 명시했을 때만.
"""
from __future__ import annotations

import os
import re

from ..config_loader import load
from ..http import PublishError
from .base import ChannelResult, Outcome
from .browser import SessionBrowserChannel

POST_ID = re.compile(r"/(?:manage/)?post/(\d+)")

DEFAULTS = {
    "title": ["#post-title-inp", "textarea#post-title-inp", "input[name='title']"],
    "body": ["div.ProseMirror", "div[contenteditable='true']", "#editor_tiny_content"],
    "tags": ["#tagText", "input#tagText", "input[placeholder*='태그']"],
    "category": ["#category", "select[name='category']"],
    "publish_open": ["#publish-layer-btn", "button:has-text('완료')"],
    "publish_confirm": ["#publish-btn", "button:has-text('공개 발행')"],
    "private": ["#open9", "input[value='9']"],
    "public": ["#open20", "input[value='20']"],
    "success_markers": ["발행되었습니다", "공개 발행되었습니다", "저장되었습니다"],
}


class TistoryChannel(SessionBrowserChannel):
    name = "tistory"
    label = "티스토리"
    needs_video = False
    session_channel = "tistory"
    home_url = "https://www.tistory.com"

    def __init__(self, page_factory=None, session_path: str | None = None,
                 headless: bool = True, timeout_ms: int = 90_000, config=None):
        super().__init__(page_factory=page_factory, session_path=session_path,
                         headless=headless, timeout_ms=timeout_ms,
                         config=config or load(self.name, url=self.home_url, defaults=DEFAULTS))

    def blog_id(self, job) -> str:
        return (str((job.extra or {}).get("tistory_blog") or "")
                or getattr(job, "tistory_blog", "")
                or os.environ.get("TISTORY_BLOG", "")).strip()

    def url_for(self, job) -> str:
        blog = self.blog_id(job)
        return f"https://{blog}.tistory.com/manage/newpost/" if blog else ""

    def plan(self, job) -> dict:
        text = job.caption
        return dict(url=self.url_for(job), blog=self.blog_id(job), title=job.title_or_caption(),
                    title_chars=len(job.title_or_caption()), chars=len(text),
                    tags=job.tags[:20], privacy=job.privacy,
                    link_in_body=bool(job.link and job.link in text))

    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False,
                mode: str = "") -> ChannelResult:
        mode = mode or ("dry" if dry_run else ("live" if allow_publish else "draft"))
        plan = self.plan(job)
        if not plan["blog"]:
            return self._result(Outcome.NEEDS_CONFIG,
                                "티스토리 블로그 ID가 필요하다(--tistory-blog 또는 TISTORY_BLOG)")
        if mode == "dry":
            return self._result(Outcome.DRY_RUN,
                                (f"티스토리 발행 계획: {plan['blog']}.tistory.com · 제목 "
                                 f"{plan['title_chars']}자 · 본문 {plan['chars']}자 · 태그 "
                                 f"{len(plan['tags'])}개 · {job.privacy}"),
                                payload=plan, evidence="dry-run — 브라우저를 열지 않았다")

        outcome, why = self.preflight(job)
        if outcome is not Outcome.OK:
            return self._result(outcome, why)

        with self.page() as page:
            try:
                self._goto(page, plan["url"])
                if self._logged_out(page):
                    return self._result(Outcome.NEEDS_SESSION,
                                        f"티스토리/카카오 로그인 화면이 떴다: {page.url}",
                                        screenshot=self._shot(page, "login"))
                editor = self._editor(page)
                self._first(editor, self.config.title, "fill", value=plan["title"])
                self._fill_editable(editor, self.config.body, job.caption)
                for tag in plan["tags"][:10]:
                    try:
                        self._first(editor, self.config.tags, "fill", value=tag)
                        if hasattr(editor, "press"):
                            editor.press(self.config.tags[0], "Enter")
                    except PublishError:
                        break
                # draft: 남에게 보이지 않는 비공개 글로만 저장한다.
                if mode == "draft" or job.privacy == "private":
                    self._soft(editor, self.config.private, "click")
                elif job.privacy in ("public", "unlisted"):
                    self._soft(editor, self.config.public, "click")
                self._first(page, self.config.publish_open, "click")
                try:
                    self._first(page, self.config.publish_confirm, "click")
                except PublishError:
                    pass  # 완료 버튼이 곧 발행인 편집기도 있다
                marker = self._success_marker(page)
                post_id, url = self._post_ref(page)
                shot = self._shot(page, "published")
                if not (marker or post_id):
                    return ChannelResult(self.name, self.label, Outcome.UNCONFIRMED,
                                         detail="발행 버튼까지 눌렀지만 성공 신호를 못 봤다",
                                         url=page.url, evidence="성공 신호 없음", screenshot=shot)
                return self._success_result(
                    detail=f"티스토리 발행 완료{(' · 화면 신호 ' + marker) if marker else ''}",
                    url=url or page.url, remote_id=post_id,
                    evidence=f"marker={marker or '-'} post={post_id or '-'}", screenshot=shot,
                    payload=dict(plan, post_id=post_id))
            except PublishError as exc:
                return self._result(Outcome.FAILED, str(exc), screenshot=self._shot(page, "error"))

    def _editor(self, page):
        """TinyMCE 는 iframe 안에 있다. frame 이 없으면 page 자체를 쓴다."""
        for name in ("editor", "editor_iframe", "tinymce"):
            try:
                frame = page.frame(name=name) if hasattr(page, "frame") else None
            except Exception:  # noqa: BLE001
                frame = None
            if frame is not None:
                return frame
        return page

    def _success_marker(self, page) -> str:
        body = self._body(page)
        for marker in self.config.success_markers:
            if marker in body:
                return marker
        return ""

    def _post_ref(self, page) -> tuple[str, str]:
        m = POST_ID.search(getattr(page, "url", "") or "")
        if m:
            blog = ""
            host = getattr(page, "url", "")
            hm = re.match(r"https://([^.]+)\.tistory\.com", host)
            if hm:
                blog = hm.group(1)
            url = f"https://{blog}.tistory.com/{m.group(1)}" if blog else host
            return m.group(1), url
        m = POST_ID.search(self._body(page))
        return (m.group(1), "") if m else ("", "")
