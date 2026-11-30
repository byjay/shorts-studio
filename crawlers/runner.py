"""러너 — 네트워크를 **동시에** 돌리고, 하나가 죽어도 나머지 결과를 살린다.

동시 실행의 이유: 네트워크마다 호스트가 다르고, 각자 레이트리밋을 지키면
서로를 기다릴 이유가 없다. 호스트가 같은 호출은 HttpClient의 RateLimiter가 직렬화한다.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from . import compare
from .config import affiliates
from .models import NetworkResult, Status, now_iso
from .networks import ADAPTERS, Query


@dataclass
class RunReport:
    query: dict
    networks: list[dict] = field(default_factory=list)
    products: list[dict] = field(default_factory=list)
    comparisons: dict = field(default_factory=dict)
    summary: dict = field(default_factory=dict)
    started_at: str = field(default_factory=now_iso)
    finished_at: str = ""
    wall_ms: int = 0

    def to_dict(self) -> dict:
        return {
            "schema": "affiliate.products_multi/1",
            "generated_at": self.finished_at or now_iso(),
            "query": self.query,
            "networks": self.networks,
            "products": self.products,
            "comparisons": self.comparisons,
            "summary": self.summary,
            "disclaimer": (
                "공식 API·사람이 내려받은 내보내기에서 받은 값만 담았다. 받지 못한 네트워크는 "
                "상태(OK/NO_KEY/NO_PUBLIC_API/BLOCKED/ERROR)만 기록했고 가격을 만들지 않았다. "
                "요율은 추정값이며 실제 지급액은 각 플랫폼 정산 화면이 확정한다."),
        }


def _as_error(name: str, exc: Exception) -> NetworkResult:
    label = getattr(ADAPTERS.get(name), "label", name)
    return NetworkResult(name=name, label=label, status=Status.ERROR,
                         message=f"예외: {type(exc).__name__}: {exc}", error=str(exc))


def run_networks(names: list[str] | None = None, keywords: list[str] | None = None,
                 categories: list[str] | None = None, limit: int = 10,
                 hotels: list[str] | None = None, checkin: str = "", checkout: str = "",
                 want_links: bool = True, adapters: dict | None = None,
                 max_workers: int = 4, progress=None) -> RunReport:
    """네트워크들을 동시에 돌려 RunReport를 만든다(저장은 호출자 몫)."""
    names = list(names or ADAPTERS.keys())
    adapters = adapters or {name: ADAPTERS[name]() for name in names}
    query = Query(keywords=keywords or [], categories=categories or [], limit=limit,
                  hotels=hotels or [], checkin=checkin, checkout=checkout, want_links=want_links)

    report = RunReport(query={"keywords": query.keywords, "categories": query.categories,
                              "limit": query.limit, "hotels": query.hotels,
                              "checkin": query.checkin, "checkout": query.checkout})
    wall_start = time.monotonic()
    results: list[NetworkResult] = []

    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(names)))) as pool:
        futures = {}
        for name in names:
            adapter = adapters.get(name)
            if adapter is None:
                results.append(NetworkResult(name=name, label=name, status=Status.DISABLED,
                                             message="어댑터 없음"))
                continue
            futures[pool.submit(adapter.collect, query)] = name
        for future in as_completed(futures):
            name = futures[future]
            try:
                result = future.result()
            except Exception as exc:  # noqa: BLE001 — 한 네트워크의 실패가 전체를 멈추지 않는다
                result = _as_error(name, exc)
            results.append(result)
            if progress:
                progress(result)

    order = {name: i for i, name in enumerate(names)}
    results.sort(key=lambda r: order.get(r.name, 99))

    all_products = [p for r in results for p in r.products]
    report.networks = [r.to_dict() for r in results]
    report.products = [p.to_dict() for p in all_products]
    report.comparisons = {
        "by_keyword": compare.by_keyword(results, query.keywords),
        "by_network": compare.by_network(results),
        "same_item": compare.same_item_groups(results),
        "commission_rates": compare.commission_table(),
        "note": ("by_keyword는 같은 검색어에서 각 네트워크가 고른 서로 다른 상품이다. "
                 "same_item은 GTIN이 일치한 경우에만 채워진다."),
    }
    counts: dict[str, int] = {}
    for r in results:
        counts[r.status.value] = counts.get(r.status.value, 0) + 1
    offers = [o for p in all_products for o in p.offers]
    priced = [o for o in offers if o.comparable]
    low = compare.cheapest(offers)
    report.summary = {
        "networks": len(results),
        "status_counts": counts,
        "networks_with_data": counts.get(Status.OK.value, 0),
        "products": len(all_products),
        "offers": len(offers),
        "priced_offers": len(priced),
        "links": sum(1 for o in offers if o.link),
        "cheapest": low.to_dict() if low else None,
        "rates_checked_at": affiliates().get("checked_at", ""),
    }
    report.finished_at = now_iso()
    report.wall_ms = int((time.monotonic() - wall_start) * 1000)
    report.summary["wall_ms"] = report.wall_ms
    return report
