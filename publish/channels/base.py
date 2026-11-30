"""채널 공통 — 상태 어휘를 하나로 고정한다.

성공이라고 말하려면 **플랫폼이 준 id나 화면의 성공 신호**가 있어야 한다.
아무 신호도 없으면 UNCONFIRMED다. 이 구분이 없으면 '올린 것 같다'가 보고가 된다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Outcome(str, Enum):
    OK = "OK"                          # 플랫폼이 id를 돌려줬다
    DRY_RUN = "DRY_RUN"                # 아무 것도 보내지 않았다(계획만)
    SKIPPED = "SKIPPED"                # 이번 실행에서 제외
    NEEDS_CONFIG = "NEEDS_CONFIG"      # 토큰·앱 설정 없음
    NEEDS_SESSION = "NEEDS_SESSION"    # 브라우저 저장 세션이 없음
    NEEDS_PUBLIC_URL = "NEEDS_PUBLIC_URL"  # 공개 영상 URL 필요(Meta가 직접 내려받는다)
    UNCONFIRMED = "UNCONFIRMED"        # 보냈지만 성공 신호를 못 봤다 → 사람 확인
    FAILED = "FAILED"
    NOT_SUPPORTED = "NOT_SUPPORTED"

    @property
    def label_ko(self) -> str:
        return {
            Outcome.OK: "게시됨",
            Outcome.DRY_RUN: "드라이런(보내지 않음)",
            Outcome.SKIPPED: "건너뜀",
            Outcome.NEEDS_CONFIG: "설정 필요",
            Outcome.NEEDS_SESSION: "세션 필요",
            Outcome.NEEDS_PUBLIC_URL: "공개 URL 필요",
            Outcome.UNCONFIRMED: "전송됨·확인 필요",
            Outcome.FAILED: "실패",
            Outcome.NOT_SUPPORTED: "지원 안 함",
        }[self]

    @property
    def is_success(self) -> bool:
        return self is Outcome.OK


@dataclass
class ChannelResult:
    channel: str
    label: str
    outcome: Outcome
    detail: str = ""
    remote_id: str = ""
    url: str = ""
    evidence: str = ""
    payload: dict = field(default_factory=dict)
    screenshot: str = ""
    human_kind: str = ""        # 사람이 해야 하는 일의 종류(session/checkpoint/config/...)
    human_action: str = ""      # 그 일을 어떻게 풀지 한 줄

    def to_dict(self) -> dict:
        return {
            "channel": self.channel, "label": self.label, "outcome": self.outcome.value,
            "outcome_label": self.outcome.label_ko, "detail": self.detail,
            "remote_id": self.remote_id, "url": self.url, "evidence": self.evidence,
            "payload": self.payload, "screenshot": self.screenshot,
            "human_kind": self.human_kind, "human_action": self.human_action,
        }


class Channel:
    name = "base"
    label = "base"
    needs_video = True

    def preflight(self, job) -> tuple[Outcome, str]:
        """설정만 본다(네트워크 없음). (Outcome.OK, "") 이면 발행 가능."""
        raise NotImplementedError

    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False) -> ChannelResult:
        raise NotImplementedError

    def _result(self, outcome: Outcome, detail: str = "", **kwargs) -> ChannelResult:
        return ChannelResult(channel=self.name, label=self.label, outcome=outcome,
                             detail=detail, **kwargs)
