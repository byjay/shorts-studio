"""쿠팡 여행 준비물 매칭 — 노선 성격, 대가성 문구, 없는 링크를 만들지 않는다."""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from studio import travel_products as TP  # noqa: E402
from studio import travel_routes as TR  # noqa: E402


class TestRecommend(unittest.TestCase):
    def test_domestic_gets_three_and_deterministic(self):
        a = TP.recommend("busan", "jeju", 299, "domestic")
        b = TP.recommend("busan", "jeju", 299, "domestic")
        self.assertEqual([x["name"] for x in a], [x["name"] for x in b])
        self.assertEqual(len(a), 3)
        self.assertEqual(a[0]["name"], "기내용 캐리어 20인치")

    def test_longhaul_has_adapter(self):
        items = TP.recommend("seoul", "newyork", 11000, "longhaul")
        names = [i["name"] for i in items]
        self.assertIn("해외 멀티 어댑터", names)

    def test_profile_inferred_when_empty(self):
        self.assertEqual(TR.route_profile("busan", "jeju"), "domestic")
        self.assertIn(TP.recommend("busan", "jeju", 299)[0]["tag"], ("carry_on", "neck_pillow", "power_bank"))

    def test_every_item_has_honest_search_url(self):
        for it in TP.recommend("seoul", "paris", 9000, "longhaul"):
            self.assertTrue(it["search_url"].startswith("https://www.coupang.com/np/search?q="))
            self.assertNotIn("link.coupang.com", it["search_url"])


class TestCopy(unittest.TestCase):
    def setUp(self):
        self.ep = TR.build_episode("busan", "jeju", "long", 60)
        self.items = TP.recommend("busan", "jeju", 299, "domestic")

    def test_description_has_disclosure_and_no_raw_link(self):
        text = TP.description_block(self.ep, self.items, link="https://go.codeb.app/travel-busan-jeju")
        self.assertIn("쿠팡 파트너스", text)
        self.assertIn("https://go.codeb.app/travel-busan-jeju", text)
        self.assertNotIn("www.coupang.com", text)       # 원링크 직접 노출 금지

    def test_description_without_link_stays_honest(self):
        text = TP.description_block(self.ep, self.items)
        self.assertNotIn("http", text.replace("https://go", ""))

    def test_pinned_comment(self):
        text = TP.pinned_comment(self.ep, self.items, link="https://go.codeb.app/x")
        self.assertIn("부산 → 제주", text)
        self.assertIn(self.items[0]["name"], text)
        self.assertIn("쿠팡 파트너스", text)
        self.assertLessEqual(len(text), 10000)

    def test_metadata_bundle(self):
        md = TP.metadata(self.ep, self.items, link="https://go.codeb.app/x")
        self.assertIn("description", md)
        self.assertIn("pinned_comment", md)
        self.assertEqual(md["link_rows"][0]["target_type"], "search")
        self.assertTrue(md["tags"])

    def test_scenes_carry_product_pill(self):
        products = [sc.get("product") for sc in self.ep["scenes"] if sc.get("product")]
        self.assertTrue(products)
        for p in products:
            self.assertIn("note", p)
            self.assertIn("name", p)


if __name__ == "__main__":
    unittest.main()
