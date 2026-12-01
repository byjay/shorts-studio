"""수동(브라우저) 링크 카탈로그 로더.

Open API 키가 없을 때(최종 승인 전)는 파트너스 웹의 '링크 생성' 화면에서
사람이 만든 단축 링크를 파일로 받아 쓴다. 이 모듈은 그 파일을 Offer 로 읽는다.

    from crawlers.manual_links import load
    offers = load("crawlers/out/products_manual_20261201.json")

    python3 -m crawlers.manual_links crawlers/out/products_manual_20261201.json

원칙: 파일에 적힌 값만 쓴다. 요율처럼 설정표에서 오는 값은 ESTIMATED 로 표시하고,
없는 값은 만들지 않는다.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .models import Offer, Product


def _offer(network_block: dict) -> Offer:
    n = network_block
    extras = dict(n.get("extras") or {})
    extras["collected_by"] = extras.get("collected_by", "partners_web_manual")
    return Offer(
        network="coupang",
        network_product_id=str(n.get("network_product_id") or ""),
        name=n.get("name") or "",
        url=n.get("url") or "",
        affiliate_url=n.get("affiliate_url") or None,
        price_native=n.get("price_native"),
        currency=n.get("currency") or "KRW",
        price_krw=n.get("price_krw"),
        price_epistemic=n.get("price_epistemic") or "VERIFIED",
        commission_rate=n.get("commission_rate"),
        commission_source=n.get("commission_source") or "config",
        category=n.get("category") or "",
        image_url=n.get("image_url") or "",
        checked_at=n.get("checked_at") or "",
        extras=extras,
    )


def load(path: str | Path) -> list[Product]:
    """products_multi 형식(또는 coupang.affiliate_links 형식) 파일 → Product 목록."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    products: list[Product] = []

    if isinstance(data.get("items"), list) and data.get("schema") == "coupang.affiliate_links/1":
        for it in data["items"]:
            pid = str((it.get("coupang") or {}).get("productId") or "")
            offer = Offer(
                network="coupang", network_product_id=pid, name=it.get("name") or "",
                url="https://www.coupang.com/vp/products/%s" % pid,
                affiliate_url=it.get("affiliate_url") or None,
                price_native=it.get("price_krw"), currency="KRW", price_krw=it.get("price_krw"),
                price_epistemic="VERIFIED", commission_rate=it.get("commission_rate_est"),
                commission_source="config", category=it.get("category_name") or "",
                image_url=it.get("image_url") or "", checked_at=it.get("collected_at") or "",
                extras={"banner_iframe_url": it.get("banner_iframe_url"),
                        "channel_id": it.get("channel_id"),
                        "collected_by": "partners_web_manual"},
            )
            products.append(Product(network="coupang", product_id=pid, name=offer.name,
                                    category=offer.category, keyword=it.get("source_query") or "",
                                    offers=[offer]))
        return products

    for p in data.get("products") or []:
        offers = [_offer(o) for o in (p.get("offers") or [])]
        if not offers:
            continue
        products.append(Product(network=p.get("network") or "coupang",
                                product_id=str(p.get("product_id") or ""),
                                name=p.get("name") or "", category=p.get("category") or "",
                                keyword=p.get("keyword") or "", offers=offers))
    return products


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: python3 -m crawlers.manual_links <file.json> [file2.json ...]")
        return 2
    total = 0
    for path in argv:
        products = load(path)
        total += len(products)
        links = sum(1 for p in products for o in p.offers if o.affiliate_url)
        print(f"{path}: 상품 {len(products)} · 제휴 링크 {links}")
        for p in products[:3]:
            o = p.offers[0]
            print(f"  {o.price_krw:>7,}원  {p.name[:38]}  {o.affiliate_url or '(링크 없음)'}")
    print(f"합계 {total}건")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
