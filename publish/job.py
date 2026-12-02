"""발행 입력 — 하나의 일감(video + caption + go_slug)을 표현하고 검사한다.

입력 경로 두 가지
1) 인자:  --video v.mp4 --caption-file cap.txt --go-slug v3-clean-drop --title "..."
2) 매니페스트: --manifest work/shorts_v3/batch_week1.json --id v3-clean-drop
   (이 저장소가 이미 쓰는 batch JSON 구조를 그대로 읽는다)

무엇을 발행할지 정하는 것은 사람이고, 이 모듈은 그 결정을 흔들리지 않게 고정한다.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

# 쇼핑·제휴 단축 링크는 codeb.app 단일 도메인으로만 내보낸다(2026-12-01 blogreet 폐기).
# 예) https://go.codeb.app/v3-hira-airfryer  ·  https://go.codeb.app/3
SHOP_LINK_ORIGIN = (os.environ.get("SHOP_LINK_ORIGIN") or "https://go.codeb.app").rstrip("/")
DEFAULT_LINK_BASE = f"{SHOP_LINK_ORIGIN}/"

CHANNEL_ALIASES = {
    "youtube": "youtube", "yt": "youtube", "shorts": "youtube",
    "threads": "threads", "th": "threads",
    "instagram": "instagram", "ig": "instagram", "reels": "instagram",
    "naver_clip": "naver_clip", "clip": "naver_clip", "naverclip": "naver_clip",
    "naver_blog": "naver_blog", "blog": "naver_blog", "naverblog": "naver_blog",
    "youtube_studio": "youtube_studio", "studio": "youtube_studio", "ytstudio": "youtube_studio",
    "threads_web": "threads_web", "threadsweb": "threads_web", "threadsw": "threads_web",
    "tistory": "tistory", "ts": "tistory",
    "instagram_web": "instagram_web", "igweb": "instagram_web",
}


def normalize_channels(items) -> list[str]:
    """'youtube:@firstcstar' → 'youtube'. 아는 채널만 남기고 순서를 지킨다."""
    out: list[str] = []
    for item in items or []:
        base = str(item).split(":")[0].strip().lower()
        name = CHANNEL_ALIASES.get(base)
        if name and name not in out:
            out.append(name)
    return out


@dataclass
class PublishJob:
    id: str = ""
    video: str = ""
    caption: str = ""
    title: str = ""
    tags: list[str] = field(default_factory=list)
    go_slug: str = ""
    link_url: str = ""
    channels: list[str] = field(default_factory=list)
    caption_by_channel: dict = field(default_factory=dict)
    public_video_url: str = ""
    image_url: str = ""
    scheduled_at: str = ""
    privacy: str = "public"
    synthetic: bool = False          # AI 생성 장면 포함 → 플랫폼 고지
    text_only: bool = False          # Threads: 영상 없이 글만 올린다
    category_id: str = "22"          # YouTube: People & Blogs
    made_for_kids: bool = False
    naver_blog_id: str = ""
    naver_clip_category: str = ""
    tistory_blog: str = ""
    source_manifest: str = ""
    extra: dict = field(default_factory=dict)

    # -- 파생값 --------------------------------------------------------
    @property
    def link(self) -> str:
        if self.link_url:
            return self.link_url
        return f"{DEFAULT_LINK_BASE}{self.go_slug}" if self.go_slug else ""

    def caption_for(self, channel: str) -> str:
        return (self.caption_by_channel.get(channel) or self.caption).strip()

    def description_for(self, channel: str) -> str:
        """YouTube 설명란 — 대가성 문구와 제품 링크를 **보장한** 본문.

        호출자가 링크를 빠뜨려도 채널 직전에서 한 번 더 채운다(존 님 2026-12-03 지시).
        링크가 없으면(job.link == '') 지어내지 않고 그대로 둔다.
        """
        text = self.caption_for(channel)
        if channel not in ("youtube", "youtube_studio"):
            return text
        from .affiliate import YOUTUBE_DESCRIPTION_LIMIT, ensure_description
        from .gate import LIMITS

        limit = min(YOUTUBE_DESCRIPTION_LIMIT,
                    LIMITS.get(channel, {}).get("caption", YOUTUBE_DESCRIPTION_LIMIT))
        return ensure_description(text, self.link, limit=limit)

    def pinned_comment(self) -> str:
        """고정댓글 본문 — 제품 링크·대가성 문구를 보장한다."""
        from .affiliate import pinned_comment_text

        return pinned_comment_text(self)

    def title_or_caption(self) -> str:
        if self.title:
            return self.title
        first = self.caption_for("youtube").splitlines()
        return (first[0] if first else "쇼츠")[:100]

    def tags_for(self, channel: str) -> list[str]:
        if self.tags:
            return self.tags[:30]
        words = [w.strip("#") for w in self.caption_for(channel).split() if w.startswith("#")]
        return words[:30]

    def synthetic_note_present(self) -> bool:
        text = "\n".join(filter(None, [self.caption] + list(self.caption_by_channel.values())))
        return any(marker in text for marker in ("AI", "인공지능", "AI 생성", "AI로 만든"))

    def to_dict(self) -> dict:
        return {
            "id": self.id, "video": self.video, "title": self.title, "go_slug": self.go_slug,
            "link": self.link, "channels": self.channels, "privacy": self.privacy,
            "description": self.description_for("youtube"),
            "pinned_comment": self.pinned_comment(),
            "scheduled_at": self.scheduled_at, "synthetic": self.synthetic,
            "public_video_url": self.public_video_url,
            "source_manifest": self.source_manifest,
        }


def _first(mapping: dict, *keys, default=""):
    for key in keys:
        if mapping.get(key):
            return mapping[key]
    return default


def from_manifest(path: str, entry_id: str = "") -> PublishJob:
    """이미 쓰던 batch JSON에서 한 편을 고른다.

    지원 형태: [ {"id","video","title","description","tags","go_slug","channels"} ... ]
              {"items": [...]} / {"episodes": [...]}
    """
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        rows = data.get("items") or data.get("episodes") or data.get("packages") or []
    else:
        rows = data
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"매니페스트에서 항목을 찾지 못했다: {path}")
    entry = None
    if entry_id:
        for row in rows:
            if str(row.get("id") or row.get("package_id") or "") == entry_id:
                entry = row
                break
        if entry is None:
            raise ValueError(f"매니페스트에 id={entry_id} 가 없다")
    else:
        entry = rows[0]
    base = os.path.dirname(os.path.abspath(path))
    video = str(_first(entry, "video", "video_path", "file"))
    if video and not os.path.isabs(video):
        video = os.path.normpath(os.path.join(base, video))
    job = PublishJob(
        id=str(_first(entry, "id", "package_id")),
        video=video,
        caption=str(_first(entry, "description", "caption", "body")),
        title=str(_first(entry, "title")),
        tags=[str(t) for t in (entry.get("tags") or [])],
        go_slug=str(_first(entry, "go_slug", "slug")),
        link_url=str(_first(entry, "go_target", "link")),
        channels=normalize_channels(entry.get("channels") or []),
        caption_by_channel={
            "instagram": str(_first(entry, "caption_instagram")),
            "threads": str(_first(entry, "caption_threads")),
            "youtube": str(_first(entry, "description", "caption")),
            "naver_clip": str(_first(entry, "caption_clip", "caption")),
            "naver_blog": str(_first(entry, "caption_blog", "caption")),
            "threads_web": str(_first(entry, "caption_threads", "caption")),
            "youtube_studio": str(_first(entry, "description", "caption")),
            "tistory": str(_first(entry, "caption_blog", "caption")),
        },
        tistory_blog=str(_first(entry, "tistory_blog", "tistory")),
        public_video_url=str(_first(entry, "public_video_url", "video_url")),
        image_url=str(_first(entry, "image_url", "thumbnail_url")),
        scheduled_at=str(_first(entry, "schedule", "scheduled_at")),
        synthetic=bool(entry.get("synthetic") or entry.get("ai_generated")),
        source_manifest=os.path.abspath(path),
        extra={"manifest_entry": entry},
    )
    return job


def load_job(args) -> PublishJob:
    """argparse 네임스페이스 → PublishJob. 매니페스트가 있으면 그것을 먼저 읽고 인자로 덮는다."""
    job = PublishJob()
    if getattr(args, "manifest", ""):
        job = from_manifest(args.manifest, getattr(args, "id", "") or "")
    caption = job.caption
    if getattr(args, "caption_file", ""):
        with open(args.caption_file, encoding="utf-8") as fh:
            caption = fh.read().strip()
    elif getattr(args, "caption", ""):
        caption = args.caption
    if caption:
        job.caption = caption
    for attr in ("video", "title", "go_slug", "public_video_url", "scheduled_at",
                 "naver_blog_id", "naver_clip_category", "tistory_blog", "image_url"):
        value = getattr(args, attr, "")
        if value:
            setattr(job, attr, value)
    job.text_only = bool(getattr(args, "text_only", False)) or job.text_only
    if getattr(args, "tag", None):
        job.tags = list(args.tag)
    if getattr(args, "channel", None):
        job.channels = normalize_channels(args.channel)
    if not getattr(args, "id", ""):
        job.id = job.id or os.path.splitext(os.path.basename(job.video))[0] or "job"
    job.privacy = getattr(args, "privacy", "") or job.privacy
    job.synthetic = bool(getattr(args, "synthetic", False)) or job.synthetic
    return job
