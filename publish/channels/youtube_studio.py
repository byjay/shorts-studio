"""유튜브 스튜디오 웹 업로드 — OAuth 토큰이 없을 때 쓰는 브라우저 경로.

공식 Data API(`publish/channels/youtube.py`)가 1순위다. 이 채널은 **토큰이 없거나
동의화면이 테스트 상태로 만료됐을 때** 사람이 로그인해 둔 스튜디오 세션으로
같은 일(업로드·예약·태그·설명 링크·AI 고지·고정댓글)을 한다.

사실 관계(2026-12-01)
- 스튜디오 업로드 화면: https://studio.youtube.com → 만들기 → 동영상 업로드
- 예약 공개는 공개 범위 '예약' + 날짜/시간(KST) 입력으로만 된다.
- 쇼츠는 3분 이내 세로 영상이어야 노출된다(길이는 이 코드가 바꾸지 않는다).
- AI 생성 장면은 '변경된 콘텐츠' 질문에서 예를 골라야 한다(플랫폼 고지).

고정댓글(2026-12-03)
- 업로드 성공 직후 시청 화면으로 이동해 **제품 링크 댓글을 달고 고정**한다.
- 고정은 화면 조작만 가능하다(Data API 에 없음). 확인 신호(고정 해제/고정됨)를
  못 보면 성공이라고 쓰지 않고 state/pin_queue.json 에 남긴다.

성공 판정: 게시/예약 완료 대화상자의 문구 + 영상 id(URL). 둘 다 없으면 UNCONFIRMED.
"""
from __future__ import annotations

import os
import re

from .. import pin_queue
from ..affiliate import link_present, pinned_comment_text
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
# '{probe}' 는 댓글 본문 앞부분으로 바꿔 넣는다(그 댓글 칸 안에서만 누르기 위해).
PIN_DEFAULTS = {
    "comment_box": ["#placeholder-area", "ytd-comment-simplebox-renderer #placeholder-area"],
    "comment_input": ["#contenteditable-root", "ytd-comment-simplebox-renderer #contenteditable-root"],
    "submit": ["#submit-button", "ytd-comment-simplebox-renderer #submit-button"],
    # 고정 버튼이 댓글 줄에 바로 있는 UI
    "pin_direct": ["ytd-comment-thread-renderer:has-text('{probe}') #pin-button",
                   "ytd-comment-thread-renderer:has-text('{probe}') button[aria-label*='고정']",
                   "ytd-comment-thread-renderer:has-text('{probe}') button:has-text('고정')"],
    # ⋮ 메뉴 안에 있는 UI
    "pin_menu": ["ytd-comment-thread-renderer:has-text('{probe}') ytd-menu-renderer #button",
                 "ytd-comment-thread-renderer:has-text('{probe}') #button"],
    "pin_item": ["tp-yt-paper-item:has-text('고정')",
                 "ytd-menu-service-item-renderer:has-text('고정')",
                 "text=고정",
                 "tp-yt-paper-item:has-text('Pin')",
                 "text=Pin"],
    # 고정이 실제로 됐을 때만 화면에 나오는 신호
    "pinned_markers": ["고정 해제", "고정됨", "고정된 댓글", "Pinned by", "Unpin"],
}

PIN_LABEL = pin_queue.STATUS_LABEL


def _probe(text: str, link: str = "") -> str:
    """댓글 칸을 찾는 데 쓸 본문 앞부분(따옴표·줄바꿈 제거)."""
    for candidate in (link, text):
        first = str(candidate or "").replace("\n", " ").replace("'", " ").replace('"', " ")
        first = re.sub(r"\s+", " ", first).strip()
        if len(first) >= 8:
            return first[:40]
    return ""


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
        caption = job.description_for("youtube")
        title = job.title_or_caption()[:100]
        return dict(url=(job.extra or {}).get("studio_url") or self.home_url + "/channel/videos/upload",
                    title=title, title_chars=len(title), description_chars=len(caption),
                    link_in_description=link_present(caption, job.link),
                    description=caption,
                    tags=job.tags_for("youtube")[:30], privacy=job.privacy,
                    schedule=job.scheduled_at, synthetic=bool(job.synthetic),
                    thumbnail=job.image_url, pinned_comment=bool(self.pin_comment and job.link),
                    pinned_comment_text=pinned_comment_text(job) if job.link else "",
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
                 + (f" · 설명란 링크 {'포함' if plan['link_in_description'] else '없음'}")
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
                self._fill_editable(page, self.config.description, plan["description"])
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
                if self.pin_comment and video_id and job.link:
                    if job.scheduled_at or privacy == "private":
                        # 비공개·예약 영상은 댓글 불가 → 공개 후 재시도 큐로
                        pin = "waiting_public"
                        pin_queue.record_failure(
                            video_id, text=pinned_comment_text(job),
                            job=getattr(job, "id", ""), status="waiting_public",
                            detail="비공개/예약 영상 — 공개 후 publish_all.py pin --all")
                    else:
                        pin = self._try_pin_comment(page, job, video_id)
                elif self.pin_comment and video_id:
                    pin = "no_link"
                else:
                    pin = "skipped"
                detail = (f"스튜디오 {'예약' if job.scheduled_at else ('비공개 업로드' if mode == 'draft' else '게시')} 완료"
                          + (f" · 화면 신호 '{marker}'" if marker else "")
                          + (f" · 설명란 링크 {'포함' if plan['link_in_description'] else '없음'}")
                          + f" · 고정댓글 {PIN_LABEL.get(pin, pin)}")
                return self._success_result(detail=detail, url=video_url or page.url,
                                            remote_id=video_id,
                                            evidence=(f"studio marker={marker or '-'} "
                                                      f"video_id={video_id or '-'} pin={pin}"),
                                            screenshot=shot,
                                            payload=dict(plan, pin=pin,
                                                         pinned_comment_result=PIN_LABEL.get(pin, pin)))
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

    def _selectors(self, name: str, text: str, link: str = "") -> list[str]:
        probe = _probe(text, link)
        rows = self.pin_config.get(name) or []
        return [str(row).replace("{probe}", probe) for row in rows]

    def _pin_label(self, page, selectors) -> str:
        """그 댓글의 고정 버튼이 '해제' 상태인지 — 다른 댓글 고정과 섞이지 않게."""
        for selector in selectors or []:
            try:
                label = str(page.get_attribute(selector, "aria-label") or "")
            except Exception:  # noqa: BLE001
                continue
            if any(key in label for key in ("해제", "Unpin")):
                return "pinned"
        return ""

    def _body_has_any(self, page, markers) -> str:
        body = self._body(page)
        for marker in markers:
            if marker and marker in body:
                return marker
        for marker in markers:
            try:
                page.wait_for_selector(f"text={marker}", timeout=1_500)
                return marker
            except Exception:  # noqa: BLE001
                continue
        return ""

    def apply_pin(self, page, video_id: str, text: str, *, post: bool = True,
                  link: str = "") -> dict:
        """시청 화면에서 (필요하면) 댓글을 달고 고정한다. 상태 dict 를 돌려준다.

        comment_posted: 재시도 때 같은 댓글을 또 쓰지 않도록 '댓글이 있는지'를 사실대로 답는다.
        """
        def result(status: str, detail: str, posted: bool) -> dict:
            return {"status": status, "detail": detail, "comment_posted": bool(posted)}

        posted = not post                 # pin 만 하라는 요청 = 댓글은 이미 있다는 뜻
        self._goto(page, f"https://www.youtube.com/watch?v={video_id}")
        if self._logged_out(page):
            return result("no_session",
                          f"시청 화면에서 로그인으로 튕겼다: {getattr(page, 'url', '')}", False)
        if post:
            if not self._soft(page, self.pin_config.comment_box, "click"):
                return result("no_comment_box",
                              "시청 화면에서 댓글창을 못 찾았다(비공개·예약 영상이거나 UI 변경)", False)
            try:
                self._fill_editable(page, self.pin_config.comment_input, text)
            except PublishError as exc:
                return result("post_failed", f"댓글 입력 실패: {exc}"[:300], False)
            if not self._soft(page, self.pin_config.submit, "click"):
                return result("post_failed", "댓글 등록 버튼을 못 눌렀다", False)
            markers = [m for m in (link, pinned_comment_text_probe(text)) if m]
            spotted = self._body_has_any(page, markers)
            if not spotted:
                return result("post_failed", "등록을 눌렀지만 댓글이 화면에 나타나지 않았다", False)
            posted = True

        # ① 댓글 줄에 바로 있는 고정 버튼 — 이미 고정이면 누르지 않는다(해제 방지)
        direct = self._selectors("pin_direct", text, link)
        if self._pin_label(page, direct):
            return result("pinned", "이미 고정된 댓글(버튼 라벨 '해제')", posted)
        if self._soft(page, direct, "click"):
            pass
        else:
            # ② ⋮ 메뉴 → 고정
            if not self._soft(page, self._selectors("pin_menu", text, link), "click"):
                return result("posted_not_pinned", "댓글의 ⋮ 메뉴를 못 찾았다", posted)
            if not self._soft(page, self._selectors("pin_item", text, link), "click"):
                return result("posted_not_pinned", "'고정' 메뉴 항목을 못 찾았다(UI 언어 확인)", posted)

        confirmed = self._pin_label(page, direct) or self._body_has_any(page, self.pin_config.pinned_markers)
        if confirmed:
            return result("pinned", f"화면 신호 '{confirmed}'", posted)
        return result("posted_not_pinned",
                      "고정을 눌렀지만 '고정 해제/고정됨' 신호를 못 봤다", posted)

    def _try_pin_comment(self, page, job, video_id: str) -> str:
        """게시된 영상에 링크 댓글을 달고 고정한다(실패는 큐에 남긴다)."""
        if not job.link:
            return "no_link"
        text = pinned_comment_text(job)
        result = self.apply_pin(page, video_id, text, post=True, link=job.link)
        status = str(result.get("status") or "posted_not_pinned")
        if status != "pinned":
            pin_queue.record_failure(video_id, text=text, job=getattr(job, "id", ""),
                                     status=status, detail=str(result.get("detail") or ""),
                                     comment_posted=bool(result.get("comment_posted")))
        return status


def pinned_comment_text_probe(text: str) -> str:
    """댓글이 화면에 올라왔는지 볼 때 쓰는 앞부분."""
    first = str(text or "").replace("\n", " ").strip()
    return first[:24]


def pin_comment_with_session(video_id: str, text: str, *, session_path: str | None = None,
                             headless: bool = True, page_factory=None,
                             post: bool = False, link: str = "") -> dict:
    """저장된 스튜디오 세션으로 (댓글 작성+)고정만 한다 — API 경로의 후속 처리.

    post=True  : 화면에서 댓글을 새로 쓰고 고정
    post=False : API로 이미 단 댓글을 찾아 고정만
    """
    if not video_id:
        return {"status": "no_video", "detail": "영상 id 없음"}
    channel = YouTubeStudioChannel(page_factory=page_factory, session_path=session_path,
                                   headless=headless)
    if page_factory is None:
        state = channel.session_state()
        if not state.get("exists") or state.get("expired"):
            return {"status": "no_session",
                    "detail": state.get("note", "") + " · " + (
                        "python publish_all.py session export --channel youtube_studio")}
    try:
        with channel.page() as page:
            return channel.apply_pin(page, video_id, text, post=post, link=link)
    except Exception as exc:  # noqa: BLE001
        return {"status": "posted_not_pinned",
                "detail": f"화면 조작 실패: {type(exc).__name__}: {exc}"[:300]}
