"""브라우저 없는 원샷 크로스포스팅.

한 입력(영상 + 캡션 + go_slug)으로 지원 채널 전체를 순차 발행하고, 채널마다
'무엇을 근거로 성공이라 했는지'를 로그에 남긴다. 실제 외부 게시는 하지 않는다 —
이 저장소의 기본값은 dry-run이고, 발행은 사람이 플래그로 켠다.

공식 API가 있는 채널
    youtube   YouTube Data API v3 videos.insert (OAuth)
    threads   Threads API (graph.threads.net)
    instagram Instagram Graph API (Reels)

공식 API가 없는 채널
    naver_clip  공식 업로드 API 없음 → Playwright 저장 세션(기본: 임시저장)
    naver_blog  글쓰기 API 2020-05-06 종료 → Playwright 저장 세션(기본: 임시저장)
"""
from __future__ import annotations

__version__ = "1.0.0"

CHANNELS = ("youtube", "youtube_studio", "threads", "threads_web", "instagram",
            "instagram_web", "naver_clip", "naver_blog", "tistory")


def __getattr__(name):
    if name in {"PublishJob", "load_job"}:
        from . import job

        return getattr(job, name)
    if name == "run_channels":
        from . import orchestrator

        return orchestrator.run_channels
    raise AttributeError(name)
