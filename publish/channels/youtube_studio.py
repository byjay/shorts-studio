"""유튜브 스튜디오 웹 업로드 — OAuth 토큰이 없을 때 쓰는 브라우저 경로.

공식 Data API(`publish/channels/youtube.py`)가 1순위다. 이 채널은 **토큰이 없거나
동의화면이 테스트 상태로 만료됐을 때** 사람이 로그인해 둔 스튜디오 세션으로
같은 일(업로드·예약·태그·설명 링크·AI 고지)을 한다.

사실 관계(2026-12-01)
- 스튜디오 업로드 화면: https://studio.youtube.com → 만들기 → 동영상 업로드
- 예약 공개는 공개 범위 '예약' + 날짜/시간(KST) 입력으로만 된다.
- 쇼츠는 3분 이내 세로 영상이어야 노출된다(길이는 이 코드가 바꾸지 않는다).
- AI 생성 장면은 '변경된 콘텐츠' 질문에서 예를 골라야 한다(플랫폼 고지).

성공 판정: 게시/예약 완료 대화상자의 문구 + 영상 id(URL). 둘 다 없으면 UNCONFIRMED.
"""
from __future__ import annotations

import os
import re

from ..config_loader import load
from ..http import PublishError
from .base import ChannelResult, Outcome
from .browser import SessionBrowserChannel, require_video

VIDEO_ID = re.compile(r"(?:youtu\.be/|/video/|v=)([A-Za-z0-9_-]{6,})")

DEFAULTS = {
    "create": ["#create-icon", "ytcp-button#create-icon"],
    "create_menu": ["tp-yt-paper-item:has-text('동영상 업로드')", "#text-item-0",
                    "text=동영상 업로드"],
    "file_input": ["input[type=file]"],
    "dialog": ["ytcp-uploads-dialog", "#dialog"],
    "title": ["div#textbox[contenteditable='true']", "#textbox", "ytcp-social-suggestions-textbox #textbox"],
    "description": ["div#textbox[contenteditable='true']:nth-of-type(2)",
                    "ytcp-textarea#description-textarea #textbox",
                    "div#description-textarea div#textbox"],
    "tags_open": ["#toggle-button", "ytcp-button#toggle-button"],
    "tags_input": ["input[aria-label*='태그']", "#tags-container input", "ytcp-form-input-container input"],
    "thumbnail": ["#file-loader", "input#file-loader"],
    "kids_not": ["tp-yt-paper-radio-button[name='VIDEO_MADE_FOR_KIDS_NOT_MFK']"],
    "next": ["#next-button", "ytcp-button#next-button"],
    "visibility_public": ["tp-yt-paper-radio-button[name='PUBLIC']"],
    "visibility_unlisted": ["tp-yt-paper-radio-button[name='UNLISTED']"],
    "visibility_private": ["tp-yt-paper-radio-button[name='PRIVATE']"],
    "visibility_schedule": ["tp-yt-paper-radio-button[name='SCHEDULE']"],
    "schedule_date": ["#input-1 input", "ytcp-datetime-picker #input-1 input"],
    "schedule_time": ["#input-2 input", "ytcp-datetime-picker #input-2 input"],
    "altered_yes": ["tp-yt-paper-radio-button[name='ALTERED_CONTENT_YES']"],
    "done": ["#done-button", "ytcp-button#done-button"],
    "video_link": ["a[href*='youtu.be/']", "a[href*='/video/']"],
    "success_markers": ["동영상 게시됨", "게시 예약됨", "동영상이 게시", "예약됨",
                        "Video published", "Scheduled"],
}

# 업로드 후 고정 댓글(쇼핑 링크 안내). 시청 화면에서만 가능하다.
PIN_DEFAULTS = {
    "comment_box": ["#placeholder-area", "ytd-comment-simplebox-renderer #placeholder-area"],
    "comment_input": ["#contenteditable-root", "ytd-comment-simplebox-renderer #contenteditable-root"],
    "submit": ["#submit-button", "ytd-comment-simplebox-renderer #submit-button"],
    "pin_menu": ["#button", "ytd-comment-engagement-bar #button"],
    "pin_item": ["tp-yt-paper-item:has-text('고정')", "text=고정"],
}


class YouTubeStudioChannel(SessionBrowserChannel):
    name = "youtube_studio"
    label = "YouTube 스튜디오(웹)"
    needs_video = True
    session_channel = "youtube_studio"
    home_url = "https://studio.youtube.com"

    def __init__(self, page_factory=None, session_path: str | None = None,
                 headless: bool = True, timeout_ms: int = 120_000, config=None,
                 pin_comment: bool = True):
        super().__init__(page_factory=page_factory, session_path=session_path,
                         headless=headless, timeout_ms=timeout_ms,
                         config=config or load(self.name, url=self.home_url, defaults=DEFAULTS))
        self.pin_config = load(self.name + "_pin", defaults=PIN_DEFAULTS)
        self.pin_comment = pin_comment

    # -- 계획 ----------------------------------------------------------
    def plan(self, job) -> dict:
        caption = job.caption_for("youtube")
        title = job.title_or_caption()[:100]
        return dict(url=(job.extra or {}).get("studio_url") or self.home_url + "/channel/videos/upload",
                    title=title, title_chars=len(title), description_chars=len(caption),
                    tags=job.tags_for("youtube")[:30], privacy=job.privacy,
                    schedule=job.scheduled_at, synthetic=bool(job.synthetic),
                    thumbnail=job.image_url, pinned_comment=bool(self.pin_comment and job.link),
                    video=job.video)

    # -- 본문 ----------------------------------------------------------
    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False,
                mode: str = "") -> ChannelResult:
        mode = mode or ("dry" if dry_run else ("live" if allow_publish else "draft"))
        plan = self.plan(job)
        # draft: 공개하지 않고 비공개로만 올린다(스튜디오의 정상 경로).
        privacy = "private" if mode == "draft" else job.privacy
        if mode == "dry":
            return self._result(
                Outcome.DRY_RUN,
                (f"스튜디오 업로드 계획: 제목 {plan['title_chars']}자 · 설명 "
                 f"{plan['description_chars']}자 · 태그 {len(plan['tags'])}개 · "
                 f"{'예약 ' + job.scheduled_at if job.scheduled_at else '공개범위 ' + job.privacy}"
                 + (" · AI 고지 ON" if job.synthetic else "")
                 + (" · 고정댓글(링크)" if plan["pinned_comment"] else "")),
                payload=plan, evidence="dry-run — 브라우저를 열지 않았다")

        outcome, why = require_video(job)
        if outcome is not Outcome.OK:
            return self._result(outcome, why)
        outcome, why = self.preflight(job)
        if outcome is not Outcome.OK:
            return self._result(outcome, why)

        with self.page() as page:
            try:
                self._goto(page, plan["url"])
                if self._logged_out(page):
                    return self._result(Outcome.NEEDS_SESSION,
                                        f"스튜디오 로그인 화면이 떴다: {page.url} "
                                        "— 세션을 새로 저장해야 한다",
                                        screenshot=self._shot(page, "login"))
                self._soft(page, self.config.create, "click")
                self._soft(page, self.config.create_menu, "click")
                self._first(page, self.config.file_input, "file", value=job.video)
                # 파일 선택 뒤 편집 대화상자가 뜬다(업로드·검사에 시간이 걸린다).
                self._wait_selector(page, self.config.dialog, timeout=60_000)
                self._first(page, self.config.title, "fill", value=plan["title"])
                self._fill_editable(page, self.config.description, job.caption_for("youtube"))
                if plan["tags"]:
                    if self._soft(page, self.config.tags_open, "click"):
                        self._first(page, self.config.tags_input, "fill",
                                    value=",".join(plan["tags"]))
                if job.image_url and os.path.exists(job.image_url):
                    self._soft(page, self.config.thumbnail, "file", value=job.image_url)
                self._soft(page, self.config.kids_not, "click")
                for _ in range(3):
                    self._soft(page, self.config.next, "click")
                if job.scheduled_at:
                    self._soft(page, self.config.visibility_schedule, "click")
                    self._fill_schedule(page, job.scheduled_at)
                else:
                    selector = {"public": self.config.visibility_public,
                                "unlisted": self.config.visibility_unlisted,
                                "private": self.config.visibility_private}.get(
                                    privacy, self.config.visibility_public)
                    self._soft(page, selector, "click")
                if job.synthetic:
                    self._soft(page, self.config.altered_yes, "click")
                self._soft(page, self.config.done, "click")
                marker = self._success_marker(page)
                video_id, video_url = self._video_ref(page)
                shot = self._shot(page, "done")
                if not (marker or video_id):
                    return ChannelResult(self.name, self.label, Outcome.UNCONFIRMED,
                                         detail=("게시/예약 버튼까지 눌렀지만 성공 문구·영상 id를 "
                                                 "못 봤다 — 스튜디오에서 확인 필요"),
                                         url=page.url, evidence="성공 신호 없음", screenshot=shot)
                pin = self._try_pin_comment(page, job, video_id) if (
                    self.pin_comment and job.link and video_id) else "skipped"
                detail = (f"스튜디오 {'예약' if job.scheduled_at else ('비공개 업로드' if mode == 'draft' else '게시')} 완료"
                          + (f" · 화면 신호 '{marker}'" if marker else "")
                          + f" · 고정댓글 {pin}")
                return self._success_result(detail=detail, url=video_url or page.url,
                                            remote_id=video_id,
                                            evidence=(f"studio marker={marker or '-'} "
                                                      f"video_id={video_id or '-'} pin={pin}"),
                                            screenshot=shot,
                                            payload=dict(plan, pinned_comment=pin))
            except PublishError as exc:
                return self._result(Outcome.FAILED, str(exc), screenshot=self._shot(page, "error"))

    # -- 세부 ----------------------------------------------------------
    def _fill_schedule(self, page, when: str) -> None:
        """'2026-12-02 09:00' → 날짜·시간 칸. 형식이 다르면 사람이 고친다(스크린샷)."""
        m = re.match(r"\s*(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})", str(when))
        if not m:
            return
        self._soft(page, self.config.schedule_date, "fill", value=m.group(1))
        self._soft(page, self.config.schedule_time, "fill", value=m.group(2))

    def _success_marker(self, page) -> str:
        body = self._body(page)
        for marker in self.config.success_markers:
            if marker in body:
                return marker
        return ""

    def _video_ref(self, page) -> tuple[str, str]:
        for selector in self.config.video_link:
            try:
                href = page.get_attribute(selector, "href")
            except Exception:  # noqa: BLE001
                href = ""
            if href:
                m = VIDEO_ID.search(href)
                if m:
                    return m.group(1), f"https://youtu.be/{m.group(1)}"
        m = VIDEO_ID.search(getattr(page, "url", "") or "")
        if m:
            return m.group(1), f"https://youtu.be/{m.group(1)}"
        m = VIDEO_ID.search(self._body(page))
        return (m.group(1), f"https://youtu.be/{m.group(1)}") if m else ("", "")

    def _try_pin_comment(self, page, job, video_id: str) -> str:
        """게시된 영상에 링크 댓글을 달고 고정한다(실패는 'not_confirmed'로만 남긴다)."""
        text = (job.extra or {}).get("pinned_comment") or (
            f"가격표·품번은 프로필 링크에서 확인하세요 → {job.link}")
        try:
            self._goto(page, f"https://www.youtube.com/watch?v={video_id}")
            self._soft(page, self.pin_config.comment_box, "click")
            self._fill_editable(page, self.pin_config.comment_input, text)
            self._first(page, self.pin_config.submit, "click")
            self._wait_text(page, text[:20], timeout=6_000)
            if self._soft(page, self.pin_config.pin_menu, "click"):
                if not self._soft(page, self.pin_config.pin_item, "click"):
                    return "not_confirmed"
            return "ok"
        except Exception:  # noqa: BLE001 — 댓글 실패가 게시 성공을 뒤집지 않는다
            return "not_confirmed"
