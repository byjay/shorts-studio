"""교차 검수 게이트 회귀 테스트 — codex 미설치 처리, 인용 재확인, 판정.

    python3 -m pytest tests/test_review_gate.py -q
"""
from __future__ import annotations

import os
import stat
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from studio import review_gate as RG  # noqa: E402


def _fake_codex(dir_: str, answer: str) -> str:
    """codex 대신 고정 답변을 뱉는 실행 파일."""
    p = os.path.join(dir_, "codex")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\ncat <<'EOF'\n" + answer + "\nEOF\n")
    os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
    return p


def test_missing_binary_is_unavailable_not_failure():
    g = RG.gate(["studio/finish35.py"], binary="/nonexistent/codex-xyz")
    assert g["verdict"] == "unavailable"
    assert "미설치" in g["reason"]


def test_verify_references_accepts_true_citation(tmp_path=None):
    d = tmp_path or tempfile.mkdtemp()
    f = os.path.join(str(d), "a.py")
    open(f, "w", encoding="utf-8").write("x = 1\ny = 2\nz = 3\n")
    res = RG.verify_references("버그: a.py:2 에서 y 가 틀렸다", root=str(d))
    assert res["count"] == 1 and res["ok"] is True


def test_verify_references_flags_wrong_line_and_missing_file(tmp_path=None):
    d = tmp_path or tempfile.mkdtemp()
    f = os.path.join(str(d), "a.py")
    open(f, "w", encoding="utf-8").write("x = 1\n")
    res = RG.verify_references("a.py:99 는 범위 밖, `nope.py` L3 은 없는 파일", root=str(d))
    assert res["ok"] is False and res["invalid_count"] == 2


def test_gate_holds_when_citation_is_wrong(tmp_path=None):
    d = tmp_path or tempfile.mkdtemp()
    open(os.path.join(str(d), "a.py"), "w", encoding="utf-8").write("x = 1\n")
    binary = _fake_codex(str(d), "문제: a.py:77 에서 실수")
    g = RG.gate(["a.py"], root=str(d), binary=binary)
    assert g["verdict"] == "hold"
    assert "인용" in g["reason"]


def test_gate_passes_with_verified_citation(tmp_path=None):
    d = tmp_path or tempfile.mkdtemp()
    open(os.path.join(str(d), "a.py"), "w", encoding="utf-8").write("x = 1\ny = 2\n")
    binary = _fake_codex(str(d), "확인: a.py:2 는 정상")
    g = RG.gate(["a.py"], root=str(d), binary=binary)
    assert g["verdict"] == "pass"
    assert g["references"]["ok"] is True


def test_review_passes_readonly_sandbox_flag(tmp_path=None):
    d = tmp_path or tempfile.mkdtemp()
    binary = _fake_codex(str(d), "ok")
    r = RG.review(["a.py"], binary=binary)
    cmd = r["cmd"]
    assert cmd[0].endswith("codex") and cmd[1] == "exec"
    # 읽기 전용 검수 — 플래그가 빠지면 검수자가 파일을 고칠 수 있다
    assert "--sandbox" in cmd and cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert "--skip-git-repo-check" in cmd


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
