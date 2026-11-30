"""Meta(Threads / Instagram) 공식 API 게시.

두 채널 모두 **미디어를 Meta가 URL로 직접 내려받는다**. 로컬 파일만 있으면
영상 게시는 불가능하고, 그 사실을 NEEDS_PUBLIC_URL로 말한다(가짜 성공 없음).
글(텍스트)만 올리는 Threads 게시는 공개 URL이 필요 없어 그대로 된다.

Threads(2026-11-30 확인)
- 컨테이너: POST https://graph.threads.net/v1.0/{threads-user-id}/threads
- 게시:     POST https://graph.threads.net/v1.0/{threads-user-id}/threads_publish (creation_id)
- 권한: threads_basic + threads_content_publish. 앱 검수 전에는 테스트 사용자만 가능.
- 토큰: short-lived 1시간 → long-lived 60일, 24시간 이후부터 갱신 가능.
- 한도: 프로필당 rolling 24시간 250개. 글 500자·링크 5개.
- 영상: MP4/MOV, 5분·1GB 이하, 23~60fps.

Instagram(2026-11-30 확인)
- 컨테이너: POST https://graph.facebook.com/{ver}/{ig-user-id}/media (media_type=REELS)
- 상태:     GET /{container-id}?fields=status_code (FINISHED 까지)
- 게시:     POST /{ig-user-id}/media_publish (creation_id)
- 권한: instagram_basic + instagram_content_publish, 프로페셔널 계정 + 페이지 연결.
- 한도: 24시간 50개 게시·400개 컨테이너.
"""
from __future__ import annotations

import time
import urllib.parse

from ..gate import LIMITS
from ..http import Http, PublishError, ok_json
from ..tokens import meta_config
from .base import Channel, ChannelResult, Outcome

THREADS = "https://graph.threads.net/v1.0"
GRAPH_VERSION = "v23.0"
GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"

THREADS_LIMIT = 500
IG_CAPTION_LIMIT = LIMITS["instagram"]["caption"]


def _poll(container_url: str, http: Http, *, tries: int = 6, wait: float = 10.0,
          sleep=time.sleep) -> dict:
    """컨테이너가 FINISHED 될 때까지 확인한다(최대 tries회)."""
    last = {}
    for attempt in range(tries):
        resp = http.request("GET", container_url)
        last = ok_json(resp, "컨테이너 상태 조회")
        status = last.get("status") or last.get("status_code")
        if status in ("FINISHED", "PUBLISHED"):
            return last
        if status in ("ERROR", "EXPIRED"):
            raise PublishError(f"컨테이너 처리 실패: {status} {last.get('error_message', '')}")
        if attempt < tries - 1:
            sleep(wait)
    raise PublishError(f"컨테이너가 시간 안에 준비되지 않았다: {last.get('status') or last.get('status_code')}")


class ThreadsChannel(Channel):
    name = "threads"
    label = "Threads"
    needs_video = False

    def __init__(self, http: Http | None = None, sleep=time.sleep):
        self.http = http or Http(timeout=120)
        self.sleep = sleep

    def preflight(self, job) -> tuple[Outcome, str]:
        cfg = meta_config()
        if not cfg.get("threads_user_id") or not cfg.get("threads_token"):
            return Outcome.NEEDS_CONFIG, (
                "Threads API 설정 없음(THREADS_USER_ID / THREADS_ACCESS_TOKEN). "
                "Meta 개발자 콘솔에서 Threads 유스케이스 앱 생성 → threads_basic·"
                "threads_content_publish 승인 → long-lived 토큰(60일) 발급.")
        return Outcome.OK, ""

    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False) -> ChannelResult:
        outcome, why = self.preflight(job)
        if outcome is not Outcome.OK:
            return self._result(outcome, why)

        text = job.caption_for("threads").strip()
        link = job.link
        if link and link not in text:
            text = f"{text}\n\n{link}"
        if len(text) > THREADS_LIMIT:
            return self._result(Outcome.FAILED,
                                f"Threads 캡션 {len(text)}자 — 한도 {THREADS_LIMIT}자. "
                                "대가성 문구를 지우지 말고 본문을 줄인다.")
        if text.count("http") > 5:
            return self._result(Outcome.FAILED, "Threads 링크는 5개까지다")

        video_url = job.public_video_url
        media = {"media_type": "TEXT", "text": text}
        if video_url and not job.text_only:
            media = {"media_type": "VIDEO", "video_url": video_url, "text": text}
        elif job.video and not job.text_only:
            return self._result(
                Outcome.NEEDS_PUBLIC_URL,
                "영상 게시는 공개 URL이 필요하다(Meta가 직접 내려받는다). "
                "R2/공개 호스팅에 올린 뒤 --public-video-url 로 넘기거나, "
                "글로만 올리려면 --no-video 플래그를 쓴다.")

        payload = {"url": f"{THREADS}/{{user}}/threads", "media": media}
        if dry_run or not allow_publish:
            return self._result(Outcome.DRY_RUN,
                                f"threads 컨테이너+게시 계획: {media['media_type']} · {len(text)}자",
                                payload=payload, evidence="dry-run — 전송 없음")

        cfg = meta_config()
        token = cfg["threads_token"]
        user = cfg["threads_user_id"]
        container = ok_json(self.http.form("POST", f"{THREADS}/{user}/threads",
                                           {**media, "access_token": token}),
                            "Threads 컨테이너 생성")
        cid = container.get("id")
        if not cid:
            return self._result(Outcome.UNCONFIRMED, "컨테이너 id가 없다", payload=container)
        if media["media_type"] == "VIDEO":
            _poll(f"{THREADS}/{cid}?fields=status,error_message&access_token={token}",
                  self.http, sleep=self.sleep)
        published = ok_json(self.http.form("POST", f"{THREADS}/{user}/threads_publish",
                                           {"creation_id": cid, "access_token": token}),
                            "Threads 게시")
        mid = published.get("id", "")
        if not mid:
            return self._result(Outcome.UNCONFIRMED,
                                "게시 응답에 id가 없다 — 중복 게시 위험이 있어 재시도하지 않는다",
                                payload=published, evidence=f"container={cid}")
        return self._result(Outcome.OK, "게시 완료", remote_id=mid,
                            url=f"https://www.threads.com/@/post/{mid}",
                            evidence=f"threads_publish id={mid} (container={cid})",
                            payload={"media_type": media["media_type"], "chars": len(text)})


class InstagramChannel(Channel):
    name = "instagram"
    label = "Instagram 릴스"
    needs_video = True

    def __init__(self, http: Http | None = None, sleep=time.sleep, api_base: str = GRAPH):
        self.http = http or Http(timeout=120)
        self.sleep = sleep
        self.api = api_base

    def preflight(self, job) -> tuple[Outcome, str]:
        cfg = meta_config()
        if not (cfg.get("ig_user_id") and (cfg.get("ig_token") or cfg.get("fb_token"))):
            return Outcome.NEEDS_CONFIG, (
                "Instagram Graph API 설정 없음(IG_USER_ID / IG_ACCESS_TOKEN). "
                "인스타 계정을 프로페셔널로 전환 → Facebook 페이지 연결 → Meta 앱에 "
                "instagram_basic·instagram_content_publish 권한(앱 검수) 필요.")
        return Outcome.OK, ""

    def publish(self, job, *, dry_run: bool = True, allow_publish: bool = False) -> ChannelResult:
        outcome, why = self.preflight(job)
        if outcome is not Outcome.OK:
            return self._result(outcome, why)
        caption = job.caption_for("instagram")
        if len(caption) > IG_CAPTION_LIMIT:
            return self._result(Outcome.FAILED,
                                f"인스타 캡션 {len(caption)}자 — 한도 {IG_CAPTION_LIMIT}자")
        if not job.public_video_url:
            return self._result(
                Outcome.NEEDS_PUBLIC_URL,
                "릴스 게시는 공개 video_url이 필요하다(Meta가 내려받아 처리). "
                "R2 등 공개 호스팅 후 --public-video-url 로 넘긴다. "
                "로컬 파일을 직접 올리는 경로는 이 스크립트에 없다.")

        cfg = meta_config()
        token = cfg.get("ig_token") or cfg.get("fb_token")
        ig_id = cfg["ig_user_id"]
        plan = {"url": f"{self.api}/{ig_id}/media", "media_type": "REELS",
                "share_to_feed": "true", "chars": len(caption)}
        if dry_run or not allow_publish:
            return self._result(Outcome.DRY_RUN,
                                f"릴스 컨테이너+게시 계획: {len(caption)}자 · 공개 URL 사용",
                                payload=plan, evidence="dry-run — 전송 없음")

        container = ok_json(self.http.form("POST", f"{self.api}/{ig_id}/media", {
            "media_type": "REELS", "video_url": job.public_video_url,
            "caption": caption, "share_to_feed": "true", "access_token": token}),
            "릴스 컨테이너 생성")
        cid = container.get("id")
        if not cid:
            return self._result(Outcome.UNCONFIRMED, "컨테이너 id가 없다", payload=container)
        _poll(f"{self.api}/{cid}?fields=status_code&access_token={token}", self.http,
              sleep=self.sleep)
        published = ok_json(self.http.form("POST", f"{self.api}/{ig_id}/media_publish", {
            "creation_id": cid, "access_token": token}), "릴스 게시")
        mid = published.get("id", "")
        if not mid:
            return self._result(Outcome.UNCONFIRMED, "게시 id가 없다 — 중복 위험으로 재시도하지 않는다",
                                payload=published, evidence=f"container={cid}")
        return self._result(Outcome.OK, "릴스 게시 완료", remote_id=mid,
                            url=f"https://www.instagram.com/reel/{mid}/",
                            evidence=f"media_publish id={mid} (container={cid})")
