"""김뽕(@gimppong7) 측 코어 전환 엔진 연동 — PROTOCOL v1.0 클라이언트.

받은 문서: `memory/clones/876259fb-gimppong7/pickle/2026-12-01-0002/received/0-PROTOCOL.md`
(사본: `repos/gisablog/docs/rotation/PROTOCOL_V1.md`)

계약 요약
- `POST /v1/jobs`  JobInput → JobResult (동기, 웹 작업은 수 분)
- `GET  /v1/status` · `/v1/accounts` 계정·백엔드 상태(이메일·키 값 없음)
- `POST /v1/accounts/{id}/reset` AUTH_REQUIRED/ERROR 해제
- 인증: `SWITCHER_TOKEN` 이 있으면 `X-API-Token` 또는 `Authorization: Bearer`
- 상태: OK · RATE_LIMITED(자동 복귀) · AUTH_REQUIRED(**재시도 금지**, 사람 작업) ·
  ERROR · NO_ACCOUNT · INVALID_JOB
- kind → 웹 모드: plan=PLAN · implement=DEFAULT · refactor=MAX · research=DEEP RESEARCH ·
  api_batch=API

이 모듈은 **판단하지 않는다**. 보내고, 상태별로 분류하고, 사람 작업을 그대로 넘긴다.
분류 규칙의 단일 출처는 위 문서 §3 이며, 여기 코드가 그 표를 옮긴 것이다.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

PROTOCOL_VERSION = "1.0"
DEFAULT_URL = "http://127.0.0.1:8787"

KIND_TO_MODE = {
    "plan": "PLAN",
    "implement": "DEFAULT",
    "refactor": "MAX",
    "research": "DEEP RESEARCH",
    "api_batch": "API",
}
# 문서 §3 표 그대로. 모르는 state 는 ERROR 로 취급한다(§8).
STATE_BUCKET = {
    "OK": "success",
    "RATE_LIMITED": "retry",
    "AUTH_REQUIRED": "human",
    "NO_ACCOUNT": "human",
    "ERROR": "failed",
    "INVALID_JOB": "failed",
}
NO_RETRY_CODES = {"AUTH_REQUIRED", "API_KEY_INVALID", "NO_SECRET", "BACKEND_UNAVAILABLE",
                  "EMPTY_RESPONSE", "TASK_MODE_UNAVAILABLE", "INVALID_JOB", "INVALID_RESPONSE"}


CONFIG_PATH = Path(__file__).resolve().parents[1] / "state" / "engine.json"


def _file_config() -> dict:
    """김뽕 님이 URL·토큰을 주면 `state/engine.json` 에 넣기만 하면 된다(저장소 밖=state/ 는 gitignore)."""
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def base_url() -> str:
    return (os.environ.get("SWITCHER_URL") or _file_config().get("url") or DEFAULT_URL).rstrip("/")


def token() -> str:
    return (os.environ.get("SWITCHER_TOKEN") or str(_file_config().get("token") or "")).strip()


def configured() -> bool:
    """URL·토큰이 env 또는 state/engine.json 에 있으면 엔진을 메인으로 쓴다."""
    cfg = _file_config()
    return bool(os.environ.get("SWITCHER_URL", "").strip() or cfg.get("url"))


@dataclass
class Job:
    goal: str
    kind: str = "implement"
    gaps: list[str] = field(default_factory=list)
    context: str = ""
    constraints: list[str] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=list)
    target: str = "auto"
    model: str = ""
    prompt: str = ""
    job_id: str = ""
    max_attempts_per_account: int = 1
    meta: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return dict(
            job_id=self.job_id, kind=self.kind, goal=self.goal, gaps=self.gaps,
            context=self.context, constraints=self.constraints, acceptance=self.acceptance,
            target=self.target, model=self.model, prompt=self.prompt,
            max_attempts_per_account=self.max_attempts_per_account, meta=self.meta,
        )


def _request(path: str, method: str = "GET", body: dict | None = None,
             timeout: float = 600.0, url: str = "", api_token: str = "") -> dict:
    url = (url or base_url()).rstrip("/") + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    api_token = api_token or token()
    if api_token:
        headers["X-API-Token"] = api_token
        headers["Authorization"] = f"Bearer {api_token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310 (사용자 지정 로컬 엔진)
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return dict(ok=False, state="ERROR", code=f"HTTP_{exc.code}",
                    output=(exc.read() or b"")[:200].decode("utf-8", "replace"),
                    attempts=[], human_action=[], elapsed_ms=int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        return dict(ok=False, state="ERROR", code=f"TRANSPORT_{type(exc).__name__}",
                    output=str(exc)[:200], attempts=[], human_action=[],
                    elapsed_ms=int((time.time() - t0) * 1000))


def status(timeout: float = 15.0, **kwargs) -> dict:
    return _request("/v1/status", timeout=timeout, **kwargs)


def submit(job: Job, timeout: float = 600.0, **kwargs) -> dict:
    payload = job.as_dict()
    payload["protocol_version"] = PROTOCOL_VERSION
    return _request("/v1/jobs", method="POST", body=payload, timeout=timeout, **kwargs)


def reset_account(account_id: str, timeout: float = 20.0, **kwargs) -> dict:
    return _request(f"/v1/accounts/{account_id}/reset", method="POST", body={},
                    timeout=timeout, **kwargs)


def classify(result: dict) -> str:
    state = str(result.get("state") or "ERROR")
    if result.get("ok") and state == "OK":
        return "success"
    return STATE_BUCKET.get(state, "failed")


def retryable(result: dict) -> bool:
    """AUTH_REQUIRED 는 절대 재시도하지 않는다(PROTOCOL §1 철칙)."""
    code = str(result.get("code") or "")
    if code in NO_RETRY_CODES or result.get("state") == "AUTH_REQUIRED":
        return False
    return classify(result) in ("retry", "failed")


def human_tasks(result: dict) -> list[dict]:
    """엔진이 준 human_action 을 J-Hub 알림 형식으로 그대로 넘긴다."""
    out = []
    for item in result.get("human_action") or []:
        if not isinstance(item, dict):
            continue
        out.append(dict(kind=str(item.get("kind") or "check"),
                        account_id=str(item.get("account_id") or ""),
                        detail=str(item.get("detail") or "")[:300],
                        evidence=str(item.get("evidence") or "")[:200],
                        cooldown_s=item.get("cooldown_s")))
    return out


def submit_many(jobs: list[Job], out_dir: Path | None = None,
                sleep_between_s: float = 0.0, **kwargs) -> dict:
    """JobInput 배열 → 상태별 버킷. 파일 4개(success/retry/human/failed)로 저장한다."""
    buckets: dict[str, list] = {"success": [], "retry": [], "human": [], "failed": []}
    for job in jobs:
        result = submit(job, **kwargs)
        bucket = classify(result)
        entry = {"job": job.as_dict(), "result": result}
        if bucket == "human":
            entry["human_tasks"] = human_tasks(result)
        buckets[bucket].append(entry)
        if sleep_between_s:
            time.sleep(sleep_between_s)
    if out_dir:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for name, items in buckets.items():
            (out_dir / f"{name}.json").write_text(
                json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    return dict(schema="switcher_batch@1", protocol_version=PROTOCOL_VERSION,
                counts={k: len(v) for k, v in buckets.items()}, buckets=buckets)


def status_summary(timeout: float = 10.0, **kwargs) -> dict:
    """J-Hub 관제용 요약 — 이메일·키는 담지 않는다(PROTOCOL §4)."""
    if not configured():
        return dict(configured=False,
                    note="SWITCHER_URL 미설정 — 김뽕 측 전환 엔진을 쓰지 않고 로컬 풀(웹→API)로 돈다")
    data = status(timeout=timeout, **kwargs)
    accounts = data.get("accounts") or []
    by_state: dict[str, int] = {}
    for row in accounts:
        st = str(row.get("state") or "unknown")
        by_state[st] = by_state.get(st, 0) + 1
    return dict(
        configured=True,
        reachable=bool(data.get("accounts") is not None),
        protocol_version=data.get("protocol_version", PROTOCOL_VERSION),
        accounts=[dict(id=a.get("id"), label=a.get("label"), backend=a.get("backend"),
                       state=a.get("state"), usable=a.get("usable"),
                       remaining_today=a.get("remaining_today"),
                       cooldown_s_left=a.get("cooldown_s_left"),
                       last_error=a.get("last_error"))
                  for a in accounts],
        by_state=by_state,
        backends=data.get("backends") or {},
        error=data.get("output") if data.get("ok") is False else "",
    )
