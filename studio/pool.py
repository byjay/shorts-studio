"""Gemini 풀 로테이션 — 계정 8 · 모델 여러 개 · 표면(웹/API)을 **한 묶음으로** 돌린다.

존 님 지시(2026-11-30 #8518 "무조건 제미나이 7개 풀로 돌려 같이 묶는 거 안 됐나",
#8558 "API로 하지 말고 웹상으로 하라 했자나")를 코드로 고정한 모듈이다.

원칙
1) **브라우저 웹이 기본**이다. `gemini.google.com`(Pro·Deep Research) · `aistudio.google.com` ·
   `notebooklm.google.com` 로그인 세션으로 돌리고, 세션이 없을 때만 API 키를 **보조 백업**으로 쓴다
   (`Surface.WEB` → `Surface.API`).
2) 한 계정·한 모델에 몰지 않는다. 배정은 `(슬롯, 모델)` 쌍의 결정적 라운드로빈이고,
   같은 실행 안에서 같은 쌍은 다시 쓰지 않는다. 호출은 기본 **병렬**(ThreadPool)이다.
3) 계정 상태는 **증거로만** 적는다. 웹 세션이 없으면 `logged_out`, 키가 없으면 `no_key`.
   `designssir6·7` 처럼 아직 로그인/키가 없는 슬롯은 그대로 `logged_out` 으로 남는다
   (추정으로 ready 를 만들지 않는다 — ROTATION_SPEC_V1 AC5).
4) 새 키·세션이 생기면 **자동 편입**된다: `work/gemini_keys.json`(또는 `GEMINI_KEYS_FILE`)에
   계정이 늘면 다음 실행부터 슬롯으로 잡힌다. 코드 수정이 필요 없다.

이 모듈은 판단을 하지 않는다. 여러 계정·모델의 답을 모아 **표로 세고**, 다수/만장일치/이탈만
기록한다. 최종 판단은 산출물을 검수하는 게이트(`autopilot_pipeline`)와 사람 몫이다.

    python3 -m studio.pool status                 # 풀 상태(웹 세션 확인 없이)
    python3 -m studio.pool probe                  # 웹 세션 확인(브라우저) → 상태 파일 갱신
    python3 -m studio.pool ask --prompt-file p.txt --votes 5   # 병렬 교차 검증
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable

KST = timezone(timedelta(hours=9))
REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parents[1]
STATE = REPO / "state" / "autopilot"

# 무료 티어 안에서 도는 모델만. 한 실행에서 여러 모델을 섞는다(단일 모델 의존 금지).
# 2026-12-02 15:45 KST 실측(키 5개 × 모델 6개, work/gemini_fleet/state/last_bench.json):
#   gemini-flash-lite-latest 5/5 628ms · gemini-3.5-flash-lite 5/5 589ms · gemini-3.1-flash-lite 5/5 581ms
#   gemini-flash-latest 0/5(503) · gemini-3.5-flash 0/5(503) · gemini-3.8-flash 0/5(타임아웃)
#   2.5-flash·2.5-flash-lite·2.5-pro 는 404("no longer available to new users"), 3.1-pro 는 429(무료 한도 없음)
# 그래서 **살아 있는 lite 3종만** 배정에 쓴다. 큰 모델은 FALLBACK_MODELS 뒤에 두고, 404·429·503 이면
# 다음 모델로 넘어가며 결과에 어느 모델이 실제로 답했는지 남긴다(가용 모델 수를 정직하게 표시).
MODEL_ROTATION: tuple[str, ...] = (
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)
FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-3.5-flash",
)
FALLBACK_MODEL = "gemini-flash-lite-latest"
API_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models"

# ROTATION_SPEC_V1 §1.2 — 코리 풀 8계정(웹 좌석 u/0~u/9 매핑과 별개로 슬롯 ID 로 배정).
DEFAULT_SLOTS: tuple[dict, ...] = (
    dict(slot_id="kori-dss", alias="designssir", plan="pro", tier="standard",
         web_priority=("gemini", "aistudio", "notebooklm")),
    dict(slot_id="kori-dss2", alias="designssir2", plan="free", tier="standard"),
    dict(slot_id="kori-dss3", alias="designssir3", plan="free", tier="standard"),
    dict(slot_id="kori-dss4", alias="designssir4", plan="free", tier="standard"),
    dict(slot_id="kori-dss5", alias="designssir5", plan="free", tier="standard"),
    dict(slot_id="kori-dss6", alias="designssir6", plan="free", tier="standard"),
    dict(slot_id="kori-dss7", alias="designssir7", plan="free", tier="standard"),
    dict(slot_id="kori-cstar", alias="cstarfirst", plan="pro", tier="standard",
         web_priority=("gemini", "aistudio", "notebooklm")),
)

WEB_SURFACES = ("gemini", "aistudio", "notebooklm")
# 웹 세션 증거의 유효 시간. 이 좌석은 로그인이 저장되지 않으므로(ROTATION_SPEC §1.4)
# 오래된 'ready' 를 그대로 믿으면 없는 세션에 배정하게 된다. 지나면 stale 로 내린다.
WEB_EVIDENCE_TTL_MIN = int(os.environ.get("POOL_WEB_TTL_MIN", "60"))


def now_iso() -> str:
    return datetime.now(KST).replace(microsecond=0).isoformat()


def mask_email(email: str) -> str:
    """de***@gmail.com — 원문 주소는 저장소·로그에 남기지 않는다(ROTATION_SPEC §7)."""
    if not email or "@" not in email:
        return ""
    local, _, domain = email.partition("@")
    return f"{local[:2]}***@{domain}"


def keys_file_path() -> Path:
    env = os.environ.get("GEMINI_KEYS_FILE", "").strip()
    if env:
        return Path(env)
    return WORKSPACE / "work" / "gemini_keys.json"


def slots_json_path() -> Path:
    """웹 세션 실측(김뽕 측과 공유하는 슬롯 보드). 없으면 기본값만 쓴다."""
    env = os.environ.get("ROTATION_SLOTS_JSON", "").strip()
    if env:
        return Path(env)
    return WORKSPACE / "repos" / "gisablog" / "control-tower" / "rotation" / "slots.json"


def load_api_keys(path: Path | None = None) -> dict[str, str]:
    # CI/서버: 파일 대신 환경변수로 키를 넣는다(커밋 금지).
    raw = os.environ.get("GEMINI_KEYS_JSON", "").strip()
    if raw:
        try:
            data = json.loads(raw)
            keys = {str(k): str(v) for k, v in data.items() if "@" in str(k) and str(v).strip()}
            if keys:
                return keys
        except Exception:
            pass
    single = os.environ.get("GEMINI_API_KEY", "").strip()
    if single:
        return {"designssir2@gmail.com": single}
    path = path or keys_file_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if "@" in str(k) and str(v).strip()}


def _fresh(checked_at: str, ttl_min: int | None = None) -> bool:
    if not checked_at:
        return False
    try:
        stamp = datetime.fromisoformat(checked_at)
    except Exception:
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=KST)
    return (datetime.now(KST) - stamp) <= timedelta(minutes=ttl_min or WEB_EVIDENCE_TTL_MIN)


def _slot_id_for_alias(alias: str) -> str:
    for spec in DEFAULT_SLOTS:
        if spec["alias"] == alias:
            return spec["slot_id"]
    return f"kori-{alias}"


@dataclass
class Slot:
    slot_id: str
    alias: str
    plan: str = "unknown"
    tier: str = "standard"
    email: str = ""                     # 메모리 안에서만. 파일에는 masked_email 만 쓴다.
    api_key: str = ""
    web_state: str = "unknown"          # ready | logged_out | needs_2fa | error | unknown
    web_surface: str = ""
    web_note: str = ""
    web_checked_at: str = ""
    web_url: str = ""
    masked_email_override: str = ""

    @property
    def masked_email(self) -> str:
        return mask_email(self.email) or getattr(self, "masked_email_override", "")

    @property
    def surfaces(self) -> list[str]:
        out = []
        if self.web_state == "ready":
            out.append("web")
        if self.api_key:
            out.append("api")
        return out

    @property
    def state(self) -> str:
        """배정 가능 여부를 한 값으로. 웹이 살아 있으면 웹(기본), 없으면 api_only, 둘 다 없으면 logged_out."""
        if self.web_state == "ready":
            return "ready_web"
        if self.api_key:
            return "api_only"
        if self.web_state == "needs_2fa":
            return "needs_2fa"
        return "logged_out"

    @property
    def assignable(self) -> bool:
        return self.state in ("ready_web", "api_only")

    @property
    def preferred_surface(self) -> str:
        return "web" if self.web_state == "ready" else "api"

    def as_dict(self) -> dict:
        return dict(
            slot_id=self.slot_id,
            alias=self.alias,
            masked_email=self.masked_email,
            plan=self.plan,
            tier=self.tier,
            surfaces=self.surfaces,
            state=self.state,
            web=dict(state=self.web_state, surface=self.web_surface, url=self.web_url,
                     checked_at=self.web_checked_at, note=self.web_note),
            api=bool(self.api_key),
        )


def load_slots(keys_path: Path | None = None, slots_json: Path | None = None) -> list[Slot]:
    """기본 8슬롯 + 키 파일에만 있는 계정(자동 편입) + 슬롯 보드의 웹 실측 상태."""
    keys = load_api_keys(keys_path)
    slots: dict[str, Slot] = {}
    for spec in DEFAULT_SLOTS:
        alias = spec["alias"]
        email = next((e for e in keys if e.split("@")[0].lower() == alias.lower()), "")
        slots[spec["slot_id"]] = Slot(
            slot_id=spec["slot_id"], alias=alias, plan=spec.get("plan", "unknown"),
            tier=spec.get("tier", "standard"), email=email,
            api_key=keys.get(email, "") if email else "",
        )
    # 키 파일에 새 계정(designssir6·7 등)이 추가되면 즉시 슬롯으로 편입한다.
    for email, key in keys.items():
        alias = email.split("@")[0]
        slot_id = _slot_id_for_alias(alias)
        if slot_id in slots:
            continue
        slots[slot_id] = Slot(slot_id=slot_id, alias=alias, plan="unknown",
                              tier="standard", email=email, api_key=key)

    # 에이전트가 이 좌석 브라우저로 직접 확인한 웹 상태(가장 신선한 증거)를 먼저 반영한다.
    try:
        live = json.loads((STATE / "web_state.json").read_text(encoding="utf-8"))
        for row in live.get("slots", []):
            slot = slots.get(str(row.get("slot_id", "")))
            if not slot:
                continue
            slot.web_state = str(row.get("state") or "unknown")
            slot.web_surface = str(row.get("surface") or "")
            slot.web_url = str(row.get("url") or "")
            slot.web_note = str(row.get("note") or "")
            slot.web_checked_at = str(row.get("checked_at") or "")
    except Exception:
        pass

    board = slots_json or slots_json_path()
    try:
        data = json.loads(board.read_text(encoding="utf-8"))
        for row in data.get("slots", []):
            sid = str(row.get("slot_id", ""))
            if sid not in slots:
                continue
            slot = slots[sid]
            ev = row.get("evidence") or {}
            state = str(row.get("state") or "unknown")
            surfaces = row.get("surfaces") or []
            # 브라우저 표면이 살아 있다고 기록된 경우에만 웹 ready 로 올린다(증거 필수).
            if slot.web_checked_at:
                continue          # 위의 신선한 실측을 덮어쓰지 않는다
            if "gemini" in surfaces or "aistudio" in surfaces:
                slot.web_state = "ready" if state == "ready" else state
                slot.web_surface = "gemini" if "gemini" in surfaces else "aistudio"
            elif state in ("logged_out", "needs_2fa", "disabled", "cooldown", "quota_exhausted"):
                slot.web_state = state
            slot.web_checked_at = str(ev.get("checked_at") or "")
            slot.web_url = str(ev.get("url") or "")
            slot.web_note = str(ev.get("note") or "")
            if slot.web_state == "ready" and not _fresh(slot.web_checked_at):
                slot.web_state = "stale"
                slot.web_note = (f"마지막 확인 {slot.web_checked_at or '기록 없음'} — "
                                 f"{WEB_EVIDENCE_TTL_MIN}분 지나 세션을 믿지 않는다(재확인 필요)")
            if row.get("masked_email") and not slot.email:
                slot.masked_email_override = str(row.get("masked_email") or "")
            slot.plan = str(row.get("plan") or slot.plan)
            slot.tier = str(row.get("tier") or slot.tier)
    except Exception:
        pass
    return list(slots.values())


@dataclass
class Assignment:
    slot: Slot
    model: str
    surface: str
    index: int

    def as_dict(self) -> dict:
        return dict(index=self.index, slot_id=self.slot.slot_id, masked_email=self.slot.masked_email,
                    model=self.model, surface=self.surface)


class Pool:
    """결정적 라운드로빈 배정 + 병렬 실행. 상태를 저장하지 않는 순수 실행기."""

    def __init__(self, slots: Iterable[Slot] | None = None,
                 models: Iterable[str] | None = None):
        self.slots = list(slots) if slots is not None else load_slots()
        self.models = tuple(models or MODEL_ROTATION)
        self._used: set[tuple[str, str]] = set()

    # ---------------------------------------------------------------- 상태
    def ready(self, surface: str = "any") -> list[Slot]:
        if surface == "web":
            return [s for s in self.slots if s.web_state == "ready"]
        if surface == "api":
            return [s for s in self.slots if s.api_key]
        return [s for s in self.slots if s.assignable]

    def status(self) -> dict:
        by_state: dict[str, int] = {}
        for slot in self.slots:
            by_state[slot.state] = by_state.get(slot.state, 0) + 1
        return dict(
            schema="gemini_pool@1",
            generated_at=now_iso(),
            size=len(self.slots),
            ready=len(self.ready()),
            ready_web=len(self.ready("web")),
            ready_api=len(self.ready("api")),
            logged_out=[s.slot_id for s in self.slots if s.state == "logged_out"],
            stale_web=[s.slot_id for s in self.slots if s.web_state == "stale"],
            by_state=by_state,
            models=list(self.models),
            rotation="round-robin (slot × model), parallel fan-out",
            slots=[s.as_dict() for s in self.slots],
        )

    # ---------------------------------------------------------------- 배정
    def assignments(self, count: int) -> list[Assignment]:
        """(슬롯, 모델) 쌍을 겹치지 않게 돌려준다. 웹 슬롯 먼저, 그다음 API 백업."""
        pool = self.ready("web") + [s for s in self.ready("api") if s.web_state != "ready"]
        if not pool:
            return []
        out: list[Assignment] = []
        i = 0
        while len(out) < count:
            slot = pool[len(out) % len(pool)]
            model = self.models[(len(out) // len(pool) + len(out)) % len(self.models)]
            key = (slot.slot_id, model)
            if key in self._used and len(self._used) < len(pool) * len(self.models):
                model = next(m for m in self.models if (slot.slot_id, m) not in self._used)
                key = (slot.slot_id, model)
            self._used.add(key)
            out.append(Assignment(slot=slot, model=model,
                                  surface=slot.preferred_surface, index=i))
            i += 1
        return out

    # ---------------------------------------------------------------- 호출
    def _api_call(self, slot: Slot, model: str, prompt: str, *, temperature: float,
                  max_tokens: int, json_mode: bool, timeout: int) -> dict:
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        req = urllib.request.Request(
            f"{API_ENDPOINT}/{model}:generateContent",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": slot.api_key},
            method="POST",
        )
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
                payload = json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = (exc.read() or b"")[:200].decode("utf-8", "replace")
            code = {404: "MODEL_UNAVAILABLE", 429: "RATE_LIMITED", 503: "BUSY",
                    500: "BUSY", 502: "BUSY", 504: "BUSY"}.get(exc.code, "ERROR")
            return dict(ok=False, code=code, error=f"HTTP {exc.code}", detail=detail,
                        ms=int((time.time() - t0) * 1000))
        except Exception as exc:  # noqa: BLE001
            return dict(ok=False, error=str(exc)[:200], ms=int((time.time() - t0) * 1000))
        try:
            parts = payload["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts)
        except Exception as exc:  # noqa: BLE001
            return dict(ok=False, error=f"parse: {exc}", ms=int((time.time() - t0) * 1000))
        return dict(ok=True, text=text, ms=int((time.time() - t0) * 1000),
                    usage=payload.get("usageMetadata", {}))

    def call_one(self, assignment: Assignment, prompt: str, *, temperature: float = 0.2,
                 max_tokens: int = 2048, json_mode: bool = False, timeout: int = 120) -> dict:
        slot = assignment.slot
        t0 = time.time()
        if assignment.surface == "web":
            try:
                from . import web_gemini  # 지연 임포트 — 브라우저가 없으면 API 로 내려간다

                result = web_gemini.ask(slot, prompt, timeout=timeout, want_json=json_mode)
            except Exception as exc:  # noqa: BLE001
                result = dict(ok=False, error=f"web: {exc}"[:200])
            if not result.get("ok") and slot.api_key:
                fallback = self._api_call(slot, assignment.model, prompt, temperature=temperature,
                                          max_tokens=max_tokens, json_mode=json_mode,
                                          timeout=timeout)
                fallback["fallback_from"] = "web"
                result = fallback
                assignment.surface = "api(fallback)"
        else:
            result = self._api_call(slot, assignment.model, prompt, temperature=temperature,
                                    max_tokens=max_tokens, json_mode=json_mode, timeout=timeout)
            # 모델이 사라졌거나(404) 혼잡/한도(429·503·타임아웃)면 살아 있는 다른 모델로 다시 시도한다.
            if not result.get("ok") and result.get("code") in (
                    "MODEL_UNAVAILABLE", "RATE_LIMITED", "BUSY", "ERROR", None):
                # 404 는 모든 대체 모델을, 혼잡·한도·타임아웃은 앞의 2개만 시도한다(지연 폭증 방지).
                alts = FALLBACK_MODELS if result.get("code") == "MODEL_UNAVAILABLE" else FALLBACK_MODELS[:2]
                for alt in alts:
                    if alt == assignment.model:
                        continue
                    retry = self._api_call(slot, alt, prompt, temperature=temperature,
                                           max_tokens=max_tokens, json_mode=json_mode, timeout=timeout)
                    if retry.get("ok"):
                        retry["model_fallback"] = alt
                        retry["model_requested"] = assignment.model
                        retry["model"] = alt
                        result = retry
                        break
        result.update(assignment.as_dict(), elapsed_ms=int((time.time() - t0) * 1000))
        if result.get("model_fallback"):
            result["model"] = result["model_fallback"]
            result["model_requested"] = result.get("model_requested")
        return result

    def fanout(self, prompt: str, votes: int = 0, *, parallel: bool = True,
               **kwargs) -> dict:
        """풀 전체(또는 votes 개)에 같은 프롬프트를 **동시에** 보낸다."""
        assignments = self.assignments(votes or len(self.ready()))
        if not assignments:
            return dict(schema="pool_run@1", at=now_iso(), pool=self.status(), assignments=[],
                        results=[], note="배정 가능한 슬롯이 없다(웹 세션·API 키 모두 없음)")
        if parallel and len(assignments) > 1:
            with ThreadPoolExecutor(max_workers=len(assignments)) as ex:
                results = list(ex.map(lambda a: self.call_one(a, prompt, **kwargs), assignments))
        else:
            results = [self.call_one(a, prompt, **kwargs) for a in assignments]
        # 웹 좌석이 없는 환경(이 샌드박스·CI)에서 web 배정이 통째로 실패하면,
        # 아직 안 쓴 API 슬롯으로 한 번 더 시도한다(웹 우선 → API 백업 원칙 유지).
        if any(not r.get("ok") for r in results):
            used = {a.slot.slot_id for a in assignments}
            spare = [s for s in self.ready("api") if s.slot_id not in used]
            for i, r in enumerate(results):
                if r.get("ok") or not spare:
                    continue
                slot = spare[i % len(spare)]
                retry_assignment = Assignment(slot=slot,
                                              model=self.models[0], surface="api", index=i)
                retry = self.call_one(retry_assignment, prompt, **kwargs)
                retry["fallback_from"] = r.get("surface") or r.get("state") or "web"
                results[i] = retry
                assignments[i] = retry_assignment
        return dict(
            schema="pool_run@1", at=now_iso(),
            assignments=[a.as_dict() for a in assignments],
            results=results,
            ok=sum(1 for r in results if r.get("ok")),
            failed=sum(1 for r in results if not r.get("ok")),
            distinct_slots=len({r.get("slot_id") for r in results}),
            distinct_models=len({r.get("model") for r in results}),
            surfaces=sorted({r.get("surface") for r in results}),
        )


# -------------------------------------------------------------------- 집계
def parse_json_block(text: str) -> dict | None:
    """모델 응답에서 JSON 한 덩어리를 꺼낸다(코드펜스·앞뒤 설명 허용)."""
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidate = fenced.group(1) if fenced else None
    if candidate is None:
        start, depth = None, 0
        for i, ch in enumerate(text):
            if ch == "{":
                if depth == 0:
                    start = i
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0 and start is not None:
                    candidate = text[start:i + 1]
                    break
    if candidate is None:
        return None
    try:
        value = json.loads(candidate)
    except Exception:
        return None
    return value if isinstance(value, dict) else None


def aggregate_votes(votes: list[dict], claim_key: str = "verdicts") -> dict:
    """계정·모델이 서로 다른 답을 냈을 때 **세는 것**만 한다.

    votes: [{"slot_id","model","data":{claim_key:[{id,verdict,...}]}}]
    반환: 주장별 다수결·만장일치 여부·이탈표.
    """
    per_claim: dict[str, list[dict]] = {}
    for vote in votes:
        data = vote.get("data") or {}
        for row in data.get(claim_key) or []:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            per_claim.setdefault(str(row["id"]), []).append(
                dict(verdict=str(row.get("verdict", "")).upper(),
                     slot_id=vote.get("slot_id"), model=vote.get("model"),
                     why=str(row.get("why", ""))[:200]))
    out: dict[str, dict] = {}
    for cid, rows in per_claim.items():
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
        top = max(counts.values()) if counts else 0
        leaders = [v for v, c in counts.items() if c == top]
        tie = len(leaders) > 1
        # 동률이면 다수라고 말하지 않는다(판정 보류). 1표만으로도 다수라고 말하지 않는다.
        majority = "" if (tie or len(rows) < 2) else leaders[0]
        out[cid] = dict(
            votes=counts,
            n=len(rows),
            majority=majority,
            tie=tie,
            unanimous=len(counts) == 1 and len(rows) > 1,
            dissent=[r for r in rows if r["verdict"] != majority] if majority else list(rows),
        )
    return out


# -------------------------------------------------------------------- 웹 세션
def probe_web(slots: list[Slot] | None = None, timeout: int = 45) -> dict:
    """브라우저로 각 슬롯의 Gemini 웹 로그인 상태를 확인하고 상태 파일에 남긴다.

    이 좌석은 로그인이 저장되지 않는 읽기 전용 브라우저다(ROTATION_SPEC §1.4).
    그래서 결과는 '지금 이 순간'의 상태이며, 다음 실행에서 다시 확인한다.
    """
    slots = slots or load_slots()
    try:
        from . import web_gemini
    except Exception as exc:  # noqa: BLE001
        return dict(ok=False, error=f"web_gemini 사용 불가: {exc}", slots=[])
    report = []
    for slot in slots:
        result = web_gemini.probe(slot, timeout=timeout)
        slot.web_state = result.get("state", "unknown")
        slot.web_surface = result.get("surface", "")
        slot.web_url = result.get("url", "")
        slot.web_note = result.get("note", "")
        slot.web_checked_at = now_iso()
        report.append(slot.as_dict())
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "web_state.json").write_text(
        json.dumps(dict(at=now_iso(), slots=report), ensure_ascii=False, indent=1),
        encoding="utf-8")
    return dict(ok=True, at=now_iso(), slots=report,
                ready_web=sum(1 for s in slots if s.web_state == "ready"))


# -------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="studio.pool", description="Gemini 풀 로테이션")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p_probe = sub.add_parser("probe")
    p_probe.add_argument("--timeout", type=int, default=45)
    p_ask = sub.add_parser("ask")
    p_ask.add_argument("--prompt-file", required=True)
    p_ask.add_argument("--votes", type=int, default=0, help="0이면 풀 전체")
    p_ask.add_argument("--out", default="")
    args = ap.parse_args(argv)

    pool = Pool()
    if args.cmd == "status":
        print(json.dumps(pool.status(), ensure_ascii=False, indent=1))
        return 0
    if args.cmd == "probe":
        print(json.dumps(probe_web(pool.slots, timeout=args.timeout), ensure_ascii=False, indent=1))
        return 0
    prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    run = pool.fanout(prompt, votes=args.votes, json_mode=True)
    if args.out:
        Path(args.out).write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(dict(ok=run.get("ok"), failed=run.get("failed"),
                          distinct_slots=run.get("distinct_slots"),
                          distinct_models=run.get("distinct_models"),
                          surfaces=run.get("surfaces")), ensure_ascii=False, indent=1))
    return 0 if run.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
