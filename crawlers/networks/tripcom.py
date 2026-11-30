"""트립닷컴 제휴 — 자체 가입으로는 가격 API가 없다. 파트너 계약 후 API 2.0만.

사실 관계(2026-11-30 확인)
- 제휴 가입: kr.trip.com/partners — CPS, 호텔 3~5%·항공 0.9~1.5%·투어 2.4~4% (등급별).
  정산 최소 USD 200, 웹 쿠키 30일.
- 가격 API: Trip Partner API 2.0 (openservice.ctrip.com). aid·sid·token·icode를
  제휴 계약 후 트립닷컴이 발급하고, token은 파트너용 데모 코드로 생성한다. 이 저장소는
  token을 만들지 않고 환경변수로 받은 값만 쓴다.
- 상품 페이지 수집: trip.com robots.txt가 호텔 상세·API 경로를 Disallow. 하지 않는다.

키가 없으면 NO_KEY. 키가 있어도 호텔 ID·날짜가 없으면 호출하지 않고 그 사실을 남긴다.
"""
from __future__ import annotations

import time
import uuid

from ..config import env, redact
from ..http import ApiError, HttpClient
from ..models import NetworkResult, Product, Status
from .base import NetworkAdapter, Query, money


def _walk_prices(node, out: list[tuple[str, float]]):
    """응답 구조가 버전마다 달라서, 가격 키를 재귀로 찾되 이름이 분명한 것만 쓴다."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("TotalPrice", "Price", "BasePrice") and isinstance(value, (int, float, str)):
                amount = money(value)
                if amount:
                    out.append((key, amount))
            else:
                _walk_prices(value, out)
    elif isinstance(node, list):
        for item in node:
            _walk_prices(item, out)


class TripcomAdapter(NetworkAdapter):
    name = "tripcom"
    label = "트립닷컴 제휴(파트너 API)"

    def __init__(self, client: HttpClient | None = None, settings: dict | None = None,
                 aid: str | None = None, sid: str | None = None, token: str | None = None,
                 icode: str | None = None):
        super().__init__(client=client, settings=settings)
        self.aid = aid if aid is not None else env("TRIP_AID")
        self.sid = sid if sid is not None else env("TRIP_SID")
        self.token = token if token is not None else env("TRIP_TOKEN")
        self.icode = icode if icode is not None else env("TRIP_ICODE")

    def readiness(self) -> tuple[Status, str]:
        missing = [n for n, v in (("TRIP_AID", self.aid), ("TRIP_SID", self.sid),
                                  ("TRIP_TOKEN", self.token), ("TRIP_ICODE", self.icode)) if not v]
        if missing:
            return Status.NO_KEY, (
                "트립닷컴 파트너 API 자격증명이 없다(" + ", ".join(missing) + "). "
                "제휴 승인(aid·sid)과 token·icode를 트립닷컴에서 받아야 한다. "
                "가입만으로는 가격 API가 열리지 않는다(공개 가격 API 없음).")
        return Status.OK, f"aid={redact(self.aid)} sid={redact(self.sid)}"

    def hotel_availability(self, hotels: list[str], checkin: str, checkout: str,
                           currency: str = "KRW") -> dict:
        api = self.settings["api"]
        query = {
            "e": "r6", "aid": self.aid, "sid": self.sid, "token": self.token,
            "icode": self.icode, "uuid": uuid.uuid4().hex,
        }
        import urllib.parse

        url = api["endpoint"] + "?" + urllib.parse.urlencode(query)
        payload = {
            "CheckInTime": checkin,
            "CheckOuttime": checkout,
            "HotelIDs": [int(h) if str(h).isdigit() else h for h in hotels[:20]],
            "Language": "ko_KR",
            "Currency": currency,
            "QueryType": "List",
            "Adults": 2,
            "ChildRen": [],
            "UserIPCountryCode": "KR",
            "POS": "KR",
            "Device": "Desktop",
            "AllianceID": int(self.aid) if str(self.aid).isdigit() else self.aid,
            "SID": int(self.sid) if str(self.sid).isdigit() else self.sid,
            "QueryKey": uuid.uuid4().hex[:20],
            "FunctionOptions": ["detailed_cancellation_policy"],
        }
        resp = self.client.request("POST", url, json_body=payload,
                                   min_interval=self.settings.get("limits", {}).get("min_interval_s", 1.5))
        if resp.status != 200:
            raise ApiError(f"HTTP {resp.status}: {resp.body[:200]}", resp.status)
        return resp.json()

    def collect(self, query: Query) -> NetworkResult:
        self.started = time.monotonic()
        status, why = self.readiness()
        if status is not Status.OK:
            return self._result(status, why)
        if not query.hotels or not (query.checkin and query.checkout):
            return self._result(Status.OK, "자격증명은 있으나 호텔 ID·체크인/아웃 날짜가 없어 조회하지 않았다.",
                                notes=["--hotel-id 와 --checkin/--checkout 를 주면 조회한다."])

        products: list[Product] = []
        notes: list[str] = []
        try:
            data = self.hotel_availability(query.hotels, query.checkin, query.checkout)
            entries = data.get("HotelList") or data.get("hotelList") or []
            if isinstance(entries, dict):
                entries = [entries]
            for entry in entries:
                hotel_id = str(entry.get("HotelID") or entry.get("hotelId") or "")
                if not hotel_id:
                    continue
                prices: list[tuple[str, float]] = []
                _walk_prices(entry, prices)
                if not prices:
                    notes.append(f"호텔 {hotel_id}: 응답에 가격 필드가 없어 제외(형식 확인 필요)")
                    continue
                kind, amount = min(prices, key=lambda p: p[1])
                name = entry.get("HotelName") or entry.get("hotelName") or f"호텔 {hotel_id}"
                offer = self._offer(
                    product_id=hotel_id, name=str(name),
                    url=f"https://kr.trip.com/hotels/detail/?hotelId={hotel_id}",
                    price=amount, currency="KRW", category="hotel",
                    extras={"price_field": kind, "checkin": query.checkin,
                            "checkout": query.checkout, "city": entry.get("CityName", ""),
                            "response_shape": "Trip Partner API 2.0 — 실키 첫 호출에서 형식 확인 필요"},
                )
                products.append(Product(network=self.name, product_id=hotel_id, name=str(name),
                                        category="hotel", offers=[offer]))
        except (ApiError, ValueError) as exc:
            return self._result(Status.ERROR, f"트립닷컴 API 실패: {exc}", products, notes, error=str(exc))

        return self._result(Status.OK, f"호텔 {len(products)}건 조회", products, notes)
