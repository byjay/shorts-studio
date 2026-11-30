"""비교 — 최저가와 '기대 수수료'를 따로 낸다.

같은 상품인지 아닌지를 먼저 본다. GTIN/EAN이 양쪽에 있으면 같은 상품으로 묶고,
없으면 **같은 검색어의 서로 다른 상품**이다. 그 둘을 한 표에 섞으면 없는 최저가를
만들게 되므로, 표에 `same_item`을 항상 붙이고 문장으로도 밝힌다.
"""
from __future__ import annotations

from .config import affiliates, commission_rate
from .models import NetworkResult, Offer

SAME_ITEM_NOTE = ("같은 검색어에서 각 네트워크가 고른 상품이다. GTIN이 없어 동일 상품으로 "
                  "확인되지 않았다 — 가격 차이는 참고용이고, '최저가'라고 단정하지 않는다.")


def _key(offer: Offer) -> tuple:
    return (offer.price_krw if offer.price_krw is not None else 10**12,
            -(offer.expected_commission_krw or 0))


def cheapest(offers: list[Offer]) -> Offer | None:
    priced = [o for o in offers if o.comparable]
    return min(priced, key=_key) if priced else None


def best_commission(offers: list[Offer]) -> Offer | None:
    with_rate = [o for o in offers if o.expected_commission_krw is not None]
    return max(with_rate, key=lambda o: o.expected_commission_krw) if with_rate else None


def by_keyword(results: list[NetworkResult], keywords: list[str]) -> list[dict]:
    rows: list[dict] = []
    for keyword in keywords:
        offers: list[Offer] = []
        for result in results:
            if result.status.value != "OK":
                continue
            matched = [o for p in result.products if p.keyword == keyword for o in p.offers]
            if not matched:
                continue
            pick = cheapest(matched)
            if pick:
                offers.append(pick)
        if not offers:
            continue
        low = cheapest(offers)
        rich = best_commission(offers)
        rows.append({
            "keyword": keyword,
            "same_item": False,
            "offers": [o.to_dict() for o in offers],
            "cheapest": low.to_dict() if low else None,
            "best_commission": rich.to_dict() if rich else None,
            "note": SAME_ITEM_NOTE,
        })
    return rows


def same_item_groups(results: list[NetworkResult]) -> list[dict]:
    """GTIN이 양쪽에 있을 때만 '같은 상품' 비교를 만든다(현재 API들에선 드물다)."""
    groups: dict[str, list[Offer]] = {}
    for result in results:
        for product in result.products:
            if not product.gtin:
                continue
            groups.setdefault(product.gtin, []).extend(product.offers)
    out = []
    for gtin, offers in groups.items():
        networks = {o.network for o in offers}
        if len(networks) < 2:
            continue
        low = cheapest(offers)
        rich = best_commission(offers)
        out.append({"gtin": gtin, "same_item": True,
                    "offers": [o.to_dict() for o in offers],
                    "cheapest": low.to_dict() if low else None,
                    "best_commission": rich.to_dict() if rich else None,
                    "note": "GTIN이 같아 동일 상품으로 확인된 묶음이다."})
    return out


def by_network(results: list[NetworkResult]) -> list[dict]:
    rows = []
    for result in results:
        offers = [o for p in result.products for o in p.offers]
        low = cheapest(offers)
        rows.append({
            "network": result.name, "label": result.label, "status": result.status.value,
            "products": len(result.products), "offers": len(offers),
            "cheapest": low.to_dict() if low else None,
            "with_price": sum(1 for o in offers if o.comparable),
        })
    return rows


def commission_table() -> list[dict]:
    """네트워크별 요율표(추정). 실제 지급은 정산 화면이 확정한다."""
    rows = []
    for name, cfg in affiliates().get("networks", {}).items():
        table = cfg.get("commission", {})
        rate, source = commission_rate(name)
        rows.append({
            "network": name, "label": cfg.get("label", name),
            "default_rate": rate,
            "direct": table.get("direct"), "indirect": table.get("indirect"),
            "by_category": table.get("by_category") or {},
            "source": table.get("source") or source,
            "epistemic": "ESTIMATED",
        })
    return rows
