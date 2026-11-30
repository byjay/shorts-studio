"""크롤러 엔진 테스트 — 네트워크 없이 전부 돈다(fake transport).

여기서 지키려는 것
1) 서명이 문서와 같은 문자열에서 계산되는가
2) 키가 없을 때 **호출조차 하지 않고** NO_KEY로 끝나는가
3) 한 네트워크가 죽어도 나머지가 살아남는가
4) 받은 값 외에 무엇도 만들지 않는가(비KRW 가격 → price_krw None)
5) D1 슬러그가 `^[a-z0-9][a-z0-9-]{1,40}$`를 만족하고 SQL 인용이 깨지지 않는가
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from crawlers import compare  # noqa: E402
from crawlers import d1  # noqa: E402
from crawlers.http import Response  # noqa: E402
from crawlers.models import Offer, Product, Status  # noqa: E402
from crawlers.networks import Query  # noqa: E402
from crawlers.networks.aliexpress import AliexpressAdapter, sign  # noqa: E402
from crawlers.networks.base import NetworkAdapter  # noqa: E402
from crawlers.networks.coupang import CoupangAdapter, authorization  # noqa: E402
from crawlers.networks.oliveyoung import OliveYoungAdapter  # noqa: E402
from crawlers.networks.tripcom import TripcomAdapter  # noqa: E402
from crawlers.runner import run_networks  # noqa: E402
from crawlers.store import Store  # noqa: E402


def fake_transport(routes):
    """routes: (method, url_prefix) → Response 또는 callable."""
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append({"method": method, "url": url, "headers": headers, "body": body})
        for (m, prefix), value in routes.items():
            if m == method and url.startswith(prefix):
                return value(url, body) if callable(value) else value
        raise AssertionError(f"예상치 못한 호출: {method} {url}")

    transport.calls = calls
    return transport


def boom(*_a, **_k):
    raise AssertionError("설정이 없는데 네트워크를 호출했다")


class TestCoupangSignature(unittest.TestCase):
    def test_signature_matches_hmac_of_documented_message(self):
        import hashlib
        import hmac

        date = "261130T120000Z"
        path = "/v2/providers/affiliate_open_api/apis/openapi/v1/products/search"
        query = "keyword=%EC%84%A0%ED%81%AC%EB%A6%BC&limit=10"
        header = authorization("AK", "SK", "GET", path, query, date=date)
        expected = hmac.new(b"SK", f"{date}GET{path}{query}".encode(), hashlib.sha256).hexdigest()
        self.assertIn(f"signature={expected}", header)
        self.assertIn("algorithm=HmacSHA256", header)
        self.assertIn("access-key=AK", header)
        self.assertIn(f"signed-date={date}", header)

    def test_no_key_stops_before_network(self):
        adapter = CoupangAdapter(client=_NoCallClient(), access_key="", secret_key="", sub_id="")
        result = adapter.collect(Query(keywords=["선크림"]))
        self.assertIs(result.status, Status.NO_KEY)
        self.assertEqual(result.products, [])
        self.assertEqual(_NoCallClient.calls, 0)

    def test_collect_parses_products_and_deeplinks(self):
        search = Response(200, json.dumps({"rCode": "0", "data": [{
            "productId": 80123, "productName": "선크림 50ml", "productPrice": 15900,
            "productUrl": "https://www.coupang.com/vp/products/80123",
            "productImage": "https://img/1.jpg", "categoryName": "뷰티",
            "isRocket": True, "isFreeShipping": True}]}))
        link = Response(200, json.dumps({"rCode": "0", "data": [{
            "originalUrl": "https://www.coupang.com/vp/products/80123",
            "shortenUrl": "https://link.coupang.com/a/abc"}]}))
        transport = fake_transport({("GET", "https://api-gateway.coupang.com"): search,
                                    ("POST", "https://api-gateway.coupang.com"): link})
        adapter = CoupangAdapter(client=_client(transport), access_key="AK", secret_key="SK",
                                 sub_id="AF5341256")
        result = adapter.collect(Query(keywords=["선크림"], limit=5))
        self.assertIs(result.status, Status.OK)
        self.assertEqual(len(result.products), 1)
        offer = result.products[0].offers[0]
        self.assertEqual(offer.price_krw, 15900)
        self.assertEqual(offer.affiliate_url, "https://link.coupang.com/a/abc")
        self.assertEqual(offer.expected_commission_krw, int(15900 * 0.03))
        self.assertIn("subId=AF5341256", transport.calls[0]["url"])

    def test_api_error_code_becomes_error_status_without_data(self):
        bad = Response(200, json.dumps({"rCode": "403", "rMessage": "권한 없음", "data": []}))
        transport = fake_transport({("GET", "https://api-gateway.coupang.com"): bad})
        adapter = CoupangAdapter(client=_client(transport), access_key="AK", secret_key="SK")
        result = adapter.collect(Query(keywords=["선크림"]))
        self.assertIs(result.status, Status.ERROR)
        self.assertEqual(result.products, [])


class TestAliexpress(unittest.TestCase):
    def test_sign_is_md5_of_secret_wrapped_sorted_pairs(self):
        import hashlib

        params = {"app_key": "k", "method": "m", "timestamp": "1", "sign_method": "md5"}
        joined = "".join(f"{k}{params[k]}" for k in sorted(params))
        expected = hashlib.md5(("S" + joined + "S").encode()).hexdigest().upper()
        self.assertEqual(sign(params, "S"), expected)
        self.assertEqual(sign(params, "S"), sign(dict(reversed(list(params.items()))), "S"))

    def test_no_key_stops(self):
        adapter = AliexpressAdapter(client=_NoCallClient(), app_key="", app_secret="", tracking_id="")
        result = adapter.collect(Query(keywords=["선크림"]))
        self.assertIs(result.status, Status.NO_KEY)
        self.assertEqual(_NoCallClient.calls, 0)

    def test_collect_reads_api_commission_and_keeps_foreign_price_unconverted(self):
        payload = {"aliexpress_affiliate_product_query_response": {"resp_result": {
            "resp_code": 200, "result": {"products": {"product": [
                {"product_id": "1001", "product_title": "Sun Cream SPF50",
                 "sale_price": "12.50", "target_sale_price": "17000",
                 "commission_rate": "5.0%", "promotion_link": "https://s.click.aliexpress.com/e/x",
                 "product_main_image_url": "https://img/a.jpg",
                 "second_level_category_name": "beauty", "currency": "KRW"},
                {"product_id": "1002", "product_title": "USD item", "sale_price": "3.99",
                 "target_sale_price": "3.99", "commission_rate": "8.0%",
                 "promotion_link": "https://s.click.aliexpress.com/e/y", "currency": "USD"},
            ]}}}}}
        transport = fake_transport({("POST", "https://api-sg.aliexpress.com"): Response(200, json.dumps(payload))})
        adapter = AliexpressAdapter(client=_client(transport), app_key="k", app_secret="s",
                                    tracking_id="t")
        result = adapter.collect(Query(keywords=["선크림"]))
        self.assertIs(result.status, Status.OK)
        by_id = {p.product_id: p for p in result.products}
        self.assertEqual(by_id["1001"].offers[0].price_krw, 17000)
        self.assertEqual(by_id["1001"].offers[0].commission_rate, 0.05)
        self.assertEqual(by_id["1001"].offers[0].commission_source, "api")
        self.assertIsNone(by_id["1002"].offers[0].price_krw)
        self.assertFalse(by_id["1002"].offers[0].comparable)
        self.assertTrue(any("원화 비교에서 제외" in n for n in result.notes))
        body = transport.calls[0]["body"].decode()
        self.assertIn("sign=", body)
        self.assertIn("tracking_id=t", body)


class TestOliveYoung(unittest.TestCase):
    def test_without_export_marks_no_public_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            adapter = OliveYoungAdapter(client=_NoCallClient(), directory=tmp)
            result = adapter.collect(Query(keywords=["선크림"]))
            self.assertIs(result.status, Status.NO_PUBLIC_API)
            self.assertEqual(result.products, [])
            self.assertIn("공식 상품 API가 없다", result.message)

    def test_export_requires_link_and_price(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "oy.json"), "w", encoding="utf-8") as fh:
                json.dump({"schema": "oliveyoung.curator.export/1", "items": [
                    {"product_id": "A1", "name": "선크림 50ml", "price_krw": 18000,
                     "category": "선케어", "affiliate_url": "https://oy.link/a1",
                     "checked_at": "2026-11-30"},
                    {"product_id": "A2", "name": "토너", "price_krw": 9000, "category": "스킨",
                     "checked_at": "2026-11-30"},
                ]}, fh, ensure_ascii=False)
            adapter = OliveYoungAdapter(client=_NoCallClient(), directory=tmp)
            result = adapter.collect(Query(keywords=["선크림"]))
            self.assertIs(result.status, Status.OK)
            self.assertEqual(len(result.products), 1)
            offer = result.products[0].offers[0]
            self.assertEqual(offer.price_krw, 18000)
            self.assertEqual(offer.commission_rate, 0.07)
            self.assertTrue(any("필수값 없음" in n for n in result.notes))


class TestTripcom(unittest.TestCase):
    def test_no_partner_credentials(self):
        adapter = TripcomAdapter(client=_NoCallClient(), aid="", sid="", token="", icode="")
        result = adapter.collect(Query(hotels=["1"], checkin="2026-12-01", checkout="2026-12-02"))
        self.assertIs(result.status, Status.NO_KEY)
        self.assertIn("가격 API", result.message)

    def test_credentials_but_no_query_does_not_call(self):
        adapter = TripcomAdapter(client=_NoCallClient(), aid="1", sid="2", token="t", icode="i")
        result = adapter.collect(Query())
        self.assertIs(result.status, Status.OK)
        self.assertEqual(result.products, [])
        self.assertIn("조회하지 않았다", result.message)


class _NoCallClient:
    calls = 0

    def __init__(self):
        self.requests = 0

    def request(self, *a, **k):
        type(self).calls += 1
        raise AssertionError("네트워크 호출 금지")

    def get_json(self, *a, **k):
        type(self).calls += 1
        raise AssertionError("네트워크 호출 금지")

    def post_json(self, *a, **k):
        type(self).calls += 1
        raise AssertionError("네트워크 호출 금지")


def _client(transport):
    from crawlers.http import HttpClient, RateLimiter

    return HttpClient(transport=transport, limiter=RateLimiter(clock=lambda: 0, sleep=lambda s: None))


class _SleepAdapter(NetworkAdapter):
    def __init__(self, name, delay, status=Status.OK, products=None):
        self.name = name
        self.label = name
        self.delay = delay
        self._status = status
        self._products = products or []
        self.client = type("C", (), {"requests": 0})()

    def readiness(self):
        return self._status, ""

    def collect(self, query):
        time.sleep(self.delay)
        return self._result(self._status, "done", list(self._products))


class TestRunnerConcurrency(unittest.TestCase):
    def test_three_networks_run_in_parallel(self):
        adapters = {n: _SleepAdapter(n, 0.3) for n in ("a", "b", "c")}
        started = time.monotonic()
        report = run_networks(["a", "b", "c"], keywords=["x"], adapters=adapters, max_workers=3)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.75, "순차 실행(0.9s)이면 동시 수집이 아니다")
        self.assertEqual(len(report.networks), 3)

    def test_one_failure_does_not_stop_others(self):
        class Broken(NetworkAdapter):
            name = "broken"
            label = "broken"
            client = type("C", (), {"requests": 0})()

            def readiness(self):
                return Status.OK, ""

            def collect(self, query):
                raise RuntimeError("boom")

        good = _SleepAdapter("good", 0, products=[Product(
            network="good", product_id="1", name="선크림", offers=[
                Offer(network="good", network_product_id="1", name="선크림",
                      url="https://x/1", price_native=1000, price_krw=1000,
                      price_epistemic="VERIFIED", commission_rate=0.07)])])
        report = run_networks(["broken", "good"], keywords=["선크림"],
                              adapters={"broken": Broken(), "good": good})
        statuses = {row["name"]: row["status"] for row in report.networks}
        self.assertEqual(statuses["broken"], "ERROR")
        self.assertEqual(statuses["good"], "OK")
        self.assertEqual(report.summary["offers"], 1)
        self.assertEqual(report.summary["priced_offers"], 1)

    def test_all_statuses_are_recorded_even_with_no_data(self):
        adapters = {n: _SleepAdapter(n, 0, status=Status.NO_KEY) for n in ("a", "b")}
        report = run_networks(["a", "b"], keywords=["x"], adapters=adapters)
        self.assertEqual(report.summary["status_counts"], {"NO_KEY": 2})
        self.assertEqual(report.summary["products"], 0)
        self.assertIsNone(report.summary["cheapest"])


def _offer(network, pid, price, rate, gtin=None, name="선크림"):
    return Product(network=network, product_id=pid, name=name, keyword="선크림", gtin=gtin or "",
                   offers=[Offer(network=network, network_product_id=pid, name=name,
                                 url=f"https://{network}/{pid}", price_native=price,
                                 price_krw=price, price_epistemic="VERIFIED",
                                 commission_rate=rate, commission_source="api")])


class TestCompare(unittest.TestCase):
    def test_cheapest_and_best_commission_differ(self):
        a = _offer("coupang", "1", 10000, 0.03)
        b = _offer("aliexpress", "2", 12000, 0.09)
        from crawlers.models import NetworkResult

        results = [NetworkResult("coupang", "쿠팡", Status.OK, products=[a]),
                   NetworkResult("aliexpress", "알리", Status.OK, products=[b])]
        rows = compare.by_keyword(results, ["선크림"])
        self.assertEqual(rows[0]["cheapest"]["network"], "coupang")
        self.assertEqual(rows[0]["best_commission"]["network"], "aliexpress")
        self.assertFalse(rows[0]["same_item"])
        self.assertIn("동일 상품으로", rows[0]["note"])

    def test_same_item_only_with_gtin(self):
        from crawlers.models import NetworkResult

        a = _offer("coupang", "1", 10000, 0.03, gtin="8801234567890")
        b = _offer("aliexpress", "2", 9000, 0.05, gtin="8801234567890")
        results = [NetworkResult("coupang", "쿠팡", Status.OK, products=[a]),
                   NetworkResult("aliexpress", "알리", Status.OK, products=[b])]
        groups = compare.same_item_groups(results)
        self.assertEqual(len(groups), 1)
        self.assertTrue(groups[0]["same_item"])
        self.assertEqual(groups[0]["cheapest"]["price_krw"], 9000)


class TestD1(unittest.TestCase):
    def test_slug_is_ascii_and_safe(self):
        offer = Offer(network="oliveyoung", network_product_id="A1",
                      name="라운드랩 자작나무 수분 선크림 50ml", url="https://oy/x", price_krw=18000)
        slug = d1.make_slug(offer)
        self.assertRegex(slug, r"^[a-z0-9][a-z0-9-]{1,40}$")
        self.assertLessEqual(len(slug), 41)
        self.assertTrue(slug.startswith("oy-"))

    def test_sql_escapes_quotes_and_upserts(self):
        offer = Offer(network="coupang", network_product_id="1", name="O'Neil 선크림 50ml",
                      url="https://c/1", affiliate_url="https://link.coupang.com/a/x",
                      price_krw=9900, commission_rate=0.03)
        rows = d1.rows_from_offers([offer])
        sql = d1.to_sql(rows)
        self.assertIn("O''Neil", sql)
        self.assertIn("ON CONFLICT(slug) DO UPDATE", sql)
        self.assertIn("https://link.coupang.com/a/x", sql)
        self.assertTrue(sql.strip().endswith("COMMIT;"))

    def test_duplicate_names_get_unique_slugs(self):
        offers = [Offer(network="coupang", network_product_id=str(i), name="선크림",
                        url=f"https://c/{i}", price_krw=1000 + i) for i in range(3)]
        rows = d1.rows_from_offers(offers)
        self.assertEqual(len({r["slug"] for r in rows}), 3)


class TestStore(unittest.TestCase):
    def test_save_and_read_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(os.path.join(tmp, "t.db"))
            adapters = {"a": _SleepAdapter("a", 0, products=[_offer("a", "1", 5000, 0.03)])}
            report = run_networks(["a"], keywords=["선크림"], adapters=adapters)
            store.start_run(["선크림"], ["a"])
            store.save(report.to_dict(), report.networks)
            offers = store.latest_offers()
            self.assertEqual(len(offers), 1)
            self.assertEqual(offers[0]["price_krw"], 5000)
            self.assertEqual(offers[0]["expected_commission_krw"], 150)
            store.close()


if __name__ == "__main__":
    unittest.main()
