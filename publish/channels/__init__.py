"""채널 레지스트리 — 이름 → 클래스. 새 채널은 여기 한 줄로 붙는다."""
from __future__ import annotations

import inspect

from .base import Channel, ChannelResult, Outcome
from .instagram_web import InstagramWebChannel
from .meta import InstagramChannel, ThreadsChannel
from .naver_blog import NaverBlogChannel
from .naver_clip import NaverClipChannel
from .threads_web import ThreadsWebChannel
from .tistory import TistoryChannel
from .youtube import YouTubeChannel
from .youtube_studio import YouTubeStudioChannel

REGISTRY: dict[str, type[Channel]] = {
    # 공식 API
    "youtube": YouTubeChannel,
    "threads": ThreadsChannel,
    "instagram": InstagramChannel,
    # 브라우저 저장 세션(공식 API 없음/토큰 미등록)
    "youtube_studio": YouTubeStudioChannel,
    "threads_web": ThreadsWebChannel,
    "naver_clip": NaverClipChannel,
    "naver_blog": NaverBlogChannel,
    "tistory": TistoryChannel,
    "instagram_web": InstagramWebChannel,
}

NAMES = tuple(REGISTRY)

# 채널 성격: 오케스트레이터·준비상태 표시가 쓴다.
KIND = {
    "youtube": "api", "threads": "api", "instagram": "api",
    "youtube_studio": "browser", "threads_web": "browser", "naver_clip": "browser",
    "naver_blog": "browser", "tistory": "browser", "instagram_web": "browser",
}


def build(name: str, **kwargs) -> Channel:
    """채널을 만든다. 넘긴 인자 중 그 클래스가 받는 것만 전달한다(채널마다 서명이 다르다)."""
    if name not in REGISTRY:
        raise KeyError(f"unknown channel: {name}")
    cls = REGISTRY[name]
    params = inspect.signature(cls.__init__).parameters
    allowed = {k: v for k, v in kwargs.items() if k in params and k != "self"}
    return cls(**allowed)


__all__ = ["REGISTRY", "NAMES", "KIND", "build", "Channel", "ChannelResult", "Outcome"]
