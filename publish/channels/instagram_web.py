"""인스타그램 웹 — 자동 게시하지 않는다(checkpoint 계정).

`@gisaclub` 은 로그인 checkpoint(2차 확인)에 걸린 이력이 있다. 자동으로 풀려고 하면
계정이 잠길 수 있고, 잠긴 계정은 되돌릴 수 없다. 그래서 이 채널은 **항상 SKIPPED** 이고,
대신 사람이 앱에서 직접 게시하도록 `human_tasks` 에 남긴다.

정책은 `publish/policy.py` 에 있고, 오케스트레이터가 브라우저를 열기 전에 막는다.
이 클래스는 정책을 우회해 직접 호출되는 경우에도 같은 결론을 내도록 한 겹 더 둔다.
"""
from __future__ import annotations

from .base import ChannelResult, Outcome
from .browser import SessionBrowserChannel


class InstagramWebChannel(SessionBrowserChannel):
    name = "instagram_web"
    label = "Instagram 릴스(웹)"
    needs_video = True
    session_channel = "instagram"

    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False,
                mode: str = "") -> ChannelResult:
        return ChannelResult(
            self.name, self.label, Outcome.SKIPPED,
            detail=("@gisaclub checkpoint 계정 — 자동 게시를 시도하지 않는다. "
                    "사람이 앱에서 직접 게시한다."),
            human_kind="checkpoint",
            human_action=("인스타그램 앱에서 @gisaclub 로그인 → checkpoint 해제 후 같은 영상·캡션을 "
                          "직접 게시(또는 세션 새로 저장 후 PUBLISH_ALLOW_CHECKPOINT=instagram)"),
            evidence="policy: publish/policy.py CHECKPOINTS['instagram']")
