"""댓글 작성 + 고정(핀) — 브라우저 채널이 같은 순서·같은 결과 어휘를 쓰게 하는 한 곳.

왜 따로 두나
- 인스타그램 웹과 네이버 클립은 둘 다 "게시 직후 내 댓글에 제품 링크를 달고, 그 댓글을
  맨 위에 고정"하는 같은 일을 한다. 채널마다 따로 쓰면 한쪽만 큐에 남기거나 한쪽만
  성공이라고 말하게 된다.
- 고정은 플랫폼마다 **가능한 화면이 다르다**(아래 사실 참고). 그래서 '고정 메뉴가 없다'를
  실패로 죽이지 않고, 그 사실을 상태(`no_pin_ui`)로 돌려주고 재시도 큐에 남긴다.

사실 관계(2026-12 확인)
- Instagram: 댓글 고정은 **모바일 앱에만** 있다. PC 웹(instagram.com)에는 댓글 고정 메뉴가
  없다(Instagram 고객센터·2026년 실측 기사 다수). 내 댓글도 2025-09부터 고정 가능.
- 네이버 클립: 댓글 고정(PICK)은 **네이버 앱 → 클립 탭 → 검색으로 진입**했을 때만 보인다.
  클립 크리에이터 PC 웹·일반 클립 화면의 댓글 메뉴에는 수정·삭제만 있다.
- 그래도 셀렉터는 설정 파일에서 고친다 — 플랫폼이 웹에 고정을 열면 코드 수정 없이 따라간다.

상태 어휘는 `pin_queue.STATUS_LABEL` 과 같다: pinned / posted_not_pinned /
no_pin_ui / no_comment_box / post_failed / no_session / no_link / no_post.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .. import pin_queue


@dataclass
class CommentPinPlan:
    """한 채널의 댓글·고정 화면 셀렉터 묶음(`publish/config/channels.json` 으로 덮어쓴다)."""

    comment_open: list[str] = field(default_factory=list)
    comment_box: list[str] = field(default_factory=list)
    comment_submit: list[str] = field(default_factory=list)
    pin_menu: list[str] = field(default_factory=list)
    pin_item: list[str] = field(default_factory=list)
    pin_confirm: list[str] = field(default_factory=list)
    pinned_markers: list[str] = field(default_factory=list)

    def __post_init__(self):
        for name in ("comment_open", "comment_box", "comment_submit", "pin_menu",
                     "pin_item", "pin_confirm", "pinned_markers"):
            if getattr(self, name) is None:
                setattr(self, name, [])


def plan_from(obj, prefix: str = "") -> CommentPinPlan:
    """채널 설정 객체(NaviConfig 등)에서 댓글·고정 셀렉터만 뽑는다."""
    def get(name: str) -> list[str]:
        value = getattr(obj, f"{prefix}{name}", None)
        return [str(v) for v in value] if value else []

    return CommentPinPlan(comment_open=get("comment_open"), comment_box=get("comment_box"),
                          comment_submit=get("comment_submit"), pin_menu=get("pin_menu"),
                          pin_item=get("pin_item"), pin_confirm=get("pin_confirm"),
                          pinned_markers=get("pinned_markers"))


def post_id_from_url(url: str) -> str:
    """게시물 주소에서 id 를 뽑는다(마지막 경로 조각). 못 뽑으면 빈 문자열."""
    path = re.sub(r"[?#].*$", "", str(url or "").rstrip("/"))
    tail = path.rsplit("/", 1)[-1] if "/" in path else ""
    return tail if re.fullmatch(r"[A-Za-z0-9_-]{5,40}", tail or "") else ""


def probe_text(text: str, limit: int = 24) -> str:
    """내 댓글을 화면에서 집어낼 때 쓰는 앞부분(따옴표 등 셀렉터를 깨는 문자는 걷어낸다)."""
    first = str(text or "").replace("\n", " ").strip()
    clean = re.sub(r"[\"'`\\]", "", first)
    return clean[:limit]


class CommentPinMixin:
    """`SessionBrowserChannel` 위에 얹는 댓글·고정 동작(브라우저 채널 공통)."""

    def comment_pin_plan(self) -> CommentPinPlan:      # 채널이 구현
        raise NotImplementedError

    @staticmethod
    def _probed(selectors, text: str) -> list[str]:
        probe = probe_text(text)
        return [str(s).replace("{probe}", probe) for s in (selectors or [])]

    def _spotted(self, page, needles) -> str:
        body = self._body(page)
        for needle in needles:
            if needle and needle in body:
                return needle
        for needle in needles:
            if not needle:
                continue
            try:
                page.wait_for_selector(f"text={needle[:40]}", timeout=4_000)
                return needle
            except Exception:  # noqa: BLE001
                continue
        return ""

    def post_comment_on_page(self, page, text: str, plan: CommentPinPlan) -> dict:
        """댓글 작성. 결과: comment(status)·detail·comment_id(화면에선 없음)."""
        info = {"comment": "skipped", "comment_id": "", "detail": ""}
        if plan.comment_open:
            self._soft(page, self._probed(plan.comment_open, text), "click")
        if not self._soft(page, self._probed(plan.comment_box, text), "click"):
            info.update(comment="no_comment_box",
                        detail="댓글창을 못 찾았다(로그인·UI 변경·댓글 막힘 확인)")
            return info
        try:
            self._fill_editable(page, self._probed(plan.comment_box, text), text)
        except Exception as exc:  # noqa: BLE001 — 입력 실패가 발행 결과를 뒤집지 않는다
            info.update(comment="post_failed", detail=f"댓글 입력 실패: {type(exc).__name__}: {exc}"[:300])
            return info
        if not self._soft(page, self._probed(plan.comment_submit, text), "click"):
            info.update(comment="post_failed", detail="댓글 등록 버튼을 못 눌렀다")
            return info
        # 화면에 실제로 나타났는지 — 본문 앞부분(링크가 든 첫 줄)이 가장 확실한 표식이다.
        # 대가성 문구 줄만 보면 캡션에도 같은 문장이 있어 오탐이 난다.
        spotted = self._spotted(page, [probe_text(text, 40)])
        if not spotted:
            info.update(comment="post_failed",
                        detail="등록을 눌렀지만 댓글이 화면에 나타나지 않았다")
            return info
        info["comment"] = "posted"
        info["detail"] = "화면에서 댓글 확인"
        return info

    def pin_comment_on_page(self, page, plan: CommentPinPlan, text: str = "") -> dict:
        """방금 쓴 내 댓글을 고정한다. 고정 메뉴 자체가 없으면 `no_pin_ui`."""
        info = {"pin": "posted_not_pinned", "detail": ""}
        if not self._soft(page, self._probed(plan.pin_menu, text), "click"):
            info.update(pin="no_pin_ui",
                        detail="댓글 메뉴(⋮)에 고정 항목이 없다 — 이 화면은 고정을 지원하지 않는다")
            return info
        if not self._soft(page, self._probed(plan.pin_item, text), "click"):
            info.update(pin="no_pin_ui",
                        detail="메뉴에 '고정(Pin/PICK)' 항목이 없다 — 앱에서만 되는 기능이다")
            return info
        if plan.pin_confirm:
            self._soft(page, self._probed(plan.pin_confirm, text), "click")
        marker = self._spotted(page, plan.pinned_markers)
        if marker:
            info.update(pin="pinned", detail=f"화면 신호 '{marker}'")
            return info
        info.update(pin="posted_not_pinned", detail="고정을 눌렀지만 '고정됨' 신호를 못 봤다")
        return info

    def attach_comment_and_pin(self, page, *, post_url: str, text: str, link: str,
                               post_id: str = "", job_id: str = "", queue: bool = True,
                               post: bool = True) -> dict:
        """게시 직후: 댓글 작성 → 고정 → (실패는) 재시도 큐. 결과 키는 YouTube 와 같다.

        post=False : 이미 달린 댓글을 찾아 고정만 한다(재시도 때 같은 댓글을 두 번 쓰지 않는다).
        """
        post_id = post_id or post_id_from_url(post_url)
        info = {"text": text, "link": bool(link), "comment": "skipped", "comment_id": "",
                "pin": "skipped", "detail": "", "post_url": post_url, "post_id": post_id}
        if not link:
            info.update(comment="no_link", pin="no_link", detail="제품 링크 없음 — 댓글을 달지 않았다")
            return info
        if not post_url and not post_id:
            info.update(comment="no_post", pin="no_post",
                        detail="게시물 주소·id 를 몰라 댓글을 달 수 없다(화면에서 못 읽음)")
            if queue:
                pin_queue.record_failure(post_id, text=text, job=job_id, channel=self.name,
                                         status="no_post", detail=info["detail"])
            return info

        plan = self.comment_pin_plan()
        if post:
            posted = self.post_comment_on_page(page, text, plan)
            info.update(comment=posted["comment"], comment_id=posted.get("comment_id", ""))
            notes = [posted.get("detail", "")] if posted.get("detail") else []
        else:
            posted = {"comment": "skipped", "detail": "이미 달린 댓글로 보고 고정만 시도"}
            notes = []
        if posted["comment"] == "posted" or (not post and posted["comment"] == "skipped"):
            pinned = self.pin_comment_on_page(page, plan, text)
            info["pin"] = pinned["pin"]
            if pinned.get("detail"):
                notes.append(pinned["detail"])
        else:
            info["pin"] = posted["comment"]       # 댓글이 없으면 고정도 없다
        info["detail"] = " · ".join(n for n in notes if n)[:400]

        if queue and info["pin"] != "pinned":
            pin_queue.record_failure(post_id, text=text, job=job_id, channel=self.name,
                                     status=info["pin"], detail=info["detail"] or f"댓글 상태={info['comment']}",
                                     comment_id=info.get("comment_id", ""),
                                     comment_posted=bool(info["comment"] == "posted" or not post),
                                     url=post_url)
        return info

    def attach_by_url(self, post_url: str, text: str, link: str = "", *,
                      post_id: str = "", job_id: str = "", headless: bool | None = None,
                      queue: bool = True, post: bool = True) -> dict:
        """저장 세션으로 게시물 화면을 열어 댓글·고정을 시도한다(재시도·수동 후속용)."""
        post_id = post_id or post_id_from_url(post_url)
        info = {"text": text, "link": bool(link), "comment": "skipped", "comment_id": "",
                "pin": "skipped", "detail": "", "post_url": post_url, "post_id": post_id}
        if not link:
            info.update(comment="no_link", pin="no_link",
                        detail="제품 링크 없음 — 댓글을 달지 않았다")
            return info
        if not post_url:
            info.update(comment="no_post", pin="no_post", detail="게시물 주소가 없다")
            if queue:
                pin_queue.record_failure(post_id, text=text, job=job_id, channel=self.name,
                                         status="no_post", detail=info["detail"])
            return info
        if self.page_factory is None:
            state = self.session_state()
            if not state.get("exists") or state.get("expired"):
                info.update(comment="no_session", pin="no_session",
                            detail=(state.get("note") or "저장 세션이 없다"))
                if queue:
                    pin_queue.record_failure(post_id, text=text, job=job_id, channel=self.name,
                                             status="no_session", detail=info["detail"], url=post_url)
                return info
        previous = self.headless
        if headless is not None:
            self.headless = headless
        try:
            with self.page() as page:
                self._goto(page, post_url)
                if self._logged_out(page):
                    info.update(comment="no_session", pin="no_session",
                                detail=f"로그인 화면으로 튕겼다: {getattr(page, 'url', '')}")
                    if queue:
                        pin_queue.record_failure(post_id, text=text, job=job_id,
                                                 channel=self.name, status="no_session",
                                                 detail=info["detail"], url=post_url)
                    return info
                return self.attach_comment_and_pin(page, post_url=post_url, text=text, link=link,
                                                    post_id=post_id, job_id=job_id, queue=queue,
                                                    post=post)
        finally:
            self.headless = previous
