"""데이터 모델 — 수집 결과와 그 결과의 '근거 등급'을 함께 들고 다닌다.

값마다 epistemic(근거 등급)을 붙인다. 이 저장소의 기존 규칙과 같은 어휘다.

    VERIFIED   공식 API·공식 페이지가 그대로 준 값
    CALCULATED 우리가 계산한 값(예: 1ml 단가)
    ESTIMATED  설정표·환율로 추정한 값(요율 등)
    UNCONFIRMED 확인하지 못한 값 — 화면에 쓰지 않는다
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


class Status(str, Enum):
    """네트워크 한 곳을 한 번 돌린 결과의 상태.

    이 값이 이 엔진의 정직성 그 자체다. 실패를 성공처럼 보이게 하는 길은
    상태를 뭉개는 것뿐이라, 상태마다 '무엇을 못 했는지'를 문장으로 같이 둔다.
    """

    OK = "OK"                    # 공식 경로로 수집 완료(0건일 수 있음)
    NO_KEY = "NO_KEY"            # 공식 API는 있으나 키·승인이 없음
    NO_PUBLIC_API = "NO_PUBLIC_API"  # 공식 상품 API 없음 → 대시보드 수동 경로만
    BLOCKED = "BLOCKED"          # 약관·robots가 자동 수집을 금지
    ERROR = "ERROR"              # 호출은 했으나 실패
    DISABLED = "DISABLED"        # 설정에서 끔

    @property
    def has_data(self) -> bool:
        return self is Status.OK

    @property
    def label_ko(self) -> str:
        return {
            Status.OK: "수집 완료",
            Status.NO_KEY: "키·승인 없음",
            Status.NO_PUBLIC_API: "공식 API 없음",
            Status.BLOCKED: "약관상 수집 금지",
            Status.ERROR: "수집 실패",
            Status.DISABLED: "사용 안 함",
        }[self]


STATUS_MEANING = {
    Status.OK: "공식 경로로 값을 받았습니다. 받은 값만 저장했습니다.",
    Status.NO_KEY: "공식 API가 있으나 액세스 키가 없어 호출하지 않았습니다. 값을 만들지 않았습니다.",
    Status.NO_PUBLIC_API: "공식 상품 API가 없습니다. 파트너 대시보드에서 사람이 내려받은 내보내기만 받습니다.",
    Status.BLOCKED: "이용약관·robots.txt가 자동 수집을 금지해 호출하지 않았습니다.",
    Status.ERROR: "호출이 실패했습니다. 부분 결과만 남기고 오류를 기록했습니다.",
    Status.DISABLED: "이번 실행에서 제외했습니다.",
}

EPISTEMIC = ("VERIFIED", "CALCULATED", "ESTIMATED", "UNCONFIRMED")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[^0-9a-z가-힣]+", "", text)


def slugify(text: str, fallback: str = "item", limit: int = 40) -> str:
    """D1 links.slug 규칙(`^[a-z0-9][a-z0-9-]{1,40}$`)에 맞춘 슬러그."""
    base = unicodedata.normalize("NFKC", text or "").lower()
    base = re.sub(r"[^a-z0-9가-힣]+", "-", base).strip("-")
    if not base:
        base = fallback
    # D1 정규식은 ASCII만 허용한다 → 한글은 짧은 해시로 바꾼다.
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", base):
        digest = hashlib.sha1((text or fallback).encode("utf-8")).hexdigest()[:6]
        ascii_part = re.sub(r"[^a-z0-9]+", "-", base.encode("ascii", "ignore").decode()).strip("-")
        base = f"{ascii_part}-{digest}" if ascii_part else digest
    base = base[:limit].strip("-") or fallback
    if not re.match(r"[a-z0-9]", base):
        base = f"i-{base}"[:limit]
    return base


@dataclass
class Offer:
    """한 네트워크에서 본 상품 하나의 판매 조건."""

    network: str
    network_product_id: str
    name: str
    url: str
    affiliate_url: str | None = None
    price_native: float | None = None
    currency: str = "KRW"
    price_krw: int | None = None
    price_epistemic: str = "UNCONFIRMED"
    commission_rate: float | None = None
    commission_source: str = ""          # "api" | "config" | "dashboard"
    category: str = ""
    image_url: str = ""
    checked_at: str = field(default_factory=now_iso)
    extras: dict = field(default_factory=dict)

    @property
    def link(self) -> str:
        return self.affiliate_url or self.url

    @property
    def expected_commission_krw(self) -> int | None:
        if self.price_krw is None or self.commission_rate is None:
            return None
        return int(round(self.price_krw * self.commission_rate))

    @property
    def comparable(self) -> bool:
        return bool(self.price_krw and self.price_krw > 0)

    def to_dict(self) -> dict:
        return {
            "network": self.network,
            "network_product_id": self.network_product_id,
            "name": self.name,
            "url": self.url,
            "affiliate_url": self.affiliate_url,
            "link": self.link,
            "price_native": self.price_native,
            "currency": self.currency,
            "price_krw": self.price_krw,
            "price_epistemic": self.price_epistemic,
            "commission_rate": self.commission_rate,
            "commission_percent": None if self.commission_rate is None else round(self.commission_rate * 100, 2),
            "commission_source": self.commission_source,
            "expected_commission_krw": self.expected_commission_krw,
            "category": self.category,
            "image_url": self.image_url,
            "checked_at": self.checked_at,
            "extras": self.extras,
        }


@dataclass
class Product:
    """네트워크 안에서 상품 하나. 같은 상품이 여러 판매처에 있으면 offers가 늘어난다."""

    network: str
    product_id: str
    name: str
    category: str = ""
    keyword: str = ""
    gtin: str = ""
    offers: list[Offer] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.network}:{self.product_id}"

    @property
    def best_price(self) -> Offer | None:
        priced = [o for o in self.offers if o.comparable]
        return min(priced, key=lambda o: o.price_krw) if priced else None

    @property
    def best_commission(self) -> Offer | None:
        with_rate = [o for o in self.offers if o.expected_commission_krw is not None]
        return max(with_rate, key=lambda o: o.expected_commission_krw) if with_rate else None

    def to_dict(self) -> dict:
        return {
            "id": self.key,
            "network": self.network,
            "product_id": self.product_id,
            "name": self.name,
            "category": self.category,
            "keyword": self.keyword,
            "gtin": self.gtin,
            "offers": [o.to_dict() for o in self.offers],
            "best_price": self.best_price.to_dict() if self.best_price else None,
            "best_commission": self.best_commission.to_dict() if self.best_commission else None,
        }


@dataclass
class NetworkResult:
    """네트워크 한 곳의 실행 결과. 실패해도 이 객체는 항상 돌아온다."""

    name: str
    label: str
    status: Status
    message: str = ""
    products: list[Product] = field(default_factory=list)
    started_at: str = field(default_factory=now_iso)
    finished_at: str = ""
    elapsed_ms: int = 0
    requests: int = 0
    notes: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def offer_count(self) -> int:
        return sum(len(p.offers) for p in self.products)

    @property
    def links(self) -> list[Offer]:
        return [o for p in self.products for o in p.offers if o.link]

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "status": self.status.value,
            "status_label": self.status.label_ko,
            "meaning": STATUS_MEANING[self.status],
            "message": self.message,
            "error": self.error,
            "products": len(self.products),
            "offers": self.offer_count,
            "requests": self.requests,
            "elapsed_ms": self.elapsed_ms,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "notes": self.notes,
        }
