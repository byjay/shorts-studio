"""고정댓글 재시도 큐 — 댓글은 달렸는데 **고정**만 못 한 영상·게시물을 모은다.

왜 큐가 필요한가
- YouTube Data API 에는 '댓글 고정' 기능이 없다(2026-12 확인: commentThreads.insert 는
  댓글 작성까지). 고정은 스튜디오/시청 화면에서만 된다.
- Instagram Graph API 에도 고정 기능이 없다(2026-12 확인: 댓글 생성·hide/unhide 만 있고
  pin 은 없다). 게다가 고정은 **모바일 앱에만** 있다 — PC 웹에서는 고정 메뉴가 없다
  (2026-11 실측 기사 다수, Instagram 고객센터 안내).
- 네이버 클립의 댓글 고정(PICK)도 **네이버 앱 + 검색 경로**에서만 보인다. PC 웹 댓글
  메뉴에는 수정·삭제만 있다(2026-12 확인: 클립 크리에이터 가이드·사용자 실측 글).

그래서 이 저장소는 **추측으로 성공이라고 하지 않는다**. 고정이 확인되지 않은 건은
여기에 남기고, 댓글이 이미 있으면 고정만, 없으면 댓글부터 다시 시도한다.

파일
    state/pin_queue.jsonl  한 줄 = 한 이벤트(add/attempt/resolve)
    state/pin_queue.json   지금 열린 건만(재시도 대상)

재시도
    python publish_all.py pin --all
    python publish_all.py pin --channel instagram_web
    python publish_all.py pin --post-id <id>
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
    "planned": "계획(보내지 않음)",
    "posted_not_pinned": "댓글 작성됨 · 고정 미확인",
    "no_pin_ui": "고정 메뉴 없음(앱에서만 가능)",
    "api_no_pin": "API에 고정 기능 없음(앱에서만 가능)",
    "post_failed": "댓글 작성 실패",
    "failed": "통신 실패",
    "forbidden": "권한·정책으로 막힘",
    "no_comment_box": "댓글창을 못 찾음",
    "no_session": "저장 세션 없음",
    "no_link": "제품 링크 없음",
    "no_video": "영상 id 없음",
    "no_post": "게시물 주소·id 없음",
    "waiting_public": "공개 후 댓글·고정 필요(비공개·예약)",
    "resolved": "고정 확인",
}

#: 채널별 기본 주소. post_url 을 넘기면 그 주소를 쓴다.
URL_TEMPLATES = {
    "youtube": "https://youtu.be/{post_id}",
    "youtube_studio": "https://youtu.be/{post_id}",
    "instagram": "https://www.instagram.com/reel/{post_id}/",
    "instagram_web": "https://www.instagram.com/reel/{post_id}/",
    # 네이버 클립은 id 만으로 주소를 만들 수 없다(클립 주소는 화면에서 읽어야 한다).
    "naver_clip": "",
}

#: 사람 할 일의 제목·행동 — 채널마다 고정하는 화면이 다르다.
HUMAN_HINT = {
    "youtube": {
        "title": "YouTube 고정댓글 1회 확인",
        "action": ("유튜브 스튜디오/시청 화면에서 해당 영상 댓글을 고정한 뒤 "
                   "`python publish_all.py pin --post-id <id>` 로 확인"),
    },
    "instagram": {
        "title": "Instagram 고정댓글 1회 확인(앱)",
        "action": ("인스타그램 **앱**에서 해당 릴스 댓글을 길게 눌러 '댓글 고정(Pin)' — "
                   "웹·API 에는 고정 기능이 없다. 고정한 뒤 "
                   "`python publish_all.py pin --resolve <id>` 로 큐를 닫는다"),
    },
    "instagram_web": {
        "title": "Instagram 고정댓글 1회 확인(앱)",
        "action": ("인스타그램 **앱**에서 해당 릴스 댓글을 길게 눌러 '댓글 고정(Pin)' — "
                   "PC 웹에는 고정 메뉴가 없다. 고정한 뒤 "
                   "`python publish_all.py pin --resolve <id>` 로 큐를 닫는다"),
    },
    "naver_clip": {
        "title": "네이버 클립 고정댓글(PICK) 1회 확인",
        "action": ("네이버 **앱** → 클립 탭 → 검색으로 해당 클립 진입 → 댓글 ⋮ → 'PICK' — "
                   "PC 웹에는 고정 메뉴가 없다. 고정한 뒤 "
                   "`python publish_all.py pin --resolve <id>` 로 큐를 닫는다"),
    },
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


def open_rows(channel: str = "") -> list[dict]:
    """아직 닫히지 않은 건. channel 을 주면 그 채널만."""
    rows = [r for r in load_open() if r.get("status") != "resolved"]
    if channel:
        rows = [r for r in rows if (r.get("channel") or "youtube") == channel]
    return rows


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


def default_url(channel: str, post_id: str) -> str:
    template = URL_TEMPLATES.get(channel or "youtube", "")
    return template.format(post_id=post_id) if (template and post_id) else ""


def add(video_id: str, *, url: str = "", text: str = "", channel: str = "youtube",
        job: str = "", comment_id: str = "", status: str = "posted_not_pinned",
        detail: str = "", comment_posted: bool = False) -> dict:
    """열린 건으로 남긴다(같은 post_id 는 한 건만 — 재시도 횟수만 올린다).

    id 가 없는 건(클립 주소를 못 읽은 경우 등)은 url → job 순으로 대신 쓴다.
    id 없이 여러 건을 넣으면 한 건으로 합쳐져 클립 하나를 잃어버린다.
    """
    video_id = str(video_id or "").strip() or str(url or "").strip() or str(job or "").strip()
    rows = load_open()
    row = next((r for r in rows if r.get("video_id") == video_id
                and (r.get("channel") or "youtube") == (channel or "youtube")
                and r.get("status") != "resolved"), None)
    if row is None:
        row = dict(video_id=video_id, url=url or default_url(channel, video_id),
                   text=text, channel=channel or "youtube", job=job, comment_id=comment_id,
                   comment_posted=bool(comment_posted),
                   status=status, detail=str(detail)[:300], attempts=1,
                   created_at=_now(), updated_at=_now(), resolved_at="")
        rows.insert(0, row)
    else:
        row.update(status=status or row.get("status"), detail=str(detail)[:300] or row.get("detail", ""),
                   url=url or row.get("url", ""),
                   comment_id=comment_id or row.get("comment_id", ""),
                   comment_posted=bool(comment_posted or row.get("comment_posted")),
                   text=text or row.get("text", ""), attempts=int(row.get("attempts") or 0) + 1,
                   updated_at=_now())
    _write(rows)
    _event(row, "add")
    return row


def record_failure(video_id: str, *, text: str = "", job: str = "", channel: str = "youtube",
                   status: str = "posted_not_pinned", detail: str = "",
                   comment_id: str = "", comment_posted: bool = False,
                   url: str = "") -> dict:
    """고정이 확인되지 않은 건을 큐와 사람 할 일 양쪽에 남긴다(추측 성공 금지)."""
    channel = channel or "youtube"
    row = add(video_id, url=url or default_url(channel, video_id),
              text=text, channel=channel, job=job, status=status, detail=detail,
              comment_id=comment_id, comment_posted=comment_posted)
    label = STATUS_LABEL.get(status, status)
    hint = HUMAN_HINT.get(channel) or HUMAN_HINT["youtube"]
    try:
        from . import human_tasks

        where = row.get("url") or video_id or "게시물 id 없음"
        human_tasks.add(channel, "manual",
                        f"{label} — {where}",
                        job=video_id or row.get("url", ""),
                        title=hint["title"],
                        action=hint["action"],
                        evidence=detail[:200])
    except Exception:  # noqa: BLE001 — 사람 할 일 큐 실패가 발행을 막지 않는다
        pass
    return row


def mark_attempt(video_id: str, status: str, detail: str = "", *,
                 comment_posted: bool = False, channel: str = "") -> dict | None:
    rows = load_open()
    for row in rows:
        if row.get("video_id") != video_id or row.get("status") == "resolved":
            continue
        if channel and (row.get("channel") or "youtube") != channel:
            continue
        row.update(status=status, detail=str(detail)[:300], updated_at=_now(),
                   comment_posted=bool(comment_posted or row.get("comment_posted")),
                   attempts=int(row.get("attempts") or 0) + 1)
        _write(rows)
        _event(row, "attempt")
        return row
    return None


def resolve(video_id: str, note: str = "", *, channel: str = "") -> bool:
    rows = load_open()
    hit = False
    for row in rows:
        if row.get("video_id") != video_id or row.get("status") == "resolved":
            continue
        if channel and (row.get("channel") or "youtube") != channel:
            continue
        row.update(status="resolved", detail=note or row.get("detail", ""),
                   resolved_at=_now(), updated_at=_now())
        hit = True
    if hit:
        _write(rows)
        _event(dict(video_id=video_id, note=note, channel=channel), "resolve")
    return hit


def summary(limit: int = 20, channel: str = "") -> dict:
    rows = open_rows(channel)
    by_channel: dict[str, int] = {}
    for row in rows:
        key = row.get("channel") or "youtube"
        by_channel[key] = by_channel.get(key, 0) + 1
    return dict(open=len(rows), by_channel=by_channel, items=rows[:limit], source=OPEN)
