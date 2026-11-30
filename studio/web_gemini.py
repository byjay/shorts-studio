"""Gemini **웹** 실행기 — 브라우저 로그인 세션으로 gemini/aistudio/notebooklm 을 직접 쓴다.

존 님 지시(#8558): 핵심 분석·대본·검수·코드 생성의 **기본 경로는 웹**이고 API 는 백업이다.

이 좌석의 브라우저는 읽기 전용이다(로그인·쿠키 변경이 저장되지 않음 — ROTATION_SPEC §1.4).
그래서 이 모듈은 '지금 살아 있는 세션'만 쓴다.
- 세션이 없으면 `logged_out` 으로 정직하게 돌려주고, 호출자는 API 백업으로 내려간다.
- 로그인은 **사람이** 한다(비밀번호·2단계 입력은 이 코드가 하지 않는다).
- 세션 쿠키·비밀번호는 저장하지 않는다. 상태 파일에는 `state`·`url`·`note` 만 남는다.

    python3 -m studio.web_gemini probe                 # 슬롯별 웹 세션 확인
    python3 -m studio.web_gemini ask --slot kori-cstar --prompt-file p.txt
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

# 슬롯 → Gemini 웹 authuser 인덱스. 로그인 순서에 따라 달라지므로 **기본값일 뿐**이고,
# 매 실행 probe 로 다시 확인한다(ROTATION_SPEC §1.6).
DEFAULT_USERS = {
    "kori-dss": 8,
    "kori-dss2": 1, "kori-dss3": 2, "kori-dss4": 3, "kori-dss5": 4,
    "kori-dss6": 5, "kori-dss7": 6,
    "kori-cstar": 7,
}
SURFACE_URLS = {
    "gemini": "https://gemini.google.com/u/{n}/app",
    "aistudio": "https://aistudio.google.com/u/{n}/apps",
    "notebooklm": "https://notebooklm.google.com/",
}
COMPOSER_SELECTORS = (
    "div[contenteditable='true'][role='textbox']",
    "rich-textarea div[contenteditable='true']",
    "div[contenteditable='true']",
)
RESPONSE_SELECTORS = (
    "message-content .markdown",
    "model-response message-content",
    "message-content",
)
SIGNIN_HINTS = ("accounts.google.com", "ServiceLogin", "signin/v2")
LOGOUT_TEXT = ("Sign in", "로그인", "登入")


def profile_dir() -> Path:
    env = os.environ.get("SHORTS_WEB_PROFILE", "").strip()
    if env:
        return Path(env)
    return Path.home() / ".cache" / "shorts-web-profile"


def user_index(slot) -> int:
    """슬롯 → authuser. `SHORTS_WEB_USERS`(JSON)가 있으면 그것을 먼저 본다."""
    raw = os.environ.get("SHORTS_WEB_USERS", "").strip()
    if raw:
        try:
            mapping = json.loads(raw)
            if slot.slot_id in mapping:
                return int(mapping[slot.slot_id])
        except Exception:
            pass
    return DEFAULT_USERS.get(slot.slot_id, 0)


def _launch(pw, headless: bool = True):
    from playwright.sync_api import sync_playwright  # noqa: F401  (호출자에서 이미 확인)
    kwargs = dict(
        user_data_dir=str(profile_dir()),
        headless=headless,
        locale="ko-KR",
        timezone_id="Asia/Seoul",
        viewport={"width": 1280, "height": 900},
        args=["--no-first-run", "--no-default-browser-check"],
    )
    try:
        return pw.chromium.launch_persistent_context(**kwargs)
    except Exception:
        # 프로필이 잠겨 있거나 손상됐으면 임시 프로필로 상태만 확인한다(로그인은 없다).
        kwargs["user_data_dir"] = str(Path("/tmp") / f"shorts-web-{int(time.time())}")
        return pw.chromium.launch_persistent_context(**kwargs)


def _logged_in(page, url: str) -> tuple[bool, str]:
    if any(hint in (url or "") for hint in SIGNIN_HINTS):
        return False, "accounts.google.com 으로 이동됨(세션 없음)"
    try:
        if page.locator(", ".join(COMPOSER_SELECTORS)).count():
            return True, "입력창 확인"
    except Exception:
        pass
    try:
        body = page.inner_text("body")[:4000]
    except Exception:
        body = ""
    if any(t in body for t in LOGOUT_TEXT) and "Gemini" in body:
        return False, "'Sign in / 로그인' 문구 확인"
    if body.strip():
        return False, "입력창 없음"
    return False, "빈 화면"


def probe(slot, timeout: int = 45, headless: bool = True) -> dict:
    """슬롯 하나의 웹 세션 상태. 브라우저가 없으면 state='error'."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        return dict(state="error", surface="", url="", note=f"playwright 없음: {exc}"[:160])
    n = user_index(slot)
    out = dict(state="unknown", surface="", url="", note="")
    try:
        with sync_playwright() as pw:
            ctx = _launch(pw, headless=headless)
            page = ctx.new_page()
            for surface in ("gemini", "aistudio", "notebooklm"):
                url = SURFACE_URLS[surface].format(n=n)
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
                    page.wait_for_timeout(1200)
                except Exception as exc:  # noqa: BLE001
                    out = dict(state="error", surface=surface, url=url,
                               note=f"로드 실패: {exc}"[:160])
                    continue
                ok, why = _logged_in(page, page.url)
                if ok:
                    out = dict(state="ready", surface=surface, url=page.url, note=why)
                    break
                out = dict(state="logged_out", surface=surface, url=page.url, note=why)
            ctx.close()
    except Exception as exc:  # noqa: BLE001
        return dict(state="error", surface="", url="", note=f"브라우저 실행 실패: {exc}"[:160])
    return out


def ask(slot, prompt: str, timeout: int = 180, want_json: bool = False,
        headless: bool = True) -> dict:
    """gemini 웹 입력창에 프롬프트를 넣고 응답 전문을 읽는다. 실패는 실패로 돌려준다."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        return dict(ok=False, error=f"playwright 없음: {exc}"[:160])
    n = user_index(slot)
    url = SURFACE_URLS["gemini"].format(n=n)
    try:
        with sync_playwright() as pw:
            ctx = _launch(pw, headless=headless)
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
            page.wait_for_timeout(1500)
            ok, why = _logged_in(page, page.url)
            if not ok:
                ctx.close()
                return dict(ok=False, state="logged_out", error=why, url=page.url)
            composer = page.locator(", ".join(COMPOSER_SELECTORS)).first
            composer.click()
            # 줄바꿈은 Shift+Enter 로 들어가도록 개행을 공백으로 눌러 넣는다(전송 방지).
            page.keyboard.insert_text(re.sub(r"\s*\n\s*", " ", prompt)[:8000])
            page.keyboard.press("Enter")
            last, stable, started = "", 0, time.time()
            while time.time() - started < timeout:
                page.wait_for_timeout(2500)
                text = ""
                for sel in RESPONSE_SELECTORS:
                    try:
                        loc = page.locator(sel)
                        if loc.count():
                            text = loc.last.inner_text()
                            break
                    except Exception:
                        continue
                if text and text == last:
                    stable += 1
                    if stable >= 2:
                        break
                else:
                    stable = 0
                last = text or last
            ctx.close()
            if not last.strip():
                return dict(ok=False, state="ERROR", error="빈 응답", url=url)
            return dict(ok=True, text=last, surface="gemini", url=url,
                        elapsed_s=round(time.time() - started, 1))
    except Exception as exc:  # noqa: BLE001
        return dict(ok=False, state="ERROR", error=str(exc)[:200], url=url)


def main(argv: list[str] | None = None) -> int:
    import argparse

    from . import pool as P

    ap = argparse.ArgumentParser(prog="studio.web_gemini", description="Gemini 웹 실행기")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_probe = sub.add_parser("probe")
    p_probe.add_argument("--slot", action="append", default=[])
    p_probe.add_argument("--timeout", type=int, default=45)
    p_ask = sub.add_parser("ask")
    p_ask.add_argument("--slot", required=True)
    p_ask.add_argument("--prompt-file", required=True)
    p_ask.add_argument("--timeout", type=int, default=180)
    args = ap.parse_args(argv)

    slots = P.load_slots()
    if args.cmd == "probe":
        rows = []
        for slot in slots:
            if args.slot and slot.slot_id not in args.slot:
                continue
            r = probe(slot, timeout=args.timeout)
            rows.append(dict(slot_id=slot.slot_id, masked_email=slot.masked_email, **r))
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0 if any(r["state"] == "ready" for r in rows) else 1
    slot = next((s for s in slots if s.slot_id == args.slot), None)
    if slot is None:
        print(json.dumps({"ok": False, "error": f"슬롯 없음: {args.slot}"}, ensure_ascii=False))
        return 2
    prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    result = ask(slot, prompt, timeout=args.timeout)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
