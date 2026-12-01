"""Tasks — 오래 걸리는 작업을 '맡기고 결과만 회수'하는 계약.

왜 필요한가
-----------
렌더 한 편은 이 박스에서 2~4분, 35mm 마감을 켜면 5분이 넘는다. 에이전트가 이걸 동기로
기다리면 그동안 아무 일도 못 하고, 타임아웃이 나면 **끝났는지 아닌지도 모른 채** 다시
던지게 된다(중복 렌더 = 돈·시간 낭비). MCP 개편의 Tasks 는 이 문제를 "서버에 맡기고
결과만 받아온다"로 푼다.

여기서는 그 계약만 얇게 구현한다 — 큐·워커는 원래 있던 것(Actions·Worker 크론·로컬
프로세스)을 쓰고, 이 모듈은 **상태 파일**로 제출/진행/완료/실패를 남긴다.

    from studio.tasks import Tasks
    t = Tasks("state/tasks")
    tid = t.submit("render", {"short": "gisa-01-commute"})   # → 즉시 반환
    t.start(tid)
    t.complete(tid, {"out": "out/....mp4", "passed": True})
    t.status(tid)          # {"state": "done", "result": {...}}
    t.poll(tid, timeout_s=5, interval_s=0.05)

상태 전이: queued → running → done | failed. 되돌아가지 않는다. 이미 끝난 작업을 다시
`start()` 하면 예외 — "끝났는지 모른 채 다시 던지는" 사고를 코드로 막는다.
"""
from __future__ import annotations

import json
import os
import random
import time
from typing import Callable

STATES = ("queued", "running", "done", "failed")
TERMINAL = ("done", "failed")


class TaskError(RuntimeError):
    pass


class Tasks:
    def __init__(self, root: str = "state/tasks"):
        self.root = root
        os.makedirs(root, exist_ok=True)

    # ------------------------------------------------------------------ 경로
    def _path(self, tid: str) -> str:
        if not tid or "/" in tid or ".." in tid:
            raise TaskError(f"잘못된 작업 id: {tid!r}")
        return os.path.join(self.root, f"{tid}.json")

    def _read(self, tid: str) -> dict:
        p = self._path(tid)
        if not os.path.exists(p):
            raise TaskError(f"없는 작업: {tid}")
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)

    def _write(self, rec: dict) -> None:
        rec["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        p = self._path(rec["id"])
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, p)          # 원자적 교체 — 반쯤 쓰인 상태 파일 금지

    # ------------------------------------------------------------------ 제출
    def submit(self, kind: str, params: dict | None = None) -> str:
        tid = time.strftime("%Y%m%d-%H%M%S") + "-" + "".join(
            random.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(4))
        self._write({"id": tid, "kind": kind, "params": params or {},
                     "state": "queued", "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                     "attempts": 0, "result": None, "error": None})
        return tid

    # ------------------------------------------------------------------ 진행
    def start(self, tid: str) -> dict:
        rec = self._read(tid)
        if rec["state"] in TERMINAL:
            raise TaskError(f"이미 {rec['state']} 인 작업이다: {tid}"
                            " — 결과를 확인하고, 정말 다시 하려면 새로 submit 하라")
        if rec["state"] == "running":
            raise TaskError(f"이미 실행 중: {tid}")
        rec.update(state="running", attempts=int(rec.get("attempts") or 0) + 1)
        self._write(rec)
        return rec

    def complete(self, tid: str, result: dict) -> dict:
        rec = self._read(tid)
        if rec["state"] in TERMINAL:
            raise TaskError(f"이미 {rec['state']} 인 작업이다: {tid}")
        rec.update(state="done", result=result, error=None)
        self._write(rec)
        return rec

    def fail(self, tid: str, error: str) -> dict:
        rec = self._read(tid)
        if rec["state"] in TERMINAL:
            raise TaskError(f"이미 {rec['state']} 인 작업이다: {tid}")
        rec.update(state="failed", error=str(error)[:2000])
        self._write(rec)
        return rec

    # ------------------------------------------------------------------ 조회
    def status(self, tid: str) -> dict:
        rec = self._read(tid)
        return {"id": rec["id"], "kind": rec["kind"], "state": rec["state"],
                "attempts": rec.get("attempts", 0), "result": rec.get("result"),
                "error": rec.get("error"), "created_at": rec.get("created_at"),
                "updated_at": rec.get("updated_at")}

    def pending(self) -> list[dict]:
        out = []
        for name in sorted(os.listdir(self.root)):
            if not name.endswith(".json"):
                continue
            rec = self._read(name[:-5])
            if rec["state"] not in TERMINAL:
                out.append(rec)
        return out

    def poll(self, tid: str, timeout_s: float = 60.0, interval_s: float = 0.5) -> dict:
        """끝날 때까지 기다린다(최대 timeout_s). 타임아웃이면 **상태를 그대로** 돌려준다.

        타임아웃을 실패로 바꾸지 않는 것이 핵심이다 — 아직 running 일 수 있고, 그때
        다시 submit 하면 중복 렌더가 된다.
        """
        end = time.time() + max(0.0, timeout_s)
        seen = self.status(tid)
        while seen["state"] not in TERMINAL and time.time() < end:
            time.sleep(max(0.01, interval_s))
            seen = self.status(tid)
        return seen

    def run(self, kind: str, params: dict, fn: Callable[[dict], dict]) -> dict:
        """제출 → 실행 → 완료/실패 기록까지 한 번에(같은 계약을 로컬에서 쓰는 형태)."""
        tid = self.submit(kind, params)
        self.start(tid)
        try:
            result = fn(params)
        except Exception as e:  # noqa: BLE001
            self.fail(tid, f"{type(e).__name__}: {e}")
            raise
        self.complete(tid, result)
        return {"id": tid, "state": "done", "result": result}

    def prune(self, older_than_s: float = 7 * 86400) -> int:
        """끝난 지 오래된 작업 파일 정리(기본 7일). 진행 중은 건드리지 않는다."""
        cut = time.time() - older_than_s
        n = 0
        for name in os.listdir(self.root):
            if not name.endswith(".json"):
                continue
            p = os.path.join(self.root, name)
            rec = self._read(name[:-5])
            if rec["state"] in TERMINAL and os.path.getmtime(p) < cut:
                os.remove(p)
                n += 1
        return n
