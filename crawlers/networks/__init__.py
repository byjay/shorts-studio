"""네트워크 레지스트리 — 이름 하나로 어댑터를 만들고, 상태를 한 표로 본다."""
from __future__ import annotations

from .aliexpress import AliexpressAdapter
from .base import NetworkAdapter, Query
from .coupang import CoupangAdapter
from .oliveyoung import OliveYoungAdapter
from .tripcom import TripcomAdapter

ADAPTERS: dict[str, type[NetworkAdapter]] = {
    "coupang": CoupangAdapter,
    "oliveyoung": OliveYoungAdapter,
    "aliexpress": AliexpressAdapter,
    "tripcom": TripcomAdapter,
}

NAMES = tuple(ADAPTERS)


def build(name: str, client=None) -> NetworkAdapter:
    cls = ADAPTERS[name]
    return cls(client=client) if client is not None else cls()


def readiness_table(client=None, names: tuple[str, ...] = NAMES) -> list[dict]:
    """네트워크 없이 설정만 확인한다. 화면에 '지금 무엇이 되는지'를 그대로 보여준다."""
    rows = []
    for name in names:
        adapter = build(name, client=client)
        status, message = adapter.readiness()
        rows.append({"network": name, "label": adapter.label,
                     "status": status.value, "status_label": status.label_ko,
                     "message": message})
    return rows


__all__ = ["ADAPTERS", "NAMES", "build", "readiness_table", "Query", "NetworkAdapter"]
