"""브라우저 채널 셀렉터 설정 — 코드 수정 없이 `config/channels.json` 으로 따라간다.

사이트 개편은 예고 없이 온다. 셀렉터를 코드 상수로 박아 두면 개편 때마다 배포가
필요하고, 그 사이 자동 발행은 조용히 실패한다. 그래서 기본값은 코드에 두되
(테스트·오프라인에서도 동작), 실행 시 JSON 이 있으면 그 값이 이긴다.

형식
    {"youtube_studio": {"url": "https://studio.youtube.com/...",
                        "create": ["#create-icon"], "file_input": ["input[type=file]"], ...}}
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "config", "channels.json")


@dataclass
class ChannelConfig:
    url: str = ""
    fields: dict[str, list[str]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def __getattr__(self, item):
        # cfg.title → fields["title"] (['text=...'])  ·  없는 키는 빈 목록
        fields = object.__getattribute__(self, "fields")
        if item in fields:
            value = fields[item]
            return value if isinstance(value, list) else [value]
        raise AttributeError(item)

    def get(self, name: str, default=None):
        return self.fields.get(name, default if default is not None else [])


def load(name: str, *, url: str = "", defaults: dict | None = None) -> ChannelConfig:
    fields = {k: (v if isinstance(v, list) else [v]) for k, v in (defaults or {}).items()}
    final_url = url
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    override = data.get(name) or {}
    for key, value in override.items():
        if key.startswith("_"):
            continue
        if key == "url":
            final_url = str(value)
        elif key == "notes":
            continue
        else:
            fields[key] = value if isinstance(value, list) else [value]
    return ChannelConfig(url=final_url, fields=fields,
                         notes=list(override.get("notes") or []))
