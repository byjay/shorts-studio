"""채널 라운드로빈 — 쇼츠를 한 채널에 몰지 않고 채널당 하루 최대 2편으로 분산한다.

존 님 지시(2026-12-01): "가진 모든 구글 아이디 이용해서 유튜브 다 만들고 돌려가며 올리자 하루 2개씩".

이 모듈이 하는 일은 **배정과 기록**이다. 실제 업로드는 각 채널 세션/OAuth 가 있어야 하고,
없으면 `blocked` 로 남긴다(성공으로 꾸미지 않는다).

상태 파일: `state/factory/channel_plan.json`
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
REPO = Path(__file__).resolve().parents[1]
STATE = Path(os.environ.get("FACTORY_STATE_DIR") or (REPO / "state" / "factory"))
PLAN = STATE / "channel_plan.json"

DAILY_MAX = int(os.environ.get("FACTORY_DAILY_MAX_PER_CHANNEL") or 2)

#: 지금 실제로 존재하는 채널(계정 확인됨). `publish_channel` 은 발행 매크로의 채널 이름.
CHANNELS = [
    dict(id="firstcstar", label="YouTube @firstcstar", account="cstarfirst@gmail.com",
         publish_channel="youtube_studio", state="existing", session="NEEDS_SESSION"),
    dict(id="gisaclub", label="YouTube @gisaclub", account="designssir@gmail.com",
         publish_channel="youtube_studio", state="existing", session="NEEDS_SESSION"),
]

#: 아직 개설하지 않은 계정(개설에 휴대폰 인증 필요 — 이번 배치에서는 배정하지 않는다).
PLANNED = [dict(id=f"designssir{n}", label=f"YouTube designssir{n} (@designssir{n})",
                state="not_created", note="새 채널 개설에 휴대폰 인증 필요")
           for n in range(2, 8)]


def _today() -> str:
    return datetime.now(KST).date().isoformat()


def _load() -> dict:
    try:
        return json.loads(PLAN.read_text(encoding="utf-8"))
    except Exception:
        return dict(schema="channel_plan@1", days={}, assignments=[])


def _save(data: dict) -> None:
    PLAN.parent.mkdir(parents=True, exist_ok=True)
    tmp = PLAN.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, PLAN)


def counts_today(data: dict | None = None) -> dict:
    data = data or _load()
    return dict((data.get("days") or {}).get(_today()) or {})


def pick_channel(counts: dict) -> dict | None:
    """오늘 편수가 가장 적은 채널부터. 한도(DAILY_MAX)에 닿은 채널은 건너뛴다."""
    usable = [c for c in CHANNELS if counts.get(c["id"], 0) < DAILY_MAX]
    if not usable:
        return None
    return min(usable, key=lambda c: (counts.get(c["id"], 0), c["id"]))


def assign(rows: list[dict]) -> dict:
    """행 목록에 채널을 배정하고 상태 파일에 기록한다. 반환값은 배정 요약."""
    data = _load()
    day = _today()
    counts = dict((data.get("days") or {}).get(day) or {})
    assigned, unassigned = [], []
    for row in rows:
        ch = pick_channel(counts)
        if ch is None:
            unassigned.append(row.get("id"))
            row["channel"] = None
            continue
        counts[ch["id"]] = counts.get(ch["id"], 0) + 1
        row["channel"] = dict(id=ch["id"], label=ch["label"], account=ch["account"],
                              publish_channel=ch["publish_channel"], session=ch["session"])
        assigned.append(dict(shot=row.get("id"), channel=ch["id"], account=ch["account"]))
    data.setdefault("days", {})[day] = counts
    data.setdefault("assignments", []).extend(dict(day=day, **a) for a in assigned)
    data["assignments"] = data["assignments"][-400:]
    data["rule"] = dict(daily_max_per_channel=DAILY_MAX,
                        channels=[c["id"] for c in CHANNELS],
                        planned=[c["id"] for c in PLANNED])
    _save(data)
    return dict(day=day, daily_max=DAILY_MAX, counts=counts, assigned=assigned,
                unassigned=unassigned, channels=[c["id"] for c in CHANNELS],
                planned=[c["id"] for c in PLANNED],
                note="배정만 기록 — 업로드는 채널 세션(OAuth/브라우저 로그인)이 있어야 실행된다")


def summary() -> dict:
    data = _load()
    return dict(day=_today(), counts=counts_today(data), daily_max=DAILY_MAX,
                channels=[dict(id=c["id"], account=c["account"], state=c["state"]) for c in CHANNELS],
                planned=PLANNED)
