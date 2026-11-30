"""3층 실행 엔진 — 기본은 Claude Ultra, 검증은 제미나이 네온(웹), 대량은 플래시 무료 API.

존 님 확정(2026-12-01, #9557):
  1) 기본 생성·개발·핵심 처리 — Claude Ultra API (`work/.secrets/anthropic-ultra.env`)
  2) 온라인 검증 — 제미나이 네온(웹 Pro 좌석: designssir u/8 · cstarfirst u/7)
  3) 보조·대량 연동 — 플래시 무료 API 풀(designssir2~5 · cstarfirst)

규칙
- 키·세션 값은 절대 출력하지 않는다. `status()` 는 '설정됨/모델명'만 말한다.
- 윗층이 없거나 실패하면 아래층으로 내려가고, 어느 층에서 나온 결과인지 `tier` 로 남긴다.
- 검증(verify)에서 웹 네온이 없으면 API 풀 → Claude 순으로 대체하되, `tier` 를 정직히 적는다.
"""
from __future__ import annotations

from . import pool as P
from . import ultra

TIERS = {
    "primary": dict(order=1, label="Claude Ultra API", engine="studio.ultra",
                    accounts=["work/.secrets/anthropic-ultra.env"],
                    role="기본 생성·개발·핵심 처리"),
    "verify": dict(order=2, label="제미나이 네온(웹 Pro)", engine="studio.web_gemini",
                   accounts=["designssir(u/8)", "cstarfirst(u/7)"],
                   role="온라인 검증"),
    "bulk": dict(order=3, label="플래시 무료 API 풀", engine="studio.pool",
                 accounts=["designssir2~5", "cstarfirst"], role="보조·대량 연동"),
}


def status() -> dict:
    pool = P.Pool()
    ready_web = [s.slot_id for s in pool.ready("web")]
    ready_api = [s.slot_id for s in pool.ready("api")]
    return dict(
        schema="engine_tiers@1",
        primary=dict(**TIERS["primary"], configured=ultra.configured(),
                     model=ultra.explain().get("model", "") if ultra.configured() else ""),
        verify=dict(**TIERS["verify"], configured=bool(ready_web), ready=ready_web),
        bulk=dict(**TIERS["bulk"], configured=bool(ready_api), ready=ready_api),
        note="기본 Claude → 온라인 검증 제미나이 네온 → 대량 플래시 API",
    )


def _claude(prompt: str, *, max_tokens: int) -> dict:
    res = ultra.review(prompt, max_tokens=max_tokens)
    if res.get("ok") and (res.get("text") or "").strip():
        return dict(ok=True, text=res["text"], tier="primary", engine="claude",
                    model=res.get("model", ""), code="")
    return dict(ok=False, text="", tier="primary", engine="claude",
                model=res.get("model", ""), code=res.get("code", "") or "claude_failed")


def _web(prompt: str, *, timeout: int = 180, want_json: bool = True) -> dict:
    slots = P.Pool().ready("web")
    if not slots:
        return dict(ok=False, text="", tier="verify", engine="gemini_web", code="web_offline")
    from . import web_gemini

    last = ""
    for slot in slots:
        try:
            res = web_gemini.ask(slot, prompt, timeout=timeout, want_json=want_json)
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {exc}"[:160]
            continue
        if res.get("ok") and (res.get("text") or "").strip():
            return dict(ok=True, text=res["text"], tier="verify", engine="gemini_web",
                        model=slot.slot_id, code="")
        last = str(res.get("error") or res.get("state") or "")[:160]
    return dict(ok=False, text="", tier="verify", engine="gemini_web", code=last or "web_failed")


def _flash(prompt: str, *, json_mode: bool, timeout: int = 120) -> dict:
    fan = P.Pool().fanout(prompt, votes=2, json_mode=json_mode, timeout=timeout)
    good = [r for r in (fan.get("results") or []) if r.get("ok") and r.get("text")]
    if not good:
        return dict(ok=False, text="", tier="bulk", engine="flash_api", code="api_failed")
    return dict(ok=True, text=good[0]["text"], tier="bulk", engine="flash_api",
                model=good[0].get("model", ""), votes=len(good), code="")


def generate(prompt: str, *, max_tokens: int = 2048, json_mode: bool = False,
             timeout: int = 180) -> dict:
    """기본 생성 — Claude → 제미나이 웹 → 플래시 API 순. 어느 층인지 함께 돌려준다."""
    if ultra.configured():
        first = _claude(prompt, max_tokens=max_tokens)
        if first["ok"]:
            return first
    second = _web(prompt, timeout=timeout, want_json=json_mode)
    if second["ok"]:
        return second
    third = _flash(prompt, json_mode=json_mode, timeout=timeout)
    if third["ok"]:
        return third
    return dict(ok=False, text="", tier="none", engine="none",
                code=f"{first_code(ultra)}/{second['code']}/{third['code']}")


def first_code(module) -> str:
    return "primary_off" if not module.configured() else "primary_failed"


def verify(prompt: str, *, timeout: int = 180) -> dict:
    """온라인 검증 — 제미나이 네온(웹) 우선, 없으면 API 풀, 마지막 Claude."""
    web = _web(prompt, timeout=timeout)
    if web["ok"]:
        return web
    flash = _flash(prompt, json_mode=True, timeout=timeout)
    if flash["ok"]:
        flash["fallback_from"] = "web"
        return flash
    if ultra.configured():
        claude = _claude(prompt, max_tokens=2048)
        if claude["ok"]:
            claude["fallback_from"] = "web"
            return claude
    return dict(ok=False, text="", tier="none", engine="none",
                code=f"{web['code']}/{flash['code']}")
