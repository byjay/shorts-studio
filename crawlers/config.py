"""설정 로더 — 엔드포인트·요율·제한을 한 파일에서 읽고, 비밀값은 환경변수에서만.

`config/affiliates.json` 은 값이 아니라 '어디서 확인했는지'를 같이 적는다.
요율은 플랫폼이 언제든 바꾸므로 checked_at 없이 쓰지 않는다.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

NETWORK_DIR = Path(__file__).resolve().parent / "config"


@lru_cache(maxsize=1)
def affiliates() -> dict:
    path = NETWORK_DIR / "affiliates.json"
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def network(name: str) -> dict:
    cfg = affiliates().get("networks", {}).get(name)
    if not cfg:
        raise KeyError(f"unknown network: {name}")
    return cfg


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def redact(value: str) -> str:
    """로그에 남길 수 있는 형태로만 자른다(비밀값은 절대 통째로 남기지 않는다)."""
    if not value:
        return ""
    if len(value) <= 6:
        return "*" * len(value)
    return f"{value[:3]}…{value[-2:]}"


def commission_rate(network_name: str, category: str = "") -> tuple[float | None, str]:
    """(요율, 근거). 카테고리 요율표에 없으면 default. 근거는 항상 '추정'이다.

    공식 API가 요율을 직접 주는 경우(알리)는 어댑터가 그 값을 우선 쓴다.
    """
    cfg = network(network_name)
    table = cfg.get("commission", {})
    by_cat = {k.lower(): v for k, v in (table.get("by_category") or {}).items()}
    cat = (category or "").lower()
    for key, rate in by_cat.items():
        if key and key in cat:
            return float(rate), f"config:affiliates.json#{key}"
    if "default" in table:
        return float(table["default"]), "config:affiliates.json#default"
    if "direct" in table:                      # 올리브영: 직접 기여 요율을 대표값으로
        return float(table["direct"]), "config:affiliates.json#direct"
    return None, ""
