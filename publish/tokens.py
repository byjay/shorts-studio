"""토큰 보관과 갱신.

원칙
- 비밀값 파일은 `state/tokens/` 아래 0600으로 두고 커밋하지 않는다(.gitignore).
- 환경변수가 있으면 그쪽이 우선이다(CI·임시 실행).
- 토큰이 없으면 채널은 NEEDS_CONFIG로 끝난다. '아마 될 것'으로 진행하지 않는다.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse

from .http import Http, PublishError, ok_json

STATE_DIR = os.environ.get("PUBLISH_STATE_DIR", os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state"))
TOKEN_DIR = os.path.join(STATE_DIR, "tokens")

GOOGLE_TOKEN = os.path.join(TOKEN_DIR, "google.json")
META_TOKEN = os.path.join(TOKEN_DIR, "meta.json")

SCOPE = "https://www.googleapis.com/auth/youtube.upload"
#: 댓글 작성(commentThreads.insert)에는 이 범위가 더 필요하다. 고정은 API 에 없다.
FORCE_SSL_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
AUTH_SCOPES = (SCOPE, FORCE_SSL_SCOPE)
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def write_secret(path: str, payload: dict) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


# ------------------------------------------------------------------ Google
def google_config() -> dict:
    cfg = _read_json(GOOGLE_TOKEN)
    for key, env in (("client_id", "GOOGLE_CLIENT_ID"), ("client_secret", "GOOGLE_CLIENT_SECRET"),
                     ("refresh_token", "GOOGLE_REFRESH_TOKEN")):
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    return cfg


def google_auth_url(client_id: str, redirect_uri: str = "urn:ietf:wg:oauth:2.0:oob") -> str:
    query = urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": " ".join(AUTH_SCOPES), "access_type": "offline", "prompt": "consent",
    })
    return f"{AUTH_URI}?{query}"


def google_scope() -> set[str]:
    """저장된 토큰의 승인 범위(없으면 빈 집합 — '아마 될 것'으로 보지 않는다)."""
    return set(str(google_config().get("scope") or "").replace(",", " ").split())


def can_comment() -> bool:
    """댓글 작성 권한이 있는지 — youtube.force-ssl 승인이 있어야 한다."""
    return FORCE_SSL_SCOPE in google_scope()


def google_exchange(code: str, client_id: str, client_secret: str,
                    http: Http | None = None, redirect_uri: str = "urn:ietf:wg:oauth:2.0:oob") -> dict:
    """1회용 코드 → refresh_token. 이 결과를 state/tokens/google.json 에 저장한다."""
    http = http or Http()
    resp = http.form("POST", TOKEN_URI, {
        "code": code, "client_id": client_id, "client_secret": client_secret,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code",
    })
    data = ok_json(resp, "Google 코드 교환")
    if not data.get("refresh_token"):
        raise PublishError("refresh_token이 오지 않았다 — prompt=consent 로 다시 승인해야 한다")
    return data


def google_access_token(http: Http | None = None) -> str:
    cfg = google_config()
    if os.environ.get("GOOGLE_ACCESS_TOKEN"):
        return os.environ["GOOGLE_ACCESS_TOKEN"]
    missing = [k for k in ("client_id", "client_secret", "refresh_token") if not cfg.get(k)]
    if missing:
        raise PublishError("Google OAuth 설정 없음: " + ", ".join(missing)
                           + " — `python publish_all.py youtube-auth` 로 1회 발급")
    http = http or Http()
    resp = http.form("POST", TOKEN_URI, {
        "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
        "refresh_token": cfg["refresh_token"], "grant_type": "refresh_token",
    })
    data = ok_json(resp, "Google 토큰 갱신")
    return data["access_token"]


# -------------------------------------------------------------------- Meta
def meta_config() -> dict:
    cfg = _read_json(META_TOKEN)
    mapping = {
        "threads_user_id": "THREADS_USER_ID", "threads_token": "THREADS_ACCESS_TOKEN",
        "ig_user_id": "IG_USER_ID", "ig_token": "IG_ACCESS_TOKEN",
        "fb_token": "META_ACCESS_TOKEN",
    }
    for key, env in mapping.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    return cfg


def threads_refresh(http: Http | None = None) -> dict:
    cfg = meta_config()
    if not cfg.get("threads_token"):
        raise PublishError("THREADS_ACCESS_TOKEN 이 없다")
    http = http or Http()
    resp = http.request("GET", "https://graph.threads.net/refresh_access_token?"
                        + urllib.parse.urlencode({"grant_type": "th_refresh_token",
                                                  "access_token": cfg["threads_token"]}))
    data = ok_json(resp, "Threads 토큰 갱신")
    cfg.update({"threads_token": data["access_token"],
                "refreshed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    write_secret(META_TOKEN, cfg)
    return data
