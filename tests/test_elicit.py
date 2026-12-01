"""Elicitation 게이트 회귀 테스트 — '대상 이름 그대로 입력' 확인 규칙.

    python3 -m pytest tests/test_elicit.py -q
"""
from __future__ import annotations

import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from studio import elicit  # noqa: E402


def test_exact_name_is_allowed(tmp_path=None):
    import tempfile
    d = tmp_path or tempfile.mkdtemp()
    log = os.path.join(str(d), "elicit.jsonl")
    g = elicit.Gate(log)
    req = g.request("publish", "gisaclub:cp-001", "유튜브 공개 발행")
    assert g.answer(req, "gisaclub:cp-001") is True
    assert req.allowed is True and not req.pending


def test_wrong_name_is_blocked_and_counted(tmp_path=None):
    import tempfile
    d = tmp_path or tempfile.mkdtemp()
    g = elicit.Gate(os.path.join(str(d), "elicit.jsonl"))
    req = g.request("delete", "r2://shorts/cp-001.mp4", "R2 오브젝트 삭제")
    assert g.answer(req, "cp-001") is False          # 부분 일치는 통과하지 않는다
    assert req.attempts == 1 and req.pending
    assert g.answer(req, "yes") is False
    assert g.answer(req, "r2://shorts/cp-001.mp4") is True


def test_three_failures_close_the_request(tmp_path=None):
    import tempfile
    d = tmp_path or tempfile.mkdtemp()
    g = elicit.Gate(os.path.join(str(d), "elicit.jsonl"), max_attempts=3)
    req = g.request("deploy", "pages:codeb.app", "프로덕션 배포")
    for _ in range(3):
        g.answer(req, "nope")
    assert req.allowed is False and not req.pending


def test_empty_target_is_rejected():
    g = elicit.Gate(None)
    with pytest.raises(ValueError):
        g.request("delete", "   ", "빈 대상")


def test_noninteractive_without_answer_declines(tmp_path=None):
    import tempfile
    d = tmp_path or tempfile.mkdtemp()
    g = elicit.Gate(os.path.join(str(d), "elicit.jsonl"))
    with pytest.raises(elicit.Declined):
        g.confirm("publish", "gisaclub:cp-001", given=None, interactive=False)


def test_audit_log_records_request_and_answer(tmp_path=None):
    import tempfile
    d = tmp_path or tempfile.mkdtemp()
    log = os.path.join(str(d), "elicit.jsonl")
    g = elicit.Gate(log)
    req = g.request("publish", "target-x", "이유")
    g.answer(req, "target-x")
    rows = [json.loads(l) for l in open(log, encoding="utf-8")]
    assert [r["event"] for r in rows] == ["request", "answer"]
    assert rows[1]["allowed"] is True and rows[1]["id"] == req.id


def test_require_helper():
    assert elicit.require("publish", "a:b", "a:b", audit_path=None) is True
    with pytest.raises(elicit.Declined):
        elicit.require("publish", "a:b", "b", audit_path=None)


def test_publish_live_wrong_confirm_blocks():
    """발행 스크립트 통합: 이름이 틀리면 rc=2 로 막고, 무엇이 다른지 알려준다."""
    import subprocess
    r = subprocess.run([sys.executable, "publish_all.py", "run",
                        "--video", "out/demo_motion.mp4", "--title", "t",
                        "--mode", "live", "--channel", "youtube",
                        "--confirm", "wrong-name"],
                       cwd=HERE, capture_output=True, text=True, timeout=120)
    out = (r.stdout or "") + (r.stderr or "")
    assert r.returncode == 2, out[:400]
    assert "확인 실패" in out


if __name__ == "__main__":
    import inspect
    import tempfile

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
