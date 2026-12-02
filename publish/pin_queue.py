"""고정댓글 재시도 큐 — 댓글은 달렸는데 **고정**만 못 한 영상을 모은다.

YouTube Data API 에는 '댓글 고정' 기능이 없다(2026-12 확인: commentThreads.insert 는
댓글 작성까지). 고정은 스튜디오/시청 화면에서만 되므로, 그 화면 조작이 실패하거나
브라우저 세션이 없으면 **추측으로 성공이라고 하지 않고** 여기에 남긴다.

파일
    state/pin_queue.jsonl  한 줄 = 한 이벤트(add/attempt/resolve)
    state/pin_queue.json   지금 열린 건만(재시도 대상)

재시도
    python publish_all.py pin --all
    python publish_all.py pin --video-id <id>
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

STATE_DIR = os.environ.get("PUBLISH_STATE_DIR", os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state"))
QUEUE = os.path.join(STATE_DIR, "pin_queue.jsonl")
OPEN = os.path.join(STATE_DIR, "pin_queue.json")
KST = timezone(timedelta(hours=9))

STATUS_LABEL = {
    "pinned": "작성·고정 확인",
    "posted_not_pinned": "댓글 작성됨 · 고정 미확인",
    "post_failed": "댓글 작성 실패",
    "no_comment_box": "시청 화면에서 댓글창을 못 찾음",
    "no_session": "스튜디오 세션 없음",
    "no_link": "제품 링크 없음",
    "no_video": "영상 id 없음",
    "waiting_public": "공개 후 댓글·고정 필요(비공개·예약)",
    "resolved": "고정 확인",
}


def _now() -> str:
    return datetime.now(KST).replace(microsecond=0).isoformat()


def _ensure() -> None:
    os.makedirs(STATE_DIR, exist_ok=True)


def load_open() -> list[dict]:
    try:
        with open(OPEN, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write(rows: list[dict]) -> None:
    _ensure()
    tmp = OPEN + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, OPEN)


def _event(row: dict, event: str) -> None:
    _ensure()
    with open(QUEUE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(dict(event=event, at=_now(), **row), ensure_ascii=False) + "\n")


def add(video_id: str, *, url: str = "", text: str = "", channel: str = "youtube",
        job: str = "", comment_id: str = "", status: str = "posted_not_pinned",
        detail: str = "", comment_posted: bool = False) -> dict:
    """열린 건으로 남긴다(같은 video_id 는 한 건만 — 재시도 횟수만 올린다)."""
    video_id = str(video_id or "").strip()
    rows = load_open()
    row = next((r for r in rows if r.get("video_id") == video_id and r.get("status") != "resolved"), None)
    if row is None:
        row = dict(video_id=video_id, url=url or (f"https://youtu.be/{video_id}" if video_id else ""),
                   text=text, channel=channel, job=job, comment_id=comment_id,
                   comment_posted=bool(comment_posted),
                   status=status, detail=str(detail)[:300], attempts=1,
                   created_at=_now(), updated_at=_now(), resolved_at="")
        rows.insert(0, row)
    else:
        row.update(status=status or row.get("status"), detail=str(detail)[:300] or row.get("detail", ""),
                   comment_id=comment_id or row.get("comment_id", ""),
                   comment_posted=bool(comment_posted or row.get("comment_posted")),
                   text=text or row.get("text", ""), attempts=int(row.get("attempts") or 0) + 1,
                   updated_at=_now())
    _write(rows)
    _event(row, "add")
    return row


def record_failure(video_id: str, *, text: str = "", job: str = "", channel: str = "youtube",
                   status: str = "posted_not_pinned", detail: str = "",
                   comment_id: str = "", comment_posted: bool = False) -> dict:
    """고정이 확인되지 않은 건을 큐와 사람 할 일 양쪽에 남긴다(추측 성공 금지)."""
    row = add(video_id, url=(f"https://youtu.be/{video_id}" if video_id else ""),
              text=text, channel=channel, job=job, status=status, detail=detail,
              comment_id=comment_id, comment_posted=comment_posted)
    label = STATUS_LABEL.get(status, status)
    try:
        from . import human_tasks

        human_tasks.add("youtube", "manual",
                        f"{label} — {video_id or '영상 id 없음'}",
                        job=video_id,
                        title="YouTube 고정댓글 1회 확인",
                        action=("유튜브 스튜디오/시청 화면에서 해당 영상 댓글을 고정한 뒤 "
                                "`python publish_all.py pin --video-id <id>` 로 확인"),
                        evidence=detail[:200])
    except Exception:  # noqa: BLE001 — 사람 할 일 큐 실패가 발행을 막지 않는다
        pass
    return row


def mark_attempt(video_id: str, status: str, detail: str = "", *,
                 comment_posted: bool = False) -> dict | None:
    rows = load_open()
    for row in rows:
        if row.get("video_id") == video_id and row.get("status") != "resolved":
            row.update(status=status, detail=str(detail)[:300], updated_at=_now(),
                       comment_posted=bool(comment_posted or row.get("comment_posted")),
                       attempts=int(row.get("attempts") or 0) + 1)
            _write(rows)
            _event(row, "attempt")
            return row
    return None


def resolve(video_id: str, note: str = "") -> bool:
    rows = load_open()
    hit = False
    for row in rows:
        if row.get("video_id") == video_id and row.get("status") != "resolved":
            row.update(status="resolved", detail=note or row.get("detail", ""),
                       resolved_at=_now(), updated_at=_now())
            hit = True
    if hit:
        _write(rows)
        _event(dict(video_id=video_id, note=note), "resolve")
    return hit


def summary(limit: int = 20) -> dict:
    rows = [r for r in load_open() if r.get("status") != "resolved"]
    return dict(open=len(rows), items=rows[:limit], source=OPEN)
