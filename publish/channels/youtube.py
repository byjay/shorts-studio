"""YouTube Data API v3 — videos.insert (resumable 업로드).

사실 관계(2026-11-30 확인, developers.google.com)
- 엔드포인트: POST https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status
- 권한: https://www.googleapis.com/auth/youtube.upload (OAuth 2.0, refresh token 필요)
- 할당량: 2026-06-01부터 videos.insert 는 자체 버킷. 기본 100회/일, 호출당 1.
  (2025-12 이전의 '1600 units' 는 옛 값이다.)
- 2026-11-02부터 **미검수(unverified) API 프로젝트의 업로드도 비공개로 잠기지 않는다**.
  2020-07-28 정책은 폐기됐다. 다만 OAuth 동의화면이 '테스트' 상태면 refresh token이
  7일 만료되고 테스트 사용자만 승인할 수 있다 → 상시 운영은 앱 게시(또는 내부 사용자 유형) 필요.
- 쇼츠로 노출되려면 세로 영상 + 3분 이내. 이 스크립트는 길이를 바꾸지 않는다.

AI 생성 장면이 있으면 status.containsSyntheticMedia=true 를 넣는다(플랫폼 고지).
"""
from __future__ import annotations

import json
import os
from datetime import datetime

from ..gate import LIMITS
from ..http import Http, PublishError, ok_json
from ..tokens import google_access_token
from .base import Channel, ChannelResult, Outcome

UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
DAILY_UPLOAD_QUOTA = 100


def publish_at(value: str) -> str:
    """'2026-12-02 09:00' → '2026-12-02T09:00:00+09:00' (KST)."""
    text = (value or "").strip()
    if not text:
        return ""
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text.replace("Z", "+0000"), fmt)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
            return parsed.isoformat()
        except ValueError:
            continue
    raise PublishError(f"예약 시각 형식을 해석할 수 없다: {value!r} (예: '2026-12-02 09:00')")


class YouTubeChannel(Channel):
    name = "youtube"
    label = "YouTube 쇼츠"

    def __init__(self, http: Http | None = None):
        self.http = http or Http(timeout=300)
        self.last_request: dict = {}

    def preflight(self, job) -> tuple[Outcome, str]:
        from ..tokens import google_config

        cfg = google_config()
        missing = [k for k in ("client_id", "client_secret", "refresh_token") if not cfg.get(k)]
        if missing and not os.environ.get("GOOGLE_ACCESS_TOKEN"):
            return Outcome.NEEDS_CONFIG, (
                "Google OAuth가 없다(" + ", ".join(missing) + "). "
                "`python publish_all.py auth google` → 1회 승인 후 state/tokens/google.json 생성. "
                f"verified 여부와 무관하게 업로드는 되지만, 동의화면이 '테스트'면 refresh token이 7일 만료된다. "
                f"할당량은 기본 {DAILY_UPLOAD_QUOTA}편/일.")
        return Outcome.OK, ""

    def build_body(self, job) -> dict:
        title = job.title_or_caption()[:LIMITS["youtube"]["title"]]
        body = {
            "snippet": {
                "title": title,
                "description": job.caption_for("youtube")[:LIMITS["youtube"]["caption"]],
                "tags": job.tags_for("youtube"),
                "categoryId": job.category_id,
                "defaultLanguage": "ko",
            },
            "status": {
                "privacyStatus": job.privacy,
                "selfDeclaredMadeForKids": bool(job.made_for_kids),
                "embeddable": True,
            },
        }
        if job.synthetic:
            body["status"]["containsSyntheticMedia"] = True
        when = publish_at(job.scheduled_at) if job.scheduled_at else ""
        if when:
            body["status"]["privacyStatus"] = "private"
            body["status"]["publishAt"] = when
        return body

    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False) -> ChannelResult:
        outcome, why = self.preflight(job)
        if outcome is not Outcome.OK:
            return self._result(outcome, why)
        if not os.path.exists(job.video):
            return self._result(Outcome.FAILED, f"영상 파일이 없다: {job.video}")
        body = self.build_body(job)
        size = os.path.getsize(job.video)
        self.last_request = {"url": UPLOAD_URL, "body": body, "size": size,
                             "content_type": "video/mp4"}
        if dry_run or not allow_publish:
            return self._result(
                Outcome.DRY_RUN,
                f"videos.insert 계획: 제목 {len(body['snippet']['title'])}자 · "
                f"{size:,}바이트 · 공개범위 {body['status']['privacyStatus']} · "
                f"AI 고지 {body['status'].get('containsSyntheticMedia', False)}",
                payload={"snippet": body["snippet"], "status": body["status"]},
                evidence="dry-run — 외부로 아무 것도 보내지 않았다")

        token = google_access_token(self.http)
        init = self.http.request(
            "POST", UPLOAD_URL + "?uploadType=resumable&part=snippet%2Cstatus",
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Length": str(size),
                     "X-Upload-Content-Type": "video/mp4"},
            body=json.dumps(body, ensure_ascii=False).encode("utf-8"))
        if init.status == 403:
            raise PublishError("YouTube 업로드 거부(403): 할당량 소진 또는 채널 제한. "
                               f"기본 {DAILY_UPLOAD_QUOTA}편/일.", 403, init.json() if init.body else {})
        ok_json(init, "YouTube 업로드 세션 생성")
        location = {k.lower(): v for k, v in (init.headers or {}).items()}.get("location")
        if not location:
            return self._result(Outcome.FAILED, "업로드 세션 URL(Location)이 응답에 없다")

        with open(job.video, "rb") as fh:
            data = fh.read()
        sent = self.http.request("PUT", location, headers={
            "Content-Type": "video/mp4", "Content-Length": str(len(data)),
            "Content-Range": f"bytes 0-{len(data) - 1}/{len(data)}"}, body=data)
        if sent.status not in (200, 201):
            raise PublishError(f"업로드 실패 HTTP {sent.status}: {sent.text[:300]}", sent.status)
        payload = sent.json()
        video_id = payload.get("id", "")
        if not video_id:
            return self._result(Outcome.UNCONFIRMED, "업로드 응답에 video id가 없다",
                                payload=payload, evidence=f"HTTP {sent.status}")
        return self._result(Outcome.OK, f"업로드 완료: {body['status']['privacyStatus']}",
                            remote_id=video_id, url=f"https://youtu.be/{video_id}",
                            evidence=f"videos.insert 응답 id={video_id}", payload={
                                "title": body["snippet"]["title"],
                                "privacy": body["status"]["privacyStatus"],
                                "publish_at": body["status"].get("publishAt", ""),
                                "quota_note": f"하루 {DAILY_UPLOAD_QUOTA}편 기본(초과 시 할당량 신청)"})
