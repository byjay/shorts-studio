"""발행용 HTTP — 폼/JSON/이진 업로드를 한 경로로, 전송 함수는 주입 가능.

테스트는 fake transport로 같은 코드 경로를 검증한다(실제 게시 없음).
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

USER_AGENT = "ShortsStudioPublisher/1.0 (+https://github.com/byjay/shorts-studio)"


class PublishError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, payload: dict | None = None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}


@dataclass
class Resp:
    status: int
    body: bytes = b""
    headers: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self) -> dict:
        try:
            return json.loads(self.text or "{}")
        except ValueError as exc:
            raise PublishError(f"JSON 응답이 아니다(HTTP {self.status}): {self.text[:200]}",
                               self.status) from exc


def urllib_transport(method: str, url: str, headers: dict, body: bytes | None,
                     timeout: float) -> Resp:
    req = urllib.request.Request(url, data=body, method=method)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (https 고정)
            return Resp(resp.status, resp.read(), dict(resp.headers))
    except urllib.error.HTTPError as exc:
        payload = exc.read() if hasattr(exc, "read") else b""
        return Resp(exc.code, payload, dict(exc.headers or {}))
    except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
        raise PublishError(f"연결 실패: {exc}") from exc


class Http:
    def __init__(self, transport: Callable[..., Resp] = urllib_transport, timeout: float = 60.0):
        self.transport = transport
        self.timeout = timeout
        self.calls: list[dict] = []

    def request(self, method: str, url: str, *, headers: dict | None = None,
                body: bytes | None = None) -> Resp:
        hdrs = {"User-Agent": USER_AGENT}
        hdrs.update(headers or {})
        self.calls.append({"method": method, "url": url,
                           "body_len": len(body or b"")})
        return self.transport(method, url, hdrs, body, self.timeout)

    def form(self, method: str, url: str, params: dict, *, headers: dict | None = None) -> Resp:
        body = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}).encode()
        hdrs = {"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"}
        hdrs.update(headers or {})
        return self.request(method, url, headers=hdrs, body=body)

    def json(self, method: str, url: str, payload: dict, *, headers: dict | None = None) -> Resp:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs = {"Content-Type": "application/json;charset=utf-8"}
        hdrs.update(headers or {})
        return self.request(method, url, headers=hdrs, body=body)

    def upload(self, method: str, url: str, data: bytes, *, headers: dict | None = None) -> Resp:
        hdrs = {"Content-Type": "video/mp4", "Content-Length": str(len(data))}
        hdrs.update(headers or {})
        return self.request(method, url, headers=hdrs, body=data)


def ok_json(resp: Resp, what: str) -> dict:
    if 200 <= resp.status < 300:
        return resp.json()
    message = resp.text[:300]
    raise PublishError(f"{what} 실패 HTTP {resp.status}: {message}", resp.status)
