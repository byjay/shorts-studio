"""HTTP 계층 — 호스트별 간격 제한, 한 번만 시도, 실패는 그대로 올린다.

재시도로 차단을 뚫지 않는다. 429/403은 그 자체로 '여기서 멈춘다'는 신호이고,
네트워크 어댑터는 그 신호를 상태로 남긴다. 전송 함수는 주입 가능해서
테스트가 실제 네트워크 없이 같은 경로를 검증할 수 있다.
"""
from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

USER_AGENT = "ShortsStudioAffiliateBot/1.0 (+https://github.com/byjay/shorts-studio; contact via repo)"


@dataclass
class Response:
    status: int
    body: str = ""
    headers: dict = field(default_factory=dict)

    def json(self) -> dict:
        try:
            return json.loads(self.body or "{}")
        except ValueError as exc:
            raise ApiError(f"JSON 아님(HTTP {self.status}): {self.body[:160]}") from exc


class ApiError(RuntimeError):
    """API가 오류를 돌려줬거나 응답을 해석할 수 없다."""

    def __init__(self, message: str, status: int | None = None, code: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def urllib_transport(method: str, url: str, headers: dict, body: bytes | None,
                     timeout: float) -> Response:
    req = urllib.request.Request(url, data=body, method=method)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (고정 https 호스트)
            raw = resp.read(8_000_000)
            return Response(resp.status, raw.decode(resp.headers.get_content_charset() or "utf-8", "replace"),
                            dict(resp.headers))
    except urllib.error.HTTPError as exc:
        raw = exc.read() if hasattr(exc, "read") else b""
        return Response(exc.code, raw.decode("utf-8", "replace"), dict(exc.headers or {}))
    except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
        raise ApiError(f"연결 실패: {exc}") from exc


class RateLimiter:
    """호스트마다 최소 간격. 같은 호스트를 병렬로 두드리지 않는다."""

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self._last: dict[str, float] = {}
        self.clock = clock
        self.sleep = sleep

    def wait(self, url: str, min_interval: float) -> float:
        host = urllib.parse.urlparse(url).hostname or ""
        last = self._last.get(host)
        now = self.clock()
        waited = 0.0
        if last is not None and min_interval > 0:
            gap = min_interval - (now - last)
            if gap > 0:
                self.sleep(gap)
                waited = gap
                now = self.clock()
        self._last[host] = now
        return waited


class HttpClient:
    def __init__(self, transport: Callable[..., Response] = urllib_transport,
                 limiter: RateLimiter | None = None, timeout: float = 20.0,
                 user_agent: str = USER_AGENT):
        self.transport = transport
        self.limiter = limiter or RateLimiter()
        self.timeout = timeout
        self.user_agent = user_agent
        self.requests = 0

    def request(self, method: str, url: str, *, headers: dict | None = None,
                body: bytes | None = None, json_body: dict | None = None,
                min_interval: float = 1.0) -> Response:
        hdrs = {"User-Agent": self.user_agent, "Accept": "application/json"}
        hdrs.update(headers or {})
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json;charset=UTF-8")
        self.limiter.wait(url, min_interval)
        self.requests += 1
        return self.transport(method, url, hdrs, body, self.timeout)

    def get_json(self, url: str, *, headers: dict | None = None,
                 min_interval: float = 1.0) -> dict:
        resp = self.request("GET", url, headers=headers, min_interval=min_interval)
        return _expect_ok(resp)

    def post_json(self, url: str, payload: dict, *, headers: dict | None = None,
                  min_interval: float = 1.0) -> dict:
        resp = self.request("POST", url, headers=headers, json_body=payload,
                            min_interval=min_interval)
        return _expect_ok(resp)


def _expect_ok(resp: Response) -> dict:
    if resp.status == 429:
        raise ApiError("HTTP 429 — 호출 한도. 더 두드리지 않는다", 429, "rate_limited")
    if resp.status in (401, 403):
        raise ApiError(f"HTTP {resp.status} — 인증·권한 거부", resp.status, "auth")
    if not 200 <= resp.status < 300:
        raise ApiError(f"HTTP {resp.status}: {resp.body[:200]}", resp.status, "http")
    return resp.json()
