"""교차 검수 게이트 — 다른 모델(Codex/GPT)에게 읽기 전용으로 검토를 맡기고, 인용을 재확인한다.

출처: `openai/codex-plugin-cc` (Apache-2.0, 2026-03) 와 그 사용법을 다룬 영상
`youtu.be/ifJ1xw-Igi0`(2026-11-30, Faceless A.I Lab). 영상의 두 방법(플러그인 / `codex exec`)은
같은 일을 한다: **한 모델이 만들고 다른 모델이 읽기 전용으로 검토**한다.

영상에서 가장 값어치 있는 관찰 두 가지
  1. `--sandbox read-only` — 검수자는 파일을 바꿀 수 없다. 검토와 수정을 분리한다.
  2. **검수 결과의 인용은 틀릴 수 있다** — 심어 둔 버그 3개는 다 찾았지만 줄 번호는 틀렸고,
     줄 번호를 붙인 파일을 주고 다시 시키니 9·12·14줄을 정확히 짚었다. 즉 "찾았다"는 말과
     "그 자리에 있다"는 사실은 다르므로 **참조를 기계적으로 재확인**해야 한다.

그래서 이 모듈은 리뷰 결과를 그대로 믿지 않는다:
    review()            — codex exec 로 검토 실행(없으면 ok=None, '미설치'를 정직하게)
    verify_references() — 결과에 적힌 `파일:줄` 이 실제로 있는지, 줄 수가 맞는지 검사
    gate()              — 위 둘을 합쳐 통과/보류 판정

    from studio import review_gate as RG
    r = RG.gate(["studio/finish35.py"], focus="톤 커브가 흰색을 보존하는가")
    r["verdict"]   # "pass" | "hold" | "unavailable"

설계 원칙: codex 가 없으면 **실패가 아니라 '검수 불가'** 로 남긴다(없는 도구를 있는 척하지 않음).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess

DEFAULT_BINARY = os.environ.get("SHORTS_CODEX_BIN", "codex")
# 결과에서 찾을 참조 표기: path.py:123, path.py 123, `path` L123, 123번째 줄
_REF_PATTERNS = [
    re.compile(r"([\w./\-]+\.(?:py|js|ts|tsx|json|md|css|html))[:\s]+L?(\d{1,5})"),
    re.compile(r"`([\w./\-]+)`\s*(?:L|line|줄)\s*(\d{1,5})", re.IGNORECASE),
]


def available(binary: str = DEFAULT_BINARY) -> bool:
    return bool(shutil.which(binary))


def _prompt(paths: list[str], focus: str) -> str:
    files = "\n".join(f"- {p}" for p in paths)
    return (f"Read-only code review. Files:\n{files}\n"
            f"Focus: {focus or 'correctness and regressions'}\n"
            "For every issue, cite the exact file and line as `path:line`. "
            "Do not modify files. If you cite a line, make sure the line number is correct.")


def review(paths: list[str], focus: str = "", timeout: int = 300,
           binary: str = DEFAULT_BINARY) -> dict:
    """`codex exec --skip-git-repo-check --sandbox read-only` 로 검토를 받는다."""
    if not available(binary):
        return {"ok": None, "reason": f"{binary} 미설치 — 검수 불가(실패로 보지 않는다)",
                "output": "", "cmd": None}
    cmd = [binary, "exec", "--skip-git-repo-check", "--sandbox", "read-only", _prompt(paths, focus)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": None, "reason": "검수 타임아웃", "output": "", "cmd": cmd[:3]}
    out = (p.stdout or "") + (p.stderr or "")
    return {"ok": p.returncode == 0, "reason": None if p.returncode == 0 else f"rc={p.returncode}",
            "output": out[-20000:], "cmd": cmd}


def verify_references(text: str, root: str = ".") -> dict:
    """리뷰가 인용한 `파일:줄` 을 실제 파일과 대조한다. 틀린 인용은 '검증 실패'로 센다."""
    found, seen = [], set()
    for pat in _REF_PATTERNS:
        for path, line in pat.findall(text or ""):
            key = (path, int(line))
            if key in seen:
                continue
            seen.add(key)
            full = path if os.path.isabs(path) else os.path.join(root, path)
            exists = os.path.exists(full)
            n = 0
            if exists:
                try:
                    with open(full, encoding="utf-8", errors="ignore") as fh:
                        n = sum(1 for _ in fh)
                except OSError:
                    n = 0
            found.append({"path": path, "line": int(line), "exists": exists,
                          "lines": n, "in_range": bool(exists and 1 <= int(line) <= max(1, n))})
    bad = [r for r in found if not (r["exists"] and r["in_range"])]
    return {"refs": found[:40], "count": len(found), "invalid": bad[:10],
            "invalid_count": len(bad), "ok": (len(found) > 0 and not bad)}


def gate(paths: list[str], focus: str = "", root: str = ".",
         binary: str = DEFAULT_BINARY, timeout: int = 300) -> dict:
    """검토 → 인용 재확인 → 판정. verdict: pass | hold | unavailable."""
    r = review(paths, focus, timeout, binary)
    if r["ok"] is None:
        return {"verdict": "unavailable", "reason": r["reason"], "review": r}
    if not r["ok"]:
        return {"verdict": "hold", "reason": r["reason"], "review": r}
    refs = verify_references(r["output"], root)
    if refs["count"] and not refs["ok"]:
        return {"verdict": "hold", "reason": "리뷰 인용이 실제 파일·줄과 맞지 않음",
                "review": r, "references": refs}
    return {"verdict": "pass", "reason": "이슈 없음 또는 인용 전부 확인됨",
            "review": r, "references": refs}


if __name__ == "__main__":
    import json
    import sys

    paths = sys.argv[1:] or ["studio/finish35.py"]
    print(json.dumps({k: v for k, v in gate(paths, root=".").items() if k != "review"},
                     ensure_ascii=False, indent=1))
