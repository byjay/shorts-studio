"""알리익스프레스 어필리에이트 — 공식 Open Platform API.

서명: sign = MD5(app_secret + (key+value 를 키 정렬해 이어붙인 문자열) + app_secret), 대문자.
게이트웨이: https://api-sg.aliexpress.com/sync (POST, x-www-form-urlencoded)

호출: aliexpress.affiliate.product.query (키워드 검색), 필요 시 link.generate.
응답의 commission_rate(예 "5.0%")는 플랫폼이 직접 준 값이라 추정표보다 우선한다.
"""
from __future__ import annotations

import hashlib
import time
import urllib.parse

from ..config import env
from ..http import ApiError, HttpClient
from ..models import NetworkResult, Product, Status
from .base import NetworkAdapter, Query, money


def sign(params: dict, secret: str) -> str:
    joined = "".join(f"{k}{params[k]}" for k in sorted(params) if k != "sign")
    return hashlib.md5((secret + joined + secret).encode("utf-8")).hexdigest().upper()


def rate_from_text(text) -> float | None:
    """'5.0%' → 0.05. 숫자가 없으면 None."""
    if text in (None, ""):
        return None
    digits = "".join(ch for ch in str(text) if ch.isdigit() or ch == ".")
    try:
        return round(float(digits) / 100.0, 4)
    except ValueError:
        return None


class AliexpressAdapter(NetworkAdapter):
    name = "aliexpress"
    label = "알리익스프레스 어필리에이트"

    def __init__(self, client: HttpClient | None = None, settings: dict | None = None,
                 app_key: str | None = None, app_secret: str | None = None,
                 tracking_id: str | None = None):
        super().__init__(client=client, settings=settings)
        self.app_key = app_key if app_key is not None else env("ALIEXPRESS_APP_KEY")
        self.app_secret = app_secret if app_secret is not None else env("ALIEXPRESS_APP_SECRET")
        self.tracking_id = tracking_id if tracking_id is not None else env("ALIEXPRESS_TRACKING_ID")

    def readiness(self) -> tuple[Status, str]:
        missing = [name for name, value in (
            ("ALIEXPRESS_APP_KEY", self.app_key),
            ("ALIEXPRESS_APP_SECRET", self.app_secret),
            ("ALIEXPRESS_TRACKING_ID", self.tracking_id),
        ) if not value]
        if missing:
            return Status.NO_KEY, ("알리익스프레스 어필리에이트 키가 없다(" + ", ".join(missing) + "). "
                                   "portals.aliexpress.com 가입 → Open Platform 앱 생성 → Tracking ID 발급.")
        return Status.OK, "키 설정됨"

    # -- 서명 호출 -----------------------------------------------------
    def call(self, method: str, extra: dict) -> dict:
        api = self.settings["api"]
        params = {
            "app_key": self.app_key,
            "method": method,
            "sign_method": api.get("sign_method", "md5"),
            "timestamp": str(int(time.time() * 1000)),
            "format": "json",
            "v": api.get("version", "2.0"),
        }
        params.update({k: v for k, v in extra.items() if v is not None})
        params["sign"] = sign(params, self.app_secret)
        body = urllib.parse.urlencode(params).encode("utf-8")
        resp = self.client.request(
            "POST", api["endpoint"],
            headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"},
            body=body,
            min_interval=self.settings.get("limits", {}).get("min_interval_s", 1.0),
        )
        if resp.status != 200:
            raise ApiError(f"HTTP {resp.status}: {resp.body[:200]}", resp.status, "http")
        data = resp.json()
        if "error_response" in data:
            err = data["error_response"]
            raise ApiError(f"알리 API 오류 {err.get('code')} {err.get('msg') or err.get('sub_msg', '')}",
                           code=str(err.get("code")))
        return data

    def product_query(self, keyword: str, limit: int) -> list[dict]:
        api = self.settings["api"]
        data = self.call(api["method"], {
            "keywords": keyword,
            "page_no": 1,
            "page_size": limit,
            "tracking_id": self.tracking_id,
            "target_currency": api.get("currency", "KRW"),
            "target_language": api.get("language", "KO"),
            "ship_to_country": api.get("ship_to", "KR"),
            "sort": "SALE_PRICE_ASC",
        })
        wrapper = data.get("aliexpress_affiliate_product_query_response") or {}
        result = (wrapper.get("resp_result") or {})
        code = result.get("resp_code", wrapper.get("resp_code", 200))
        if str(code) not in ("200", "0"):
            raise ApiError(f"알리 응답 오류 resp_code={code} {result.get('resp_msg', '')}", code=str(code))
        products = ((result.get("result") or {}).get("products") or {})
        items = products.get("product")
        if isinstance(items, dict):
            items = [items]
        return items or []

    # -- 수집 ----------------------------------------------------------
    def collect(self, query: Query) -> NetworkResult:
        self.started = time.monotonic()
        status, why = self.readiness()
        if status is not Status.OK:
            return self._result(status, why)
        if not query.keywords:
            return self._result(Status.OK, "검색어가 없어 호출하지 않았다.")

        products: list[Product] = []
        notes: list[str] = []
        try:
            for keyword in query.keywords[:3]:
                for item in self.product_query(keyword, query.limit):
                    pid = str(item.get("product_id") or item.get("productId") or "")
                    if not pid:
                        continue
                    currency = (item.get("currency") or self.settings["api"].get("currency", "KRW")).upper()
                    price = money(item.get("target_sale_price") or item.get("sale_price"))
                    rate = rate_from_text(item.get("commission_rate"))
                    offer = self._offer(
                        product_id=pid,
                        name=item.get("product_title") or "",
                        url=item.get("product_detail_url") or item.get("promotion_link") or "",
                        price=price,
                        currency=currency,
                        category=item.get("second_level_category_name")
                        or item.get("first_level_category_name") or "",
                        affiliate_url=item.get("promotion_link") or None,
                        commission=rate,
                        commission_source="api" if rate is not None else "",
                        image_url=item.get("product_main_image_url") or "",
                        extras={
                            "original_price": item.get("target_original_price") or item.get("original_price"),
                            "evaluate_rate": item.get("evaluate_rate"),
                            "orders": item.get("lastest_volume"),
                            "ship_to_days": item.get("ship_to_days"),
                            "currency_note": "" if currency == "KRW"
                            else f"{currency} 표시 — 원화 환산하지 않았다(환율 추정하지 않음)",
                        },
                    )
                    if offer.price_krw is None:
                        notes.append(f"{pid}: {currency} 가격이라 원화 비교에서 제외")
                    products.append(Product(network=self.name, product_id=pid, name=offer.name,
                                            category=offer.category, keyword=keyword, offers=[offer]))
        except ApiError as exc:
            return self._result(Status.ERROR, f"알리 API 실패: {exc}", products, notes, error=str(exc))

        return self._result(Status.OK, f"상품 {len(products)}건 수집", products, notes)
