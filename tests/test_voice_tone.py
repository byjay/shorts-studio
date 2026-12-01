"""목소리 톤 매칭 테스트 — 리뷰 유형·상품 성격으로 6프리셋 중 하나(합성 없이 규칙만)."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio import product_intel as PI  # noqa: E402
from studio.voice import presets as VP  # noqa: E402


def intel_for(**product):
    base = dict(id="7232503577", name="AHC 마스터즈 아쿠아 리치 선크림 SPF50+ PA++++, 30ml, 2개",
                category_name="뷰티", price_krw=11700, discount_pct=51, keyword="선크림",
                selling_point="51% 할인")
    base.update(product)
    return PI.plan(base, use_llm=False), base


class PresetMatchTest(unittest.TestCase):
    def test_six_presets_with_breath_settings(self):
        self.assertEqual(len(VP.PRESETS), 6)
        for pid, p in VP.PRESETS.items():
            self.assertTrue(p["voice"].startswith("ko-KR-"), pid)
            self.assertIn("breath_min", p)
            self.assertIn("breath_commas", p)

    def test_beauty_review_types_pick_bright_review_voice(self):
        intel, product = intel_for()
        preset = VP.for_review_types(intel, product)
        self.assertEqual(preset["id"], "sunhi-bright")
        self.assertIn("리뷰 유형", preset["reason"])

    def test_living_review_types_pick_friendly_voice(self):
        intel, product = intel_for(id="9663157579", name="클린드롭 딥 클린 초고농축 캡슐세제, 1개, 150개입",
                                   category_name="생활", price_krw=7400, discount_pct=81,
                                   keyword="캡슐세제", selling_point="81% 할인")
        self.assertEqual(VP.for_review_types(intel, product)["id"], "hyunsu-friendly")

    def test_same_product_same_voice(self):
        intel, product = intel_for()
        self.assertEqual(VP.for_review_types(intel, product)["id"],
                         VP.for_review_types(intel, product)["id"])

    def test_unknown_types_fall_back_to_category(self):
        preset = VP.for_review_types({}, dict(id="x", category_name="뷰티"))
        self.assertIn(preset["id"], VP.PRESETS)

    def test_breath_uses_preset_settings(self):
        preset = VP.get("sunhi-bright")
        out = VP.with_breath("선크림을 한 개씩 사던 습관에서 두 개 묶음으로 바꾸고 나서 매일 넉넉하게 바릅니다",
                             preset)
        self.assertIn(",", out)
        self.assertNotIn("바꾸고, 나서", out)


if __name__ == "__main__":
    unittest.main()
