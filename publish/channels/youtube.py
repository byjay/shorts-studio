"""YouTube Data API v3 — videos.insert (resumable 업로드) + 댓글(고정댓글) 시도.

사실 관계(2026-11-30 확인, developers.google.com)
- 엔드포인트: POST https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status
- 권한: https://www.googleapis.com/auth/youtube.upload (OAuth 2.0, refresh token 필요)
- 할당량: 2026-06-01부터 videos.insert 는 자체 버킷. 기본 100회/일, 호출당 1.
  (2025-12 이전의 '1600 units' 는 옛 값이다.)
- 2026-11-02부터 **미검수(unverified) API 프로젝트의 업로드도 비공개로 잠기지 않는다**.
  2020-07-28 정책은 폐기됐다. 다만 OAuth 동의화면이 '테스트' 상태면 refresh token이
  7일 만료되고 테스트 사용자만 승인할 수 있다 → 상시 운영은 앱 게시(또는 내부 사용자 유형) 필요.
- 쇼츠로 노출되려면 세로 영상 + 3분 이내. 이 스크립트는 길이를 바꾸지 않는다.

댓글·고정(2026-12-03 확인)
- commentThreads.insert 는 **댓글 작성까지**다(권한: youtube.force-ssl).
- Data API 에는 '고정(pin)' 기능이 **없다**. 고정은 스튜디오/시청 화면에서만 된다.
  → 업로드 직후 API로 댓글을 달고, 고정은 저장된 스튜디오 세션으로 시도한다.
    세션이 없거나 화면에서 확인이 안 되면 state/pin_queue.json 에 남겨 재시도한다
    (성공했다고 말하지 않는다).

AI 생성 장면이 있으면 status.containsSyntheticMedia=true 를 넣는다(플랫폼 고지).
"""
from __future__ import annotations

import json
import os
from datetime import datetime

from ..affiliate import link_present, missing_link_note, pinned_comment_text
from ..gate import LIMITS
from ..http import Http, PublishError, ok_json
from ..tokens import google_access_token
from .base import Channel, ChannelResult, Outcome

UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
COMMENTS_URL = "https://www.googleapis.com/youtube/v3/commentThreads"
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

    def __init__(self, http: Http | None = None, pin_page_factory=None,
                 pin_headless: bool = True):
        self.http = http or Http(timeout=300)
        self.pin_page_factory = pin_page_factory   # 테스트 주입(실제 브라우저 대체)
        self.pin_headless = pin_headless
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
                f"할당량은 기본 {DAILY_UPLOAD_QUOTA}편/일. "
                "댓글·고정댓글까지 API로 달려면 승인 범위에 youtube.force-ssl 이 필요하다.")
        return Outcome.OK, ""

    def build_body(self, job) -> dict:
        title = job.title_or_caption()[:LIMITS["youtube"]["title"]]
        body = {
            "snippet": {
                "title": title,
                "description": job.description_for("youtube")[:LIMITS["youtube"]["caption"]],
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

    # -- 댓글·고정 ------------------------------------------------------
    def _post_comment(self, video_id: str, text: str, token: str) -> dict:
        """commentThreads.insert — 댓글 작성까지만 된다(고정은 아래 _pin_existing)."""
        info = {"comment": "failed", "comment_id": "", "detail": ""}
        request = {"snippet": {"videoId": video_id,
                               "topLevelComment": {"snippet": {"textOriginal": text}}}}
        try:
            resp = self.http.json(
                "POST", COMMENTS_URL + "?part=snippet", request,
                headers={"Authorization": f"Bearer {token}"})
        except Exception as exc:  # noqa: BLE001 — 댓글 실패가 업로드 성공을 뒤집지 않는다
            info.update(detail=f"commentThreads.insert 연결 실패: {type(exc).__name__}: {exc}"[:300])
            return info
        if 200 <= resp.status < 300:
            try:
                data = resp.json()
            except PublishError:
                data = {}
            info["comment_id"] = str(data.get("id") or "")
            info["comment"] = "posted"
            return info
        if resp.status in (401, 402, 403):
            info["comment"] = "forbidden"
        info["detail"] = f"commentThreads.insert HTTP {resp.status}: {resp.text[:240]}"
        return info

    def _pin_existing(self, video_id: str, text: str, *, post: bool) -> dict:
        """저장된 스튜디오 세션으로 댓글을 달고/고정한다(세션 없으면 no_session)."""
        from .youtube_studio import pin_comment_with_session

        try:
            return pin_comment_with_session(
                video_id, text, page_factory=self.pin_page_factory,
                headless=self.pin_headless, post=post)
        except Exception as exc:  # noqa: BLE001
            return {"status": "posted_not_pinned",
                    "detail": f"화면 조작 실패: {type(exc).__name__}: {exc}"[:300]}

    def attach_comment_and_pin(self, video_id: str, job, token: str) -> dict:
        """업로드 직후: 제품 링크 댓글 작성 → 고정. 실패는 큐에 남긴다."""
        from .. import pin_queue

        text = pinned_comment_text(job)
        info = {"text": text, "comment": "skipped", "comment_id": "", "pin": "skipped",
                "detail": "", "link": bool(job.link)}
        if not job.link:
            info.update(comment="no_link", pin="no_link", detail=missing_link_note(job))
            return info
        if not video_id:
            info.update(comment="no_video", pin="no_video", detail="영상 id 없음")
            return info

        # 사실: YouTube 는 **비공개 영상에 댓글을 못 달게 한다**(공개·미공개만 가능).
        # 예약 업로드는 공개 전까지 비공개이므로, 지금 댓글을 달면 403·실패만 쌓인다.
        if job.privacy == "private" or job.scheduled_at:
            info.update(comment="waiting_public", pin="waiting_public",
                        detail="비공개/예약 영상 — 공개 후 댓글·고정을 다시한다")
            pin_queue.record_failure(video_id, text=text, job=getattr(job, "id", ""),
                                     status="waiting_public",
                                     detail="비공개/예약 영상 — 공개 후 `publish_all.py pin --all`")
            return info

        posted = self._post_comment(video_id, text, token)
        info["comment"], info["comment_id"] = posted["comment"], posted.get("comment_id", "")
        notes = [posted.get("detail", "")] if posted.get("detail") else []

        # API 댓글이 막혔으면(권한·중복 등) 화면에서 작성+고정을 한 번에 시도한다.
        pin = self._pin_existing(video_id, text, post=posted["comment"] != "posted")
        info["pin"] = pin.get("status", "posted_not_pinned")
        if pin.get("detail"):
            notes.append(pin["detail"])
        info["detail"] = " · ".join(n for n in notes if n)[:400]

        if info["pin"] != "pinned":
            pin_queue.record_failure(
                video_id, text=text, job=getattr(job, "id", ""), status=info["pin"],
                detail=info["detail"] or f"댓글 상태={info['comment']}",
                comment_id=info.get("comment_id", ""),
                comment_posted=bool(info["comment"] == "posted" or pin.get("comment_posted")))
        return info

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
        link_ok = link_present(body["snippet"]["description"], job.link)
        if dry_run or not allow_publish:
            return self._result(
                Outcome.DRY_RUN,
                f"videos.insert 계획: 제목 {len(body['snippet']['title'])}자 · "
                f"{size:,}바이트 · 공개범위 {body['status']['privacyStatus']} · "
                f"AI 고지 {body['status'].get('containsSyntheticMedia', False)} · "
                f"설명란 링크 {'포함' if link_ok else '없음(job.link 미지정)'} · "
                + ("고정댓글(링크) 작성+고정 계획" if job.link
                   else "고정댓글 없음(제품 링크 미지정)"),
                payload={"snippet": body["snippet"], "status": body["status"],
                         "description": body["snippet"]["description"],
                         "pinned_comment": pinned_comment_text(job),
                         "comment": "planned" if job.link else "no_link",
                         "pin": "planned" if job.link else "no_link",
                         "link_in_description": link_ok},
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

        # 업로드가 확인된 뒤에만 댓글·고정을 시도한다(영상 id 가 있어야 달 수 있다).
        attach = self.attach_comment_and_pin(video_id, job, token)
        from ..pin_queue import STATUS_LABEL

        pin_label = STATUS_LABEL.get(attach["pin"], attach["pin"])
        return self._result(
            Outcome.OK,
            f"업로드 완료: {body['status']['privacyStatus']} · 고정댓글 {pin_label}",
            remote_id=video_id, url=f"https://youtu.be/{video_id}",
            evidence=f"videos.insert 응답 id={video_id} · comment={attach['comment']} "
                     f"clean={attach.get('comment_id') or '-'} pin={attach['pin']}",
            payload={"title": body["snippet"]["title"],
                     "privacy": body["status"]["privacyStatus"],
                     "publish_at": body["status"].get("publishAt", ""),
                     "description": body["snippet"]["description"],
                     "link_in_description": link_present(body["snippet"]["description"], job.link),
                     "pinned_comment": attach["text"],
                     "comment_id": attach.get("comment_id", ""),
                     "comment": attach["comment"], "pin": attach["pin"],
                     "pin_detail": attach.get("detail", ""),
                     "quota_note": f"하루 {DAILY_UPLOAD_QUOTA}편 기본(초과 시 할당량 신청)"})
