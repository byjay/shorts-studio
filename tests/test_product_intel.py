"""리뷰 유형 택소노미·분석 테스트 — 네트워크 없이 규칙 경로만 돈다."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio import product_intel as PI  # noqa: E402


def product(**kw):
    base = dict(id="7232503577", name="AHC 마스터즈 아쿠아 리치 선크림 SPF50+ PA++++, 30ml, 2개",
                category_name="뷰티", price_krw=11700, discount_pct=51, keyword="선크림",
                selling_point="51% 할인")
    base.update(kw)
    return base


class TaxonomyTest(unittest.TestCase):
    def test_at_least_24_types_with_unique_ids(self):
        ids = [t["id"] for t in PI.REVIEW_TYPES]
        self.assertGreaterEqual(len(ids), 24)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(t["axis"] in PI.AXES for t in PI.REVIEW_TYPES))
        self.assertTrue(all(t["label"] and t["cues"] for t in PI.REVIEW_TYPES))

    def test_four_axes_are_present(self):
        axes = {t["axis"] for t in PI.REVIEW_TYPES}
        self.assertEqual(axes, set(PI.AXES))


class ClassifyTest(unittest.TestCase):
    def test_review_text_is_tagged_by_axis(self):
        text = ("가성비 좋아서 두 개 쟁여뒀어요. 발림이 가볍고 자극이 없어서 매일 바릅니다. "
                "다만 용량이 작아서 금방 준다는 게 아쉬워요.")
        rows = PI.classify(text)
        ids = {r["id"] for r in rows}
        self.assertTrue({"value", "bulk", "absorb", "sensitive", "size"} & ids, ids)
        self.assertEqual(rows, PI.classify(text))          # 결정적


class RulePlanTest(unittest.TestCase):
    def setUp(self):
        self.intel = PI.plan(product(), use_llm=False)

    def test_all_recipe_fields_exist(self):
        for key in ("search_intent", "review_types", "reviews_pros", "before_after_effect",
                    "target_who", "drawback", "review_keywords", "headline", "hook_line",
                    "review_cues", "product_head", "core_use", "review_basis"):
            self.assertIn(key, self.intel)
        self.assertEqual(self.intel["review_basis"], "info")
        self.assertEqual(self.intel["source"], "rule")

    def test_types_cover_every_axis(self):
        axes = {r["axis"] for r in self.intel["review_types"]}
        self.assertEqual(axes, set(PI.AXES))

    def test_short_head_and_headline_lengths(self):
        self.assertEqual(self.intel["product_head"], "AHC 선크림")
        for stage in ("hook", "pros", "pick", "cta"):
            self.assertLessEqual(len(self.intel["headline"][stage]), 16)

    def test_no_invented_review_numbers(self):
        blob = " ".join(self.intel["reviews_pros"]) + self.intel["before_after_effect"]
        self.assertNotRegex(blob, r"리뷰\s*\d")

    def test_keywords_come_from_analysis_text(self):
        self.assertTrue(self.intel["review_keywords"])
        self.assertTrue(self.intel["review_cues"])


class ParticleTest(unittest.TestCase):
    def test_이라면_particle(self):
        self.assertEqual(PI.with_이라면("사람"), "사람이라면")
        self.assertEqual(PI.with_이라면("1인가구"), "1인가구라면")


if __name__ == "__main__":
    unittest.main()
