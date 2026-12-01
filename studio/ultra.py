"""최종 고급 검증 계층 — Claude Ultra API (선택). 키는 절대 출력·커밋하지 않는다.

키 위치(우선순위)
1) 환경변수 `ANTHROPIC_API_KEY`
2) `work/.secrets/anthropic-ultra.env` (로컬 전용, 두 저장소 `.gitignore` 가 `.env`·`*.env`·`.secrets/` 를 막는다)

이 모듈은 조용하다: 키 값을 로그·JSON·예외 메시지에 담지 않고, `explain()` 은 '설정됨/모델명'만 말한다.
용도는 **최종 고급 검증**(제미나이 풀 교차검수 뒤 게이트) 하나이며, 없으면 파이프라인은 그 단계를
`skipped` 로 남기고 진행한다(웹 제미나이 풀이 기본 축이라는 원칙은 그대로).
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parents[1]
SECRET_ENV = WORKSPACE / "work" / ".secrets" / "anthropic-ultra.env"
ENDPOINT = "https://api.anthropic.com/v1/messages"
DEFAULT_MODEL = os.environ.get("ANTHROPIC_MODEL", "").strip() or "claude-opus-5-5"
#: 은퇴·미지원 모델(HTTP 404)을 만나면 이 순서로 한 번 더 시도한다. 2026-12-01 `claude-sonnet-4-5` 은퇴 확인.
FALLBACK_MODELS = [m for m in ("claude-sonnet-5-5", "claude-haiku-5-5") if m != DEFAULT_MODEL]
API_VERSION = "2023-06-01"


def _read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            out[key.strip()] = value.strip().strip("'\"")
    except Exception:
        return {}
    return out


def api_key() -> str:
    env = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if env:
        return env
    return _read_env_file(SECRET_ENV).get("ANTHROPIC_API_KEY", "").strip()


def configured() -> bool:
    return bool(api_key())


def explain() -> dict:
    """공개 가능한 요약 — 키 원문·앞뒤 조각은 담지 않는다."""
    return dict(
        schema="ultra_tier@1",
        configured=configured(),
        model=DEFAULT_MODEL if configured() else "",
        source=("env" if os.environ.get("ANTHROPIC_API_KEY", "").strip()
                else ("work/.secrets/anthropic-ultra.env" if configured() else "")),
        role="최종 고급 검증(제미나이 풀 교차검수 뒤 게이트) — 없으면 생략",
    )


def redact(text: str) -> str:
    """오류 메시지에 키가 섞여 나오는 사고를 막는다."""
    key = api_key()
    if key and key in text:
        text = text.replace(key, "***")
    return text[:400]


def review(prompt: str, *, max_tokens: int = 2048, timeout: int = 180,
           model: str = "") -> dict:
    key = api_key()
    if not key:
        return dict(ok=False, code="NO_SECRET", error="ANTHROPIC_API_KEY 없음")
    body = {
        "model": model or DEFAULT_MODEL,
        "max_tokens": max_tokens,
        # temperature 는 2026년 모델(opus-5-5 등)에서 deprecated — 보내면 HTTP 400.
        "messages": [{"role": "user", "content": prompt}],
    }
    return _post(body, timeout=timeout)


def _post(body: dict, *, timeout: int = 180, retry: bool = True) -> dict:
    """한 번의 호출. 모델이 은퇴해 404 면 FALLBACK_MODELS 로 한 번 더(사실은 model 필드에 남긴다)."""
    key = api_key()
    req = urllib.request.Request(
        ENDPOINT, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"content-type": "application/json", "x-api-key": key,
                 "anthropic-version": API_VERSION})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
            payload = json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = redact((exc.read() or b"").decode("utf-8", "replace"))
        if retry and exc.code == 404 and FALLBACK_MODELS:
            alt = FALLBACK_MODELS.pop(0)
            FALLBACK_MODELS.append(alt)
            nxt = dict(body, model=alt)
            out = _post(nxt, timeout=timeout, retry=False)
            out["fallback_from"] = body.get("model", "")
            return out
        return dict(ok=False, code=f"HTTP_{exc.code}", error=f"HTTP {exc.code}",
                    detail=detail, model=body.get("model", ""),
                    ms=int((time.time() - t0) * 1000))
    except Exception as exc:  # noqa: BLE001
        return dict(ok=False, code="ERROR", error=redact(str(exc)),
                    model=body.get("model", ""), ms=int((time.time() - t0) * 1000))
    try:
        parts = payload.get("content") or []
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    except Exception as exc:  # noqa: BLE001
        return dict(ok=False, code="INVALID_RESPONSE", error=redact(str(exc)))
    return dict(ok=True, text=text, model=payload.get("model", body["model"]),
                stop_reason=payload.get("stop_reason", ""),
                usage=payload.get("usage", {}), ms=int((time.time() - t0) * 1000))


def script_prompt(product: dict, intel: dict) -> str:
    """4단 대본 프롬프트 — 문장 규칙은 `studio.script_engine` 한 곳에 있다.

    ultra 는 '어떻게 호출하는가'만 담당하고, 프롬프트 본문은 엔진 모듈이 만든다.
    그래야 룰 검사(`script_rules`)와 프롬프트가 같은 구조를 본다.
    """
    from . import script_engine

    return script_engine.prompt_for(product, intel)


def write_script(product: dict, intel: dict, *, max_tokens: int = 4000,
                 timeout: int = 180) -> dict:
    """Claude 로 4단 대본 생성 — 실패는 실패로 돌려준다(폴백은 호출자가).

    `max_tokens` 는 넉넉해야 한다: 2026년 모델은 thinking 토큰을 먼저 쓰므로
    작게 잡으면 본문이 비어 온다(2026-12-01 실측: 20토큰 → 빈 응답).
    """
    if not configured():
        return dict(ok=False, code="NO_SECRET", text="", model="")
    res = review(script_prompt(product, intel), max_tokens=max_tokens, timeout=timeout)
    out = dict(ok=bool(res.get("ok") and str(res.get("text") or "").strip()),
               text=res.get("text", "") if res.get("ok") else "",
               model=res.get("model", ""), code=res.get("code", ""),
               usage=res.get("usage", {}), fallback_from=res.get("fallback_from", ""))
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    ap = argparse.ArgumentParser(prog="studio.ultra", description="Claude Ultra 최종 검증(선택)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p = sub.add_parser("review")
    p.add_argument("--prompt-file", required=True)
    s = sub.add_parser("script", help="리뷰 분석으로 4단 대본 생성(상품ID)")
    s.add_argument("product_id")
    s.add_argument("--products", default="", help="상품 DB/제휴 수집 JSON 경로")
    args = ap.parse_args(argv)
    if args.cmd == "status":
        print(json.dumps(explain(), ensure_ascii=False, indent=1))
        return 0 if configured() else 1
    if args.cmd == "script":
        from . import product_intel

        path = args.products
        if not path:
            from tools.autopilot_pipeline import DEFAULT_PRODUCTS

            path = str(DEFAULT_PRODUCTS)
        db = json.loads(Path(path).read_text(encoding="utf-8"))
        items = db.get("items") or db.get("products") or []
        prod = next((x for x in items if str(x.get("id") or x.get("product_id")) == args.product_id), None)
        if not prod:
            print(json.dumps({"ok": False, "error": f"상품 없음: {args.product_id}"}, ensure_ascii=False))
            return 2
        intel = product_intel.plan(prod)
        res = write_script(prod, intel)
        print(json.dumps(dict(ok=res.get("ok"), model=res.get("model"), intel_source=intel.get("source"),
                              text=res.get("text", "")[:4000]), ensure_ascii=False, indent=1))
        return 0 if res.get("ok") else 1
    prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    result = review(prompt)
    result.pop("detail", None)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
