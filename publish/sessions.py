"""채널별 브라우저 저장 세션 — 어느 파일을 쓰고, 언제 만료되는지 한 곳에서 본다.

공식 API가 없는 채널(유튜브 스튜디오·스레드 웹·네이버·티스토리·인스타 웹)은
Playwright `storage_state` JSON 하나로 동작한다. 이 모듈은 그 파일의 위치와
상태만 다룬다 — 브라우저를 열지 않고, 쿠키 값을 읽어 밖으로 내보내지 않는다.

경로 규칙
1) 환경변수 (예: `YOUTUBE_STUDIO_SESSION=/.../yt.json`)
2) `state/sessions/<채널>.json` (있으면)
3) 없음 → 세션 필요

원칙
- 만료를 '추정'으로 통과시키지 않는다. 쿠키 만료가 지났으면 `expired=True`로 말한다.
- 만료가 없어도(session cookie) 로그인 증거가 아니다 → `verified=False`.
  실제 로그인 확인은 브라우저를 여는 쪽(`preflight` 뒤 publish)이 한다.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone

STATE_DIR = os.environ.get("PUBLISH_STATE_DIR", os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state"))
SESSION_DIR = os.path.join(STATE_DIR, "sessions")
KST = timezone(timedelta(hours=9))

# 채널 → (환경변수, 기본 파일명, 저장돼야 하는 도메인 힌트)
SESSION_ENV: dict[str, dict] = {
    "naver_blog": {"env": "NAVER_SESSION", "file": "naver.json", "domains": (".naver.com",)},
    "naver_clip": {"env": "NAVER_SESSION", "file": "naver.json", "domains": (".naver.com",)},
    "youtube_studio": {"env": "YOUTUBE_STUDIO_SESSION", "file": "youtube_studio.json",
                       "domains": (".google.com", ".youtube.com")},
    "threads": {"env": "THREADS_SESSION", "file": "threads.json", "domains": (".threads.com", ".threads.net")},
    "tistory": {"env": "TISTORY_SESSION", "file": "tistory.json", "domains": (".tistory.com", ".kakao.com")},
    "instagram": {"env": "INSTAGRAM_SESSION", "file": "instagram.json",
                  "domains": (".instagram.com",)},
}


def spec(channel: str) -> dict:
    return SESSION_ENV.get(channel, {"env": f"{channel.upper()}_SESSION",
                                     "file": f"{channel}.json", "domains": ()})


def session_path(channel: str) -> str:
    """채널의 저장 세션 경로. 없으면 빈 문자열."""
    env = spec(channel)["env"]
    value = os.environ.get(env, "").strip()
    if value:
        return value
    default = os.path.join(SESSION_DIR, spec(channel)["file"])
    return default if os.path.exists(default) else ""


def _cookie_expiry(cookie: dict) -> float:
    try:
        return float(cookie.get("expires") or -1)
    except (TypeError, ValueError):
        return -1.0


def inspect(channel: str, path: str | None = None, *, now: float | None = None) -> dict:
    """브라우저를 열지 않고 세션 파일의 상태만 본다(쿠키 값은 반환하지 않는다)."""
    path = path if path is not None else session_path(channel)
    out = dict(channel=channel, env=spec(channel)["env"], path=path or "",
               exists=False, cookies=0, domains=[], expired=False,
               soonest_expiry="", days_left=None, verified=False,
               note="")
    if not path:
        out["note"] = (f"{spec(channel)['env']} 없음 — `python publish_all.py session export "
                       f"--channel {channel}` 로 1회 로그인 후 저장")
        return out
    if not os.path.exists(path):
        out["note"] = f"세션 파일이 없다: {path}"
        return out
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        cookies = data.get("cookies") or []
    except (OSError, ValueError) as exc:
        out["note"] = f"세션 파일을 읽지 못했다: {type(exc).__name__}"
        return out

    out["exists"] = True
    out["cookies"] = len(cookies)
    out["domains"] = sorted({str(c.get("domain") or "") for c in cookies if c.get("domain")})[:8]
    now = time.time() if now is None else now
    expiries = [e for e in (_cookie_expiry(c) for c in cookies) if e > 0]
    if expiries:
        soonest = min(expiries)
        out["expired"] = soonest <= now
        out["soonest_expiry"] = datetime.fromtimestamp(soonest, KST).replace(
            microsecond=0).isoformat()
        out["days_left"] = round((soonest - now) / 86400, 1)
    out["verified"] = bool(out["exists"] and cookies and not out["expired"])
    if out["expired"]:
        out["note"] = "쿠키 만료 — 다시 로그인해 세션을 새로 저장해야 한다"
    elif cookies:
        out["note"] = "쿠키 있음(로그인 확인은 실행 시 화면으로 판정)"
    else:
        out["note"] = "쿠키 0개 — 로그인 상태가 아니다"
    return out


def all_sessions() -> list[dict]:
    return [inspect(ch) for ch in SESSION_ENV]


def save_hint(channel: str) -> str:
    """사람이 1회 로그인해 세션을 남기는 명령(문서·알림에 그대로 쓴다)."""
    target = os.path.join(SESSION_DIR, spec(channel)["file"])
    return f"python publish_all.py session export --channel {channel} --out {target}"
