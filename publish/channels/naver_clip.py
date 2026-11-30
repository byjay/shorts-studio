"""네이버 클립 업로더 — 공식 API가 없어 클립 크리에이터 웹을 저장 세션으로 조작한다.

사실 관계(2026-11-30)
- 클립 크리에이터 PC 웹: https://clipcreators.naver.com/web (2026-08부터 3분 초과 영상도 업로드)
- 본문 3,000자·해시태그 5개·카테고리 선택·공개/비공개·AI 활용·광고·협찬 설정
- 임시저장은 PC 웹 30일 보관(앱과 연동 안 됨)
- 공식 업로드 API 없음

동작 순서
    업로드 → 파일 선택 → 본문 입력 → (카테고리) → 광고·협찬 ON → (AI 활용 ON)
    → mode=draft면 '임시저장', mode=live면 '등록' + 확인

성공은 화면 문구로만 판정한다. 못 보면 UNCONFIRMED와 스크린샷을 남긴다.
"""
from __future__ import annotations

from ..http import PublishError
from .base import ChannelResult, Outcome
from .naver_base import BrowserChannel, NaviConfig, require_video


class NaverClipChannel(BrowserChannel):
    name = "naver_clip"
    label = "네이버 클립"

    def __init__(self, page_factory=None, session_path: str | None = None,
                 headless: bool = True, timeout_ms: int = 60_000,
                 config: NaviConfig | None = None):
        super().__init__(page_factory, session_path, headless, timeout_ms, config)

    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False,
                mode: str = "") -> ChannelResult:
        mode = mode or ("dry" if dry_run else ("live" if allow_publish else "draft"))
        caption = job.caption_for("naver_clip")
        plan = {"url": self.config.url, "video": job.video, "chars": len(caption),
                "mode": mode, "category": job.naver_clip_category,
                "ad_disclosure": "광고・협찬 ON" if job.link else "OFF(제휴 링크 없음)",
                "ai_toggle": bool(job.synthetic)}
        if len(caption) > 3000:
            return self._result(Outcome.FAILED, f"클립 본문 {len(caption)}자 — 한도 3,000자")
        if mode == "dry":
            note = "" if self.session_path else " (세션 없음 — 실제 실행 전 NAVER_SESSION 필요)"
            return self._result(Outcome.DRY_RUN,
                                f"업로드 계획: {job.video} · 본문 {len(caption)}자 · "
                                f"{plan['ad_disclosure']} · {'임시저장' if mode == 'dry' else ''}{note}",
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
                    return self._result_from_page(page, mode, "live", "등록 시도")
                self._first(page, self.config.draft_button, "click")
                return self._result_from_page(page, mode, "draft", "임시저장 시도")
            except PublishError as exc:
                return self._result(Outcome.FAILED, str(exc),
                                    screenshot=self._shot(page, "error"))
