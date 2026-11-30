"""발행 원장 — 무엇을 언제 어느 채널에 보냈고, 무엇을 근거로 성공이라 했는지.

파일 두 개
    state/publish_log.jsonl     채널 한 건 = 한 줄(append)
    state/publish_runs/<id>.json 한 실행의 전체(게이트·결과·입력)

같은 실행을 두 번 올리지 않도록, 같은 (job.id, channel)이 이미 OK로 남아 있으면
오케스트레이터가 '이미 게시됨'으로 건너뛴다(중복 게시는 되돌릴 수 없다).
"""
from __future__ import annotations

import json
import os
import time

STATE_DIR = os.environ.get("PUBLISH_STATE_DIR", os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state"))
LOG = os.path.join(STATE_DIR, "publish_log.jsonl")
RUNS = os.path.join(STATE_DIR, "publish_runs")


def _ensure() -> None:
    os.makedirs(RUNS, exist_ok=True)


def append(record: dict) -> None:
    _ensure()
    record = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **record}
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def write_run(run_id: str, payload: dict) -> str:
    _ensure()
    path = os.path.join(RUNS, f"{run_id}.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def records(limit: int = 50) -> list[dict]:
    try:
        with open(LOG, encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
    except (OSError, ValueError):
        return []
    return rows[-limit:]


def already_published(job_id: str, channel: str) -> dict | None:
    for row in reversed(records(500)):
        if row.get("job") == job_id and row.get("channel") == channel \
                and row.get("outcome") == "OK":
            return row
    return None
