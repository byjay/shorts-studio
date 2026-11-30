"""채널별 자동 발행 정책 — 자동으로 눌러도 되는 곳과 사람이 눌러야 하는 곳.

2026-12-01 기준 사실
- 인스타 `@gisaclub`: 로그인 시 checkpoint(2차 확인)에 걸린 이력이 있다. checkpoint 를
  자동으로 풀려고 시도하면 계정이 잠길 수 있고, 되돌릴 수 없다. 그래서 **자동 발행 금지**.
  대신 `human_tasks` 에 '사람이 앱에서 직접 게시'로 남긴다.
- 나머지 채널은 저장 세션으로 동작하되, 화면에 성공 신호가 없으면 UNCONFIRMED 로 남긴다.

정책을 코드에 두는 이유: 저장소 문서·기억은 실행을 막지 못한다. 여기서 막아야
파이프라인이 밤에 돌아도 인스타 계정에 손대지 않는다.
"""
from __future__ import annotations

import os

# name → 정책. `auto: False` 면 오케스트레이터가 브라우저를 열지 않고 SKIPPED + human task.
CHECKPOINTS: dict[str, dict] = {
    "instagram": {
        "label": "Instagram @gisaclub",
        "auto": False,
        "kind": "checkpoint",
        "reason": ("@gisaclub 계정이 로그인 checkpoint(2차 확인)에 걸린 이력 — 자동 로그인·게시를 "
                   "시도하지 않는다(계정 잠금은 되돌릴 수 없다)."),
        "action": ("인스타그램 앱에서 @gisaclub 로그인 → checkpoint 해제 후, 같은 영상·캡션을 "
                   "직접 게시하거나 세션을 새로 저장한다."),
    },
    "instagram_web": {
        "label": "Instagram @gisaclub (웹)",
        "auto": False,
        "kind": "checkpoint",
        "reason": "웹 업로드도 같은 계정 checkpoint 를 건드린다 — 자동화 금지.",
        "action": "앱에서 직접 게시. 세션이 살아나면 정책에서 이 채널을 뺀다(사람 결정).",
    },
}

# 사람이 명시적으로 해제한 경우(예: checkpoint 가 풀린 것을 직접 확인함).
CLEAR_ENV = "PUBLISH_ALLOW_CHECKPOINT"


def _cleared() -> set[str]:
    raw = os.environ.get(CLEAR_ENV, "")
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def checkpoint(name: str) -> dict | None:
    """자동 발행이 막힌 채널이면 정책 dict, 아니면 None. 해제는 사람이 환경변수로만."""
    policy = CHECKPOINTS.get(name)
    if not policy:
        return None
    if name.lower() in _cleared() or "*" in _cleared():
        return None
    return policy


def blocked_channels(names: list[str]) -> dict[str, dict]:
    return {name: policy for name in names if (policy := checkpoint(name))}
