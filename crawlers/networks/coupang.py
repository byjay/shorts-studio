"""쿠팡파트너스 — 공식 Open API만 쓴다.

인증은 Bearer가 아니라 HMAC-SHA256(CEA 스킴)이다.
    signed_date = UTC "%y%m%dT%H%M%S" + "Z"
    message     = signed_date + method + path + query   (호스트 제외)
    signature   = HMAC-SHA256(secret, message).hexdigest()

호출하는 것: 상품 검색(search)·카테고리 베스트(bestcategories)·딥링크(deeplink).
호출하지 않는 것: coupang.com 상품 페이지(약관이 로봇·스크레이퍼 접근을 금지).
"""
from __future__ import annotations

import hashlib
import hmac
import time
import urllib.parse

from ..config import env
from ..http import ApiError, HttpClient
from ..models import NetworkResult, Product, Status
from .base import NetworkAdapter, Query, money


def signed_date(now: float | None = None) -> str:
    return time.strftime("%y%m%dT%H%M%SZ", time.gmtime(time.time() if now is None else now))


def authorization(access_key: str, secret_key: str, method: str, path: str,
                  query: str = "", date: str | None = None) -> str:
    date = date or signed_date()
    message = date + method.upper() + path + query
    signature = hmac.new(secret_key.encode("utf-8"), message.encode("utf-8"),
                         hashlib.sha256).hexdigest()
    return (f"CEA algorithm=HmacSHA256, access-key={access_key}, "
            f"signed-date={date}, signature={signature}")


class CoupangAdapter(NetworkAdapter):
    name = "coupang"
    label = "쿠팡파트너스"

    def __init__(self, client: HttpClient | None = None, settings: dict | None = None,
                 access_key: str | None = None, secret_key: str | None = None,
                 sub_id: str | None = None):
        super().__init__(client=client, settings=settings)
        self.access_key = access_key if access_key is not None else env("COUPANG_ACCESS_KEY")
        self.secret_key = secret_key if secret_key is not None else env("COUPANG_SECRET_KEY")
        # 쿠팡파트너스 가입 ID(예: AF5341256)는 정산 추적용 subId로 쓴다.
        self.sub_id = sub_id if sub_id is not None else env("COUPANG_SUB_ID", "AF5341256")

    def readiness(self) -> tuple[Status, str]:
        if not (self.access_key and self.secret_key):
            return Status.NO_KEY, ("쿠팡파트너스 Open API 액세스 키가 없다 "
                                   "(COUPANG_ACCESS_KEY / COUPANG_SECRET_KEY). "
                                   "partners.coupang.com → 오픈 API 신청에서 발급한다.")
        return Status.OK, "키 설정됨"

    # -- 호출 ----------------------------------------------------------
    def _get(self, path: str, params: dict) -> dict:
        query = urllib.parse.urlencode(params)
        host = self.settings["api"]["host"]
        auth = authorization(self.access_key, self.secret_key, "GET", path, query)
        data = self.client.get_json(f"{host}{path}?{query}", headers={"Authorization": auth},
                                    min_interval=self.settings.get("limits", {}).get("min_interval_s", 1.1))
        return self._unwrap(data)

    def _post(self, path: str, payload: dict) -> dict:
        host = self.settings["api"]["host"]
        auth = authorization(self.access_key, self.secret_key, "POST", path, "")
        data = self.client.post_json(f"{host}{path}", payload, headers={"Authorization": auth},
                                     min_interval=self.settings.get("limits", {}).get("min_interval_s", 1.1))
        return self._unwrap(data)

    @staticmethod
    def _unwrap(data: dict) -> dict:
        code = str(data.get("rCode", data.get("code", "0")))
        if code not in ("0", "200", "SUCCESS"):
            raise ApiError(f"쿠팡 API 오류 rCode={code} {data.get('rMessage') or data.get('message', '')}",
                           code=code)
        return data

    def search(self, keyword: str, limit: int) -> list[dict]:
        api = self.settings["api"]
        params = {"keyword": keyword, "limit": limit}
        if self.sub_id:
            params["subId"] = self.sub_id
        return self._get(api["search_path"], params).get("data") or []

    def best_by_category(self, category_id: str, limit: int) -> list[dict]:
        api = self.settings["api"]
        path = api["bestcategories_path"].format(category_id=category_id)
        params = {"limit": limit}
        if self.sub_id:
            params["subId"] = self.sub_id
        return self._get(path, params).get("data") or []

    def deeplink(self, urls: list[str]) -> list[dict]:
        if not urls:
            return []
        body = {"coupangUrls": urls[:50]}
        if self.sub_id:
            body["subId"] = self.sub_id
        return self._post(self.settings["api"]["deeplink_path"], body).get("data") or []

    # -- 수집 ----------------------------------------------------------
    def collect(self, query: Query) -> NetworkResult:
        self.started = time.monotonic()
        status, why = self.readiness()
        if status is not Status.OK:
            return self._result(status, why)
        if query.is_empty():
            return self._result(Status.OK, "검색어·카테고리가 없어 호출하지 않았다.")

        products: list[Product] = []
        notes: list[str] = []
        try:
            raw_items: list[tuple[str, dict]] = []
            for keyword in query.keywords[:3]:
                for item in self.search(keyword, query.limit):
                    raw_items.append((keyword, item))
            for category_id in query.categories[:3]:
                for item in self.best_by_category(category_id, query.limit):
                    raw_items.append(("", item))

            # 딥링크를 한 번에 바꾼다(상품 URL → 파트너스 추적 URL).
            urls = [i.get("productUrl") for _, i in raw_items if i.get("productUrl")]
            links: dict[str, dict] = {}
            if query.want_links and urls:
                try:
                    for link in self.deeplink(urls):
                        original = link.get("originalUrl") or ""
                        if original:
                            links[original] = link
                except ApiError as exc:
                    notes.append(f"딥링크 생성 실패({exc}) — 상품 URL만 저장했다.")

            seen: set[str] = set()
            for keyword, item in raw_items:
                pid = str(item.get("productId") or "")
                if not pid or pid in seen:
                    continue
                seen.add(pid)
                url = item.get("productUrl") or ""
                link = links.get(url) or {}
                offer = self._offer(
                    product_id=pid,
                    name=item.get("productName") or "",
                    url=url,
                    price=money(item.get("productPrice")),
                    category=item.get("categoryName") or item.get("category") or "",
                    affiliate_url=link.get("shortenUrl") or None,
                    image_url=item.get("productImage") or "",
                    extras={
                        "is_rocket": item.get("isRocket"),
                        "is_free_shipping": item.get("isFreeShipping"),
                        "commission_note": "요율은 카테고리 대표값(추정) — 정산 화면에서 확정된다",
                    },
                )
                products.append(Product(network=self.name, product_id=pid,
                                        name=offer.name, category=offer.category,
                                        keyword=keyword, offers=[offer]))
        except ApiError as exc:
            return self._result(Status.ERROR, f"쿠팡 API 실패: {exc}", products, notes, error=str(exc))

        msg = f"상품 {len(products)}건 수집"
        return self._result(Status.OK, msg, products, notes)
