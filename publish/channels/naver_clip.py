"""네이버 클립 업로더 — 공식 API가 없어 클립 크리에이터 웹을 저장 세션으로 조작한다.

사실 관계(2026-11-30, 2026-12-03 확인)
- 클립 크리에이터 PC 웹: https://clipcreators.naver.com/web (2026-08부터 3분 초과 영상도 업로드)
- 본문 3,000자·해시태그 5개·카테고리 선택·공개/비공개·AI 활용·광고·협찬 설정
- 임시저장은 PC 웹 30일 보관(앱과 연동 안 됨) · 공식 업로드 API 없음
- 브랜드 커넥트(쇼핑 커넥트) 가이드: 클립 본문 첫 부분에 `[광고]`, **첫 고정댓글에 대가성 문구**.
  (2025-12부터 쇼핑 커넥트 태그 시 [광고] 자동 표시)
- **댓글 고정(PICK)은 네이버 앱 → 클립 탭 → 검색으로 진입했을 때만** 보인다. PC 웹·클립
  화면의 댓글 메뉴에는 수정·삭제만 있다(2026-12 확인: 클립 크리에이터 가이드·사용자 실측).
  그래서 PC 웹 자동화의 정상 결과는 '댓글 작성됨 · 고정 메뉴 없음(no_pin_ui)' 이고,
  그 건은 사람이 앱에서 PICK 하도록 `state/pin_queue.json` + `human_tasks` 에 남는다.

동작 순서
    업로드 → 파일 선택 → 본문 입력 → (카테고리) → 광고·협찬 ON → (AI 활용 ON)
    → mode=draft면 '임시저장', mode=live면 '등록' + 확인
    → (live 성공 시) 클립 주소를 찾아 링크 댓글 작성 → 고정(PICK) 시도 → 실패는 큐로

성공은 화면 문구로만 판정한다. 못 보면 UNCONFIRMED와 스크린샷을 남긴다.
"""
from __future__ import annotations

from ..affiliate import comment_text, missing_link_note
from ..http import PublishError
from .base import ChannelResult, Outcome
from .comment_pin import CommentPinMixin, CommentPinPlan, plan_from
from .naver_base import BrowserChannel, NaviConfig, require_video


class NaverClipChannel(CommentPinMixin, BrowserChannel):
    name = "naver_clip"
    label = "네이버 클립"

    def __init__(self, page_factory=None, session_path: str | None = None,
                 headless: bool = True, timeout_ms: int = 60_000,
                 config: NaviConfig | None = None):
        super().__init__(page_factory, session_path, headless, timeout_ms, config)

    def comment_pin_plan(self) -> CommentPinPlan:
        """댓글·고정 셀렉터는 `publish/config/channels.json` 의 naver_clip 항목에서 온다."""
        return plan_from(self.config)

    def _result_from_page(self, page, mode: str, tag: str, detail: str) -> ChannelResult:
        """live 판정은 '임시저장' 버튼 이름을 성공으로 오해하지 않게 별도 표식을 쓴다."""
        if mode != "live":
            return super()._result_from_page(page, mode, tag, detail)
        marker = self._success_seen(page, getattr(self.config, "live_markers", None)
                                    or ["등록되었습니다"])
        shot = self._shot(page, tag)
        if marker:
            return ChannelResult(self.name, self.label, Outcome.OK,
                                 detail=f"{detail} · 화면 신호 '{marker}'",
                                 url=page.url, evidence=f"screen marker '{marker}' at {page.url}",
                                 screenshot=shot)
        return ChannelResult(self.name, self.label, Outcome.UNCONFIRMED,
                             detail=detail + " · 성공 신호를 못 봤다(화면 확인 필요)",
                             url=page.url, evidence="성공 신호 없음", screenshot=shot)

    # -- 게시 후 댓글·고정 -------------------------------------------------
    def _clip_url(self, page) -> str:
        """등록 직후 화면에서 클립 주소를 찾는다(못 찾으면 빈 문자열 — 지어내지 않는다)."""
        url = str(getattr(page, "url", "") or "")
        if "/v/" in url or "clip.naver.com" in url:
            return url
        for selector in (getattr(self.config, "clip_link", None) or []):
            try:
                href = page.get_attribute(selector, "href")
            except Exception:  # noqa: BLE001
                href = ""
            href = str(href or "")
            if "/v/" in href or "clip.naver.com" in href:
                return href if href.startswith("http") else f"https://clipcreators.naver.com{href}"
        return ""

    def _attach_after_publish(self, page, job) -> dict:
        """등록 확인 뒤 댓글·고정. 실패는 큐에 남기고 발행 결과는 뒤집지 않는다."""
        text = comment_text(job, self.name)
        if not job.link:
            return {"text": text, "link": False, "comment": "no_link", "pin": "no_link",
                    "comment_id": "", "detail": missing_link_note(job), "post_url": "",
                    "post_id": ""}
        clip_url = self._clip_url(page)
        if not clip_url:
            info = self.attach_comment_and_pin(page, post_url="", text=text, link=job.link,
                                                job_id=getattr(job, "id", ""))
            info["detail"] = ("등록은 됐지만 클립 주소를 화면에서 못 읽어 댓글을 달지 못했다. "
                              "콘텐츠 목록에서 주소를 확인해 `publish_all.py comment` 로 다시 실행.")
            return info
        try:
            if str(getattr(page, "url", "")) != clip_url:
                self._goto(page, clip_url)
            if self._logged_out(page):
                return self._queue_no_session(clip_url, text, job,
                                              f"클립 화면에서 로그인으로 튕겼다: {page.url}")
        except Exception as exc:  # noqa: BLE001 — 댓글 단계 실패가 등록을 뒤집지 않는다
            return self._queue_no_session(clip_url, text, job,
                                          f"클립 화면을 열지 못했다: {type(exc).__name__}: {exc}"[:300])
        return self.attach_comment_and_pin(page, post_url=clip_url, text=text, link=job.link,
                                            job_id=getattr(job, "id", ""))

    def _queue_no_session(self, clip_url: str, text: str, job, detail: str) -> dict:
        """클립 화면에서 세션이 죽었을 때 — 다시 시도할 수 있게 큐에 남긴다."""
        from .. import pin_queue

        pin_queue.record_failure("", text=text, job=getattr(job, "id", ""), channel=self.name,
                                 status="no_session", detail=detail, url=clip_url)
        return {"text": text, "link": True, "comment": "no_session", "pin": "no_session",
                "comment_id": "", "post_url": clip_url, "post_id": "", "detail": detail}

    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False,
                mode: str = "") -> ChannelResult:
        from ..pin_queue import STATUS_LABEL

        mode = mode or ("dry" if dry_run else ("live" if allow_publish else "draft"))
        caption = job.caption_for("naver_clip")
        planned_comment = comment_text(job, self.name) if job.link else ""
        plan = {"url": self.config.url, "video": job.video, "chars": len(caption),
                "mode": mode, "category": job.naver_clip_category,
                "ad_disclosure": "광고・협찬 ON" if job.link else "OFF(제휴 링크 없음)",
                "ai_toggle": bool(job.synthetic),
                "pinned_comment": planned_comment,
                "comment": "planned" if job.link else "no_link",
                "pin": "planned" if job.link else "no_link",
                "comment_plan": ("등록 직후 링크 댓글 + 고정(PICK) 시도" if job.link
                                 else "제품 링크 없음 — 댓글을 달지 않는다")}
        if len(caption) > 3000:
            return self._result(Outcome.FAILED, f"클립 본문 {len(caption)}자 — 한도 3,000자")
        if mode == "dry":
            note = "" if self.session_path else " (세션 없음 — 실제 실행 전 NAVER_SESSION 필요)"
            return self._result(Outcome.DRY_RUN,
                                f"업로드 계획: {job.video} · 본문 {len(caption)}자 · "
                                f"{plan['ad_disclosure']} · {plan['comment_plan']}{note}",
                                payload=plan, evidence="dry-run — 브라우저를 열지 않았다")

        outcome, why = require_video(job)
        if outcome is not Outcome.OK:
            return self._result(outcome, why)
        outcome, why = self.preflight(job)
        if outcome is not Outcome.OK:
            return self._result(outcome, why)

        with self.page() as page:
            page.goto(self.config.url, wait_until="domcontentloaded")
            if not self._logged_in(page):
                return self._result(Outcome.NEEDS_SESSION,
                                    f"로그인 화면으로 보였다: {page.url} — 세션이 만료됐다",
                                    screenshot=self._shot(page, "login"))
            try:
                self._first(page, self.config.upload, "click")
                self._first(page, self.config.file_input, "file", value=job.video)
                # 업로드 처리 대기: 본문 입력란을 기다린다.
                self._first(page, self.config.text_area, "fill", value=caption)
                if job.naver_clip_category:
                    try:
                        page.click(f"text={job.naver_clip_category}", timeout=5_000)
                    except Exception:  # noqa: BLE001 — 카테고리는 없으면 사람이 고른다
                        pass
                if job.link:
                    try:
                        self._first(page, self.config.ad_toggle, "click")
                    except PublishError:
                        pass  # 토글이 없으면 화면에서 사람이 켠다(스크린샷으로 남는다)
                if job.synthetic:
                    try:
                        self._first(page, self.config.ai_toggle, "click")
                    except PublishError:
                        pass
                if mode == "live":
                    self._first(page, self.config.publish_button, "click")
                    try:
                        self._first(page, self.config.confirm_button, "click")
                    except PublishError:
                        pass
                    result = self._result_from_page(page, mode, "live", "등록 시도")
                    if result.outcome is not Outcome.OK:
                        return result          # 등록 확인 전에는 댓글도 달지 않는다
                    # 등록이 확인된 뒤에만 댓글·고정을 시도한다(임시저장에는 달지 않는다).
                    info = self._attach_after_publish(page, job)
                    label = STATUS_LABEL.get(info["pin"], info["pin"])
                    result.payload = {**(result.payload or {}),
                                      "pinned_comment": info["text"],
                                      "comment": info["comment"],
                                      "comment_id": info.get("comment_id", ""),
                                      "pin": info["pin"], "pin_detail": info.get("detail", ""),
                                      "post_url": info.get("post_url", ""),
                                      "comment_plan": plan["comment_plan"]}
                    result.detail += f" · 고정댓글 {label}"
                    result.evidence += (f" · comment={info['comment']} "
                                        f"pin={info['pin']} queued={'pin_queue' if info['pin'] != 'pinned' else '-'}")
                    return result
                self._first(page, self.config.draft_button, "click")
                return self._result_from_page(page, mode, "draft", "임시저장 시도")
            except PublishError as exc:
                return self._result(Outcome.FAILED, str(exc),
                                    screenshot=self._shot(page, "error"))
