"""네트워크 어댑터 공통 뼈대.

어댑터 하나가 하는 일은 세 가지뿐이다.
1) 설정을 확인하고, 없으면 **호출 전에** NO_KEY/NO_PUBLIC_API로 멈춘다.
2) 공식 경로로만 받는다(BLOCKED 경로는 시도조차 하지 않는다).
3) 받은 것을 Offer/Product로 옮기고, 요율 근거를 함께 적는다.

예외가 나도 러너는 NetworkResult(ERROR)를 받는다 — 한 곳이 죽어도 나머지는 돈다.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..config import commission_rate, network as network_cfg
from ..http import ApiError, HttpClient
from ..models import NetworkResult, Offer, Product, Status, now_iso


@dataclass
class Query:
    """한 번의 수집에 무엇을 물을지."""

    keywords: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    limit: int = 10
    hotels: list[str] = field(default_factory=list)
    checkin: str = ""
    checkout: str = ""
    want_links: bool = True

    def is_empty(self) -> bool:
        return not (self.keywords or self.categories or self.hotels)


class NetworkAdapter:
    name = "base"
    label = "base"
    started: float = 0.0

    def __init__(self, client: HttpClient | None = None, settings: dict | None = None):
        self.client = client or HttpClient()
        if settings is not None:
            self.settings = settings
        elif self.name in _known():
            self.settings = network_cfg(self.name)
        else:
            self.settings = {}
        self.started = 0.0

    # -- 설정 확인 -----------------------------------------------------
    def readiness(self) -> tuple[Status, str]:
        raise NotImplementedError

    def collect(self, query: Query) -> NetworkResult:
        raise NotImplementedError

    # -- 도우미 --------------------------------------------------------
    def _result(self, status: Status, message: str = "", products: list[Product] | None = None,
                notes: list[str] | None = None, error: str = "") -> NetworkResult:
        return NetworkResult(
            name=self.name, label=self.label, status=status, message=message,
            products=products or [], started_at=now_iso(),
            elapsed_ms=int((time.monotonic() - self.started) * 1000) if self.started else 0,
            requests=self.client.requests, notes=notes or [], error=error,
        )

    def _offer(self, *, product_id: str, name: str, url: str, price: float | None,
               currency: str = "KRW", category: str = "", affiliate_url: str | None = None,
               commission: float | None = None, commission_source: str = "",
               image_url: str = "", extras: dict | None = None) -> Offer:
        """가격 통화가 KRW일 때만 price_krw를 채운다(환산값을 만들지 않는다)."""
        rate = commission
        if rate is None or commission_source != "api":
            cfg_rate, src = commission_rate(self.name, category)
            if rate is None:
                rate, commission_source = cfg_rate, src
        price_krw = int(round(price)) if (price is not None and currency.upper() == "KRW") else None
        return Offer(
            network=self.name, network_product_id=str(product_id), name=name, url=url,
            affiliate_url=affiliate_url, price_native=price, currency=currency.upper(),
            price_krw=price_krw,
            price_epistemic="VERIFIED" if price_krw is not None else "UNCONFIRMED",
            commission_rate=rate, commission_source=commission_source or "",
            category=category, image_url=image_url, checked_at=now_iso(), extras=extras or {},
        )

    @staticmethod
    def _fail(exc: Exception) -> NetworkResult:
        raise exc


def _known() -> set[str]:
    from ..config import affiliates

    return set(affiliates().get("networks", {}))


def money(value) -> float | None:
    """'7,400원', '19.94', 'US $3.99' → float. 숫자가 없으면 None(0으로 만들지 않는다)."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = "".join(ch for ch in str(value) if ch.isdigit() or ch in ".-")
    try:
        return float(cleaned)
    except ValueError:
        return None
