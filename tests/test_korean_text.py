"""한국어 문장 검수·호흡 테스트 — 자막에 나가기 전 규칙(네트워크 없음)."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio import korean_text as K  # noqa: E402


class NormalizeTest(unittest.TestCase):
    def test_common_typos(self):
        self.assertEqual(K.normalize("몇일 걸려요"), "며칠 걸려요")
        self.assertEqual(K.normalize("오랫만이네요"), "오랜만이네요")
        self.assertEqual(K.normalize("그건 안되요"), "그건 안 돼요")

    def test_units_and_prices(self):
        self.assertEqual(K.normalize("2 개 23230 원"), "2개 23,230원")
        self.assertEqual(K.normalize("30 ml 짜리"), "30ml 짜리")

    def test_punctuation_spacing(self):
        self.assertEqual(K.normalize("좋아요 , 진짜로 !"), "좋아요, 진짜로!")
        self.assertEqual(K.normalize("좋아요... 정말"), "좋아요… 정말")

    def test_arrow_becomes_speech(self):
        out = K.normalize("한 개씩 사던 습관 → 두 개 묶음")
        self.assertNotIn("→", out)
        self.assertIn("이제는 두 개 묶음", out)

    def test_dependent_noun_spacing(self):
        self.assertEqual(K.normalize("할수 있다"), "할 수 있다")


class CheckTest(unittest.TestCase):
    def test_empty_and_unterminated(self):
        self.assertTrue(K.check(""))
        self.assertTrue(any("문장 끝" in x for x in K.check("끝이 없다")))
        self.assertEqual(K.check("문장이 끝났어요."), [])

    def test_long_sentence_flagged(self):
        self.assertTrue(any("70자" in x or "자막" in x for x in K.check("가" * 80 + ".")))


class BreathTest(unittest.TestCase):
    def test_adds_comma_at_clause_not_mid_phrase(self):
        out = K.with_breath("선크림을 한 개씩 사던 습관에서 두 개 묶음으로 바꾸고 나서 매일 넉넉하게 바릅니다")
        self.assertNotIn("바꾸고, 나서", out)
        self.assertIn(",", out)

    def test_short_text_untouched_and_meaning_kept(self):
        short = "좋아요."
        self.assertEqual(K.with_breath(short), short)
        text = "세제 하나면 빨래가 간단해지고 시간이 줄어들어서 매일 쓰기 편합니다"
        out = K.with_breath(text)
        self.assertEqual(out.replace(",", ""), text)

    def test_existing_comma_is_respected(self):
        text = "가격이 좋고, 발림도 가볍습니다"
        self.assertEqual(K.with_breath(text), text)


if __name__ == "__main__":
    unittest.main()
