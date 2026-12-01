"""Elicitation — 되돌릴 수 없는 작업 전에 '대상 이름'을 직접 입력받는 확인 게이트.

왜 이름을 받는가
----------------
MCP 개편(2026-11-24)의 Elicitation 은 서버가 결제·삭제 같은 작업을 멈추고 사용자에게
확인을 요구하는 기능이다. 실제 사례가 깃허브였다: AI 가 저장소를 지우려 하면 **삭제할
저장소 이름을 직접 입력**하기 전에는 진행하지 않는다. "예/아니오" 버튼과 결정적으로
다른 점은, 확인하는 사람이 **무엇이 지워지는지 알고 있는지**를 강제한다는 것이다.

우리 파이프라인에서 되돌릴 수 없는 작업은 셋이다:
  · 발행(live 업로드) — 한 번 올라가면 조회수·댓글이 붙고, 지워도 흔적이 남는다
  · 삭제(R2 오브젝트·원장 행)
  · 배포(Pages/Worker 프로덕션)

그래서 이름을 그대로 요구한다. 대상이 여러 개면 **대상 수만큼** 받는다(하나로 뭉뚱그리면
'무엇이 지워지는지' 확인이 아니다).

감사 기록: 모든 요청·응답을 JSONL 로 남긴다(누가·언제·무엇을·통과/거부).

    from studio.elicit import Gate
    g = Gate("state/elicit.jsonl")
    req = g.request("publish", "gisaclub:cp-7232503577-ahc-spf50-pa-bfc75d",
                    "유튜브 공개 발행")
    g.answer(req, input(req.prompt))     # 이름이 정확히 같아야 통과
"""
from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field


class Declined(RuntimeError):
    """확인이 거부되었거나 이름이 맞지 않아 작업을 진행하지 않는다."""


@dataclass
class Request:
    id: str
    action: str
    target: str
    reason: str
    created_at: float
    answered_at: float | None = None
    allowed: bool | None = None
    attempts: int = 0
    answers: list[str] = field(default_factory=list)

    @property
    def prompt(self) -> str:
        return (f"[{self.action}] {self.reason}\n"
                f"계속하려면 대상을 그대로 입력하세요: {self.target}\n> ")

    @property
    def pending(self) -> bool:
        return self.answered_at is None


class Gate:
    """요청 → 확인 → 감사기록. 상태 파일이 없어도 동작한다(기록만 생략)."""

    def __init__(self, audit_path: str | None = None, max_attempts: int = 3):
        self.audit_path = audit_path
        self.max_attempts = max_attempts
        self._reqs: dict[str, Request] = {}

    # ------------------------------------------------------------------ 요청
    def request(self, action: str, target: str, reason: str = "") -> Request:
        if not str(target).strip():
            raise ValueError("확인 대상(target)이 비어 있다 — 무엇을 하는지 특정할 수 없다")
        req = Request(id="elr_" + uuid.uuid4().hex[:12], action=action,
                      target=str(target).strip(), reason=reason or action,
                      created_at=time.time())
        self._reqs[req.id] = req
        self._audit({"event": "request", **asdict(req)})
        return req

    # ------------------------------------------------------------------ 응답
    def answer(self, req: Request, text: str) -> bool:
        if not req.pending:
            return bool(req.allowed)
        req.attempts += 1
        req.answers.append(str(text))
        if str(text).strip() == req.target:
            req.allowed = True
            req.answered_at = time.time()
        elif req.attempts >= self.max_attempts:
            req.allowed = False
            req.answered_at = time.time()
        self._audit({"event": "answer", "id": req.id, "allowed": req.allowed,
                     "attempts": req.attempts, "answer": str(text)[:120]})
        return bool(req.allowed)

    def confirm(self, action: str, target: str, given: str | None = None,
                reason: str = "", interactive: bool | None = None) -> Request:
        """한 번에 확인까지. `given` 이 있으면 그 값으로, 없으면 대화형으로 묻는다.

        interactive 기본값: stdin 이 TTY 일 때만 묻는다(자동화·CI 를 막지 않는다).
        """
        req = self.request(action, target, reason)
        if given is not None:
            ok = self.answer(req, given)
            if not ok:
                raise Declined(f"확인 실패: '{given}' ≠ '{target}' ({req.attempts}회)")
            return req
        if interactive is None:
            interactive = _is_tty()
        if not interactive:
            req.allowed = False
            req.answered_at = time.time()
            self._audit({"event": "no_input", "id": req.id,
                         "detail": "비대화형 실행 — 확인 입력 없음"})
            raise Declined(f"확인이 필요한 작업이다(대상: {target}). "
                           f"대화형 실행에서 이름을 입력하거나 confirm(target=...) 로 명시하세요.")
        while req.pending:
            try:
                entered = input(req.prompt)
            except EOFError:
                entered = ""
            if self.answer(req, entered):
                return req
            print(f"  이름이 다릅니다({req.attempts}/{self.max_attempts}).")
        raise Declined(f"확인 거부: {action} {target}")

    # ------------------------------------------------------------------ 조회
    def pending(self) -> list[Request]:
        return [r for r in self._reqs.values() if r.pending]

    # ------------------------------------------------------------------ 기록
    def _audit(self, row: dict) -> None:
        if not self.audit_path:
            return
        d = os.path.dirname(self.audit_path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(self.audit_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **row},
                                ensure_ascii=False) + "\n")


def _is_tty() -> bool:
    try:
        return bool(getattr(os.sys.stdin, "isatty", lambda: False)())
    except Exception:
        return False


def require(action: str, target: str, given: str | None,
            audit_path: str | None = None, reason: str = "") -> bool:
    """편의 함수: 통과하면 True, 아니면 Declined."""
    Gate(audit_path).confirm(action, target, given, reason, interactive=False)
    return True


if __name__ == "__main__":
    import sys

    # 데모: python3 -m studio.elicit "publish" "gisaclub:cp-001"
    if len(sys.argv) >= 3:
        try:
            Gate("state/elicit.jsonl").confirm(sys.argv[1], sys.argv[2],
                                              sys.argv[3] if len(sys.argv) > 3 else None,
                                              interactive=False)
            print("허용")
        except Declined as e:
            print("거부 —", e)
            sys.exit(2)
    else:
        print(__doc__)
