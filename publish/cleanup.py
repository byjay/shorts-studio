"""순차 업로드가 **전부 확인된 뒤에만** 원본·중간 산출물을 지우는 후처리.

김뽕님 지시(2026-12-03): "순차적으로 올려지면 지우게 로직 짜"

규칙 (하나라도 어기면 지우지 않는다)
1. 대상 채널 **전부**가 `Outcome.OK`(게시됨)이고, 플랫폼이 준 `remote_id` 또는 `url`이 있어야 한다.
   `SKIPPED`·`UNCONFIRMED`·`FAILED`·미연결·결과 누락이 하나라도 있으면 보존한다.
2. 지우는 것은 job.video(MP4)와 그 렌더 디렉터리뿐이다. 경로는 허용 루트
   (`out/`, `state/`, `downloads/`, `tmp/`) 안이어야 하고, 심볼릭 링크·상위 탈출(`..`)은 거부한다.
3. 삭제 사실은 `state/publish_log.jsonl` 에 `action="cleanup"` 으로 남긴다(무엇을·언제·왜).
4. `keep=True` 면 판정만 하고 지우지 않는다. `dry=True` 면 계획만 돌려준다.

    from publish import cleanup
    report = cleanup.run(job, results)          # results: list[ChannelResult]
    report["deleted"]                            # 실제로 지운 경로들
"""
from __future__ import annotations

import os
import shutil
from datetime import datetime

from . import log
from .channels.base import ChannelResult, Outcome

#: 삭제를 허용하는 루트(저장소 기준 상대경로). 여기 밖의 경로는 손대지 않는다.
ALLOWED_ROOTS = ("out", "state", "downloads", "tmp", "work")


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _safe_path(path: str, roots: tuple[str, ...] = ALLOWED_ROOTS) -> tuple[bool, str]:
    """허용 루트 안의 실제 파일인지. 심볼릭 링크·상위 탈출은 거부한다."""
    if not path:
        return False, "empty"
    real = os.path.realpath(path)
    if os.path.islink(path):
        return False, "symlink"
    root = _repo_root()
    if not real.startswith(root + os.sep):
        return False, "outside_repo"
    rel = os.path.relpath(real, root)
    if rel.startswith(".."):
        return False, "escape"
    if not any(rel == r or rel.startswith(r + os.sep) for r in roots):
        return False, f"not_in_allowed_roots({rel})"
    return True, rel


def evaluate(results: list[ChannelResult], channels: list[str] | None = None) -> dict:
    """게시 확인 판정 — 지워도 되는지와, 안 되는 이유를 함께 돌려준다."""
    by = {r.channel: r for r in results}
    want = list(channels or [r.channel for r in results])
    blocked: list[dict] = []
    confirmed: list[dict] = []
    for name in want:
        r = by.get(name)
        if r is None:
            blocked.append({"channel": name, "outcome": "MISSING", "detail": "결과 없음"})
            continue
        if r.outcome is not Outcome.OK:
            blocked.append({"channel": name, "outcome": r.outcome.value,
                            "detail": r.detail or r.outcome.label_ko})
            continue
        if not (r.remote_id or r.url):
            blocked.append({"channel": name, "outcome": "UNCONFIRMED",
                            "detail": "게시됨이지만 영상 ID/URL 근거가 없다"})
            continue
        confirmed.append({"channel": name, "remote_id": r.remote_id, "url": r.url})
    return {"ok": bool(want) and not blocked, "channels": want,
            "confirmed": confirmed, "blocked": blocked}


def plan(job, results: list[ChannelResult], channels: list[str] | None = None,
         keep: bool = False, remove_dir: bool = True) -> dict:
    """삭제 계획 — 판정 + 지울 경로(아직 지우지 않는다)."""
    verdict = evaluate(results, channels or job.channels)
    targets: list[str] = []
    if verdict["ok"]:
        for path in filter(None, [job.video]):
            ok, why = _safe_path(path)
            (targets.append(os.path.realpath(path)) if ok else None)
            if not ok:
                verdict.setdefault("notes", []).append({"path": path, "skipped": why})
        if remove_dir and job.video:
            parent = os.path.dirname(os.path.abspath(job.video))
            ok, why = _safe_path(parent)
            if ok:
                targets.append(parent)
            else:
                verdict.setdefault("notes", []).append({"path": parent, "skipped": why})
    return {"job": job.id, "keep": bool(keep), "deletable": bool(verdict["ok"]) and not keep,
            "verdict": verdict, "targets": targets}


def run(job, results: list[ChannelResult], channels: list[str] | None = None, *,
        keep: bool = False, dry: bool = False, remove_dir: bool = True,
        log_path: str | None = None) -> dict:
    """판정 → (전부 확인됐고 keep 이 아니면) 삭제 → 원장 기록."""
    p = plan(job, results, channels, keep=keep, remove_dir=remove_dir)
    deleted: list[str] = []
    errors: list[dict] = []
    if p["deletable"] and not dry:
        for path in p["targets"]:
            try:
                if os.path.isdir(path):
                    shutil.rmtree(path)
                elif os.path.exists(path):
                    os.remove(path)
                deleted.append(path)
            except OSError as exc:                       # 지우지 못한 것은 숨기지 않는다
                errors.append({"path": path, "error": f"{type(exc).__name__}: {exc}"})
    record = {
        "action": "cleanup", "job": job.id, "keep": bool(keep), "dry": bool(dry),
        "deletable": p["deletable"], "confirmed": p["verdict"]["confirmed"],
        "blocked": p["verdict"]["blocked"], "targets": p["targets"],
        "deleted": deleted, "errors": errors,
        "notes": p["verdict"].get("notes", []),
        "at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
    }
    if not dry:
        log.append(record)
    return record


def should_cleanup(job, results: list[ChannelResult], channels: list[str] | None = None) -> bool:
    """업로드 파이프라인이 마지막에 한 줄로 묻는 술어."""
    return evaluate(results, channels or job.channels)["ok"]
