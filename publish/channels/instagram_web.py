"""인스타그램 웹 — **자동 업로드·게시는 하지 않는다**(checkpoint 계정) + 게시 후 댓글·고정.

자동 게시를 하지 않는 이유
`@gisaclub` 은 로그인 checkpoint(2차 확인)에 걸린 이력이 있다. 자동으로 풀려고 하면
계정이 잠길 수 있고, 잠긴 계정은 되돌릴 수 없다. 그래서 `publish()` 는 언제나 SKIPPED 이고
사람이 앱에서 직접 게시하도록 `human_tasks` 에 남긴다(정책: `publish/policy.py`).

대신 이 파일이 하는 일 — **게시된 릴스에 링크 댓글 + 고정**
    python publish_all.py comment --channel instagram_web \
        --url https://www.instagram.com/reel/XXXX/ --slug cp-p0084
- 저장 세션(`state/sessions/instagram.json`, `INSTAGRAM_SESSION`)이 있어야 한다.
  세션이 없거나 만료면 로그인을 **시도하지 않고** `no_session` 으로 큐에 남긴다.
- 댓글: 화면에서 댓글창을 찾아 '대가성 문구 + 제품 단축 링크'를 쓴다.
- 고정: 댓글 ⋮ 메뉴에 '고정'이 있으면 누른다.
  **사실(2026-12 확인): 인스타그램의 댓글 고정은 모바일 앱에만 있다.** PC 웹에는 고정
  메뉴가 없다(Instagram 고객센터·2026년 실측 기사 다수). 그래서 웹 실행의 정상 결과는
  '댓글 작성됨 · 고정 메뉴 없음(no_pin_ui)' 이고, 그 건은 사람이 앱에서 1번 고정하도록
  `state/pin_queue.json` + `human_tasks` 에 남는다. 성공이라고 쓰지 않는다.
"""
from __future__ import annotations

from ..affiliate import comment_text, missing_link_note
from .base import ChannelResult, Outcome
from .browser import SessionBrowserChannel
from .comment_pin import CommentPinMixin, CommentPinPlan, post_id_from_url


def instagram_plan() -> CommentPinPlan:
    """인스타그램 웹 댓글·고정 셀렉터(2026-12 화면 기준 후보)."""
    return CommentPinPlan(
        comment_open=["button:has-text('댓글')", "svg[aria-label='댓글']"],
        comment_box=["textarea[aria-label*='댓글']", "textarea[placeholder*='댓글']",
                     "textarea[aria-label*='comment' i]", "form textarea"],
        comment_submit=["button:has-text('게시')", "div[role='button']:has-text('게시')",
                        "button:has-text('Post')"],
        pin_menu=["div:has-text('{probe}') button[aria-label*='더 보기']",
                  "div:has-text('{probe}') button[aria-label*='More options']"],
        pin_item=["div[role='button']:has-text('고정')", "text=댓글 고정",
                  "div[role='button']:has-text('Pin comment')", "text=Pin"],
        pin_confirm=["button:has-text('고정')", "button:has-text('Pin')"],
        pinned_markers=["고정됨", "Pinned", "고정 해제", "Unpin"],
    )


class InstagramWebChannel(CommentPinMixin, SessionBrowserChannel):
    name = "instagram_web"
    label = "Instagram 릴스(웹)"
    needs_video = True
    session_channel = "instagram"

    def comment_pin_plan(self) -> CommentPinPlan:
        return instagram_plan()

    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False,
                mode: str = "") -> ChannelResult:
        # 업로드는 하지 않는다. 대신 '올린 뒤 할 일'을 숨기지 않고 같이 말한다.
        reel_url = str((job.extra or {}).get("ig_reel_url") or "")
        detail = ("@gisaclub checkpoint 계정 — 자동 게시를 시도하지 않는다. "
                  "사람이 앱에서 직접 게시한다.")
        if job.link:
            detail += (" 게시가 끝나면 `python publish_all.py comment --channel instagram_web "
                       f"--url <릴스 주소> --slug {job.go_slug or '<slug>'}` 로 같은 댓글·고정을 "
                       "시도할 수 있다(고정은 앱에서만 된다).")
            if reel_url:
                detail += f" 이미 올린 릴스 주소가 job 에 있다: {reel_url}"
        return ChannelResult(
            self.name, self.label, Outcome.SKIPPED,
            detail=detail,
            human_kind="checkpoint",
            human_action=("인스타그램 앱에서 @gisaclub 로그인 → checkpoint 해제 후 같은 영상·캡션을 "
                          "직접 게시(또는 세션 새로 저장 후 PUBLISH_ALLOW_CHECKPOINT=instagram)"),
            evidence="policy: publish/policy.py CHECKPOINTS['instagram']")

    # -- 게시 후 댓글·고정 -------------------------------------------------
    def attach_comment_and_pin_reel(self, job, reel_url: str, *, queue: bool = True) -> dict:
        """이미 게시된 릴스(job 의 영상)에 링크 댓글·고정을 시도한다."""
        text = comment_text(job, self.name)
        if not job.link:
            return {"text": text, "link": False, "comment": "no_link", "pin": "no_link",
                    "detail": missing_link_note(job), "post_url": reel_url,
                    "post_id": post_id_from_url(reel_url), "comment_id": ""}
        return self.attach_by_url(reel_url, text, job.link, job_id=getattr(job, "id", ""),
                                  queue=queue)
