"""Tasks 계약 회귀 테스트 — 제출·폴링·회수, '끝난 작업 재실행 금지'.

    python3 -m pytest tests/test_tasks.py -q
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from studio.tasks import TaskError, Tasks  # noqa: E402


def _store(tmp_path=None) -> Tasks:
    return Tasks(os.path.join(str(tmp_path or tempfile.mkdtemp()), "tasks"))


def test_submit_is_immediate_and_queued(tmp_path=None):
    t = _store(tmp_path)
    tid = t.submit("render", {"short": "gisa-01"})
    st = t.status(tid)
    assert st["state"] == "queued" and st["result"] is None
    assert t.pending()[0]["id"] == tid


def test_full_lifecycle(tmp_path=None):
    t = _store(tmp_path)
    tid = t.submit("render", {"short": "gisa-01"})
    t.start(tid)
    assert t.status(tid)["state"] == "running"
    t.complete(tid, {"out": "x.mp4", "passed": True})
    st = t.status(tid)
    assert st["state"] == "done" and st["result"]["passed"] is True
    assert t.pending() == []


def test_cannot_restart_finished_task(tmp_path=None):
    t = _store(tmp_path)
    tid = t.submit("render", {})
    t.start(tid)
    t.complete(tid, {"ok": True})
    with pytest.raises(TaskError):
        t.start(tid)                  # 끝난 작업을 다시 던지면 중복 렌더가 된다
    with pytest.raises(TaskError):
        t.complete(tid, {})


def test_failure_is_recorded_not_swallowed(tmp_path=None):
    t = _store(tmp_path)
    tid = t.submit("render", {})
    t.start(tid)

    def boom(params):
        raise ValueError("ffmpeg rc=1")

    with pytest.raises(ValueError):
        t.run("render", {}, boom)
    t.fail(tid, "ValueError: ffmpeg rc=1")
    st = t.status(tid)
    assert st["state"] == "failed" and "ffmpeg" in st["error"]


def test_poll_returns_running_on_timeout(tmp_path=None):
    t = _store(tmp_path)
    tid = t.submit("render", {})
    t.start(tid)
    st = t.poll(tid, timeout_s=0.12, interval_s=0.02)
    assert st["state"] == "running"       # 타임아웃을 실패로 바꾸지 않는다


def test_poll_sees_completion(tmp_path=None):
    t = _store(tmp_path)
    tid = t.submit("render", {})
    t.start(tid)
    t.complete(tid, {"out": "y.mp4"})
    assert t.poll(tid, timeout_s=0.1)["state"] == "done"


def test_run_wrapper_records_result(tmp_path=None):
    t = _store(tmp_path)
    res = t.run("qa", {"file": "a.mp4"}, lambda p: {"ok": True, "file": p["file"]})
    assert res["state"] == "done"
    assert t.status(res["id"])["result"]["file"] == "a.mp4"


def test_bad_id_rejected(tmp_path=None):
    t = _store(tmp_path)
    with pytest.raises(TaskError):
        t.status("../etc/passwd")


if __name__ == "__main__":
    import inspect

    failed = 0
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_") or not callable(fn):
            continue
        kw = {}
        if "tmp_path" in inspect.signature(fn).parameters:
            kw["tmp_path"] = tempfile.mkdtemp()
        try:
            fn(**kw)
            print("PASS", name)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print("FAIL", name, "—", type(e).__name__, e)
    print(f"\n{failed} failed")
    sys.exit(1 if failed else 0)
