"""사람이 해야 하는 일만 모으는 큐.

자동화가 스스로 풀 수 없는 것(세션 만료, 2차 인증·checkpoint, 공개 URL 없음,
성공 신호 미확인)은 **추측으로 통과시키지 않고** 여기에 쌓는다. J-Hub 동기화가
이 파일을 읽어 화면에 띄우고, 해결되면 `resolve()`로 닫는다.

파일
    state/human_tasks.jsonl  한 줄 = 한 건(추가·해결 이벤트)
    state/human_tasks.json   현재 열린 일만(화면·동기화용)

중복: 같은 (channel, kind, job, detail) 이 이미 열려 있으면 새로 만들지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone

STATE_DIR = os.environ.get("PUBLISH_STATE_DIR", os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state"))
QUEUE = os.path.join(STATE_DIR, "human_tasks.jsonl")
OPEN = os.path.join(STATE_DIR, "human_tasks.json")
KST = timezone(timedelta(hours=9))

KIND_LABEL = {
    "checkpoint": "사람 확인(checkpoint)",
    "session": "브라우저 로그인/세션",
    "config": "API·앱 설정",
    "public_url": "공개 영상 URL",
    "unconfirmed": "게시 확인 필요",
    "manual": "직접 처리",
}


def _now() -> str:
    return datetime.now(KST).replace(microsecond=0).isoformat()


def _ensure() -> None:
    os.makedirs(STATE_DIR, exist_ok=True)


def task_id(channel: str, kind: str, job: str, detail: str) -> str:
    raw = f"{channel}|{kind}|{job}|{detail}".encode("utf-8")
    return "ht_" + hashlib.sha1(raw).hexdigest()[:12]


def load_open() -> list[dict]:
    try:
        with open(OPEN, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_open(tasks: list[dict]) -> None:
    _ensure()
    tmp = OPEN + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(tasks, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, OPEN)


def add(channel: str, kind: str, detail: str, *, job: str = "", title: str = "",
        action: str = "", evidence: str = "", priority: int = 5) -> dict:
    """열린 일을 하나 더한다(이미 같은 내용이 열려 있으면 그 항목을 돌려준다)."""
    kind = kind if kind in KIND_LABEL else "manual"
    task = dict(id=task_id(channel, kind, job, detail), channel=channel, kind=kind,
                kind_label=KIND_LABEL[kind], job=job, title=title or detail[:80],
                detail=detail, action=action, evidence=evidence,
                priority=priority, status="open", created_at=_now(), resolved_at="")
    tasks = load_open()
    existing = next((t for t in tasks if t.get("id") == task["id"] and t.get("status") == "open"), None)
    if existing:
        return existing
    tasks.insert(0, task)
    _write_open(tasks)
    _ensure()
    with open(QUEUE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(dict(event="add", **task), ensure_ascii=False) + "\n")
    return task


# 채널 단위로 하나만 남겨야 하는 종류(항목마다 쌓이면 큐가 소음이 된다).
CHANNEL_LEVEL = ("session", "config", "checkpoint")


def compact() -> int:
    """채널 단위 일(session/config/checkpoint)은 최신 1건만 남기고 나머지를 닫는다."""
    tasks = load_open()
    seen: dict[tuple[str, str], str] = {}
    closed = 0
    for task in sorted([t for t in tasks if t.get("status") == "open"],
                       key=lambda t: t.get("created_at", ""), reverse=True):
        if task.get("kind") not in CHANNEL_LEVEL:
            continue
        key = (task.get("channel", ""), task.get("kind", ""))
        if key in seen:
            task.update(status="done", resolved_at=_now(), resolution="중복 정리")
            closed += 1
        else:
            seen[key] = task.get("id", "")
    if closed:
        _write_open(tasks)
        _ensure()
        with open(QUEUE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(event="compact", closed=closed, at=_now()),
                                ensure_ascii=False) + "\n")
    return closed


def resolve(key: str, note: str = "") -> bool:
    tasks = load_open()
    hit = False
    for task in tasks:
        if task.get("id") == key and task.get("status") == "open":
            task.update(status="done", resolved_at=_now(), resolution=note)
            hit = True
    if hit:
        _write_open(tasks)
        _ensure()
        with open(QUEUE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(event="resolve", id=key, at=_now(), note=note),
                                ensure_ascii=False) + "\n")
    return hit


# Outcome → human task kind. 채널 결과를 그대로 큐로 옮기는 표.
OUTCOME_KIND = {
    "NEEDS_SESSION": "session",
    "NEEDS_CONFIG": "config",
    "NEEDS_PUBLIC_URL": "public_url",
    "UNCONFIRMED": "unconfirmed",
}


def from_result(result, *, job: str = "", action: str = "") -> dict | None:
    """ChannelResult 를 사람이 할 일로 바꾼다(필요 없는 결과면 None)."""
    outcome = getattr(getattr(result, "outcome", None), "value", str(getattr(result, "outcome", "")))
    kind = getattr(result, "human_kind", "") or OUTCOME_KIND.get(outcome, "")
    if not kind:
        return None
    channel = getattr(result, "channel", "") or getattr(result, "name", "")
    detail = getattr(result, "detail", "") or outcome
    # 설정·세션은 항목별이 아니라 채널별 문제다 — 항목마다 같은 일을 쌓지 않는다.
    key_job = job if kind in ("unconfirmed", "manual") else ""
    return add(channel, kind, detail, job=key_job,
               title=f"{getattr(result, 'label', channel) or channel} — {KIND_LABEL.get(kind, kind)}",
               action=action or getattr(result, "human_action", ""),
               evidence=getattr(result, "evidence", ""))


def summary(limit: int = 20) -> dict:
    tasks = [t for t in load_open() if t.get("status") == "open"]
    tasks.sort(key=lambda t: (t.get("priority", 5), t.get("created_at", "")), reverse=True)
    by_kind: dict[str, int] = {}
    for task in tasks:
        by_kind[task.get("kind", "manual")] = by_kind.get(task.get("kind", "manual"), 0) + 1
    return dict(open=len(tasks), by_kind=by_kind,
                items=[dict(id=t.get("id"), channel=t.get("channel"), kind=t.get("kind"),
                            kind_label=t.get("kind_label"), title=t.get("title"),
                            detail=t.get("detail")[:200], action=t.get("action"),
                            created_at=t.get("created_at")) for t in tasks[:limit]],
                generated_at=_now(), source="state/human_tasks.json")


def write_snapshot() -> str:
    """열린 일만 파일로 남긴다(동기화가 읽는 형태 — 상태가 open 인 항목만)."""
    _ensure()
    tasks = [t for t in load_open() if t.get("status") == "open"]
    with open(OPEN, "w", encoding="utf-8") as fh:
        json.dump(tasks, fh, ensure_ascii=False, indent=1)
    return OPEN
