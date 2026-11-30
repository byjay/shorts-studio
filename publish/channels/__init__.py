"""채널 레지스트리."""
from __future__ import annotations

from .base import Channel, ChannelResult, Outcome
from .meta import InstagramChannel, ThreadsChannel
from .naver_blog import NaverBlogChannel
from .naver_clip import NaverClipChannel
from .youtube import YouTubeChannel

REGISTRY: dict[str, type[Channel]] = {
    "youtube": YouTubeChannel,
    "threads": ThreadsChannel,
    "instagram": InstagramChannel,
    "naver_clip": NaverClipChannel,
    "naver_blog": NaverBlogChannel,
}

NAMES = tuple(REGISTRY)


def build(name: str, **kwargs) -> Channel:
    if name not in REGISTRY:
        raise KeyError(f"unknown channel: {name}")
    if name in ("naver_clip", "naver_blog"):
        allowed = {k: v for k, v in kwargs.items()
                   if k in ("page_factory", "session_path", "headless", "timeout_ms", "config")}
        return REGISTRY[name](**allowed)
    allowed = {k: v for k, v in kwargs.items() if k in ("http", "sleep", "api_base")}
    return REGISTRY[name](**allowed)


__all__ = ["REGISTRY", "NAMES", "build", "Channel", "ChannelResult", "Outcome"]
