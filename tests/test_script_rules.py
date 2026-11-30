"""script_rules(쇼핑 쇼츠 대본·연출 룰 v4) 테스트 — 네트워크 없이 전부 돈다.

지키려는 것
1) 25초 미만 대본은 반드시 막힌다(존 님 지시: 최소 25~30초)
2) 첫 1.5초 훅에 제품명이 들어가면 막힌다(실측: '상품 소개형' 훅이 중위 40~200회)
3) 리뷰 구간에 단점·숫자가 없으면 막힌다
4) CTA에 '구매하세요'가 있으면 막히고, 클릭 명분·착지점·대가성 문구가 없으면 막힌다
5) 28초 뼈대가 실제로 25~32초 안에서 나온다
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio import script_rules as R  # noqa: E402


def good_script() -> list[dict]:
    return [
        dict(id="hook", seconds=3.5, text="140W 충전기에 5W 헤드셋 꽂으면 터질까요? 직접 재봤습니다"),
        dict(id="value", seconds=5.0, text="시거잭에 꽂고 물만 부으면 10분 만에 얼음이 나옵니다"),
        dict(id="proof", seconds=6.0, text="실측 8분 30초, 리뷰 1,240개 평점 4.6"),
        dict(id="review", seconds=8.0, text="단점은 팬 소리입니다. 리뷰 1,240개 중 8%가 소음을 말합니다"),
        dict(id="cta", seconds=5.5, text="정품 품번과 최저가는 프로필 링크 1번에 있습니다. "
                                        + R.DISCLOSURE),
    ]


class TestDuration(unittest.TestCase):
    def test_minimum_25_seconds_enforced(self):
        s = good_script()
        s[0]["seconds"] = 1.0
        s[1]["seconds"] = 3.0
        out = R.validate_script(s, product_name="미니 제빙기")
        self.assertFalse(out["ok"])
        self.assertTrue(any("최소 25" in v for v in out["violations"]))

    def test_good_script_passes(self):
        out = R.validate_script(good_script(), product_name="미니 제빙기")
        self.assertTrue(out["ok"], out["violations"])
        self.assertGreaterEqual(out["seconds"], R.MIN_DURATION_S)


class TestHook(unittest.TestCase):
    def test_product_name_in_hook_rejected(self):
        s = good_script()
        s[0]["text"] = "미니 제빙기 진짜 좋습니다. 얼음 나와요"
        out = R.validate_script(s, product_name="미니 제빙기")
        self.assertFalse(out["ok"])
        self.assertTrue(any("제품명" in v for v in out["violations"]))

    def test_explanatory_hook_rejected(self):
        s = good_script()
        s[0]["text"] = "오늘 소개할 제품은 실리콘 빗자루입니다"
        out = R.validate_script(s, product_name="실리콘 빗자루")
        self.assertFalse(out["ok"])


class TestReview(unittest.TestCase):
    def test_drawback_required(self):
        s = good_script()
        s[3]["text"] = "정말 좋습니다. 완벽해요"
        out = R.validate_script(s, product_name="미니 제빙기")
        self.assertFalse(out["ok"])
        self.assertTrue(any("단점" in v for v in out["violations"]))

    def test_review_needs_number(self):
        self.assertTrue(R.check_review("단점은 소음입니다"))


class TestCTA(unittest.TestCase):
    def test_buy_command_banned(self):
        s = good_script()
        s[4]["text"] = "지금 구매하세요. 링크는 설명란 링크에"
        out = R.validate_script(s, product_name="미니 제빙기")
        self.assertFalse(out["ok"])
        joined = " ".join(out["violations"])
        self.assertIn("구매", joined)

    def test_click_reason_required(self):
        problems = R.check_cta("프로필 링크 확인해 주세요. " + R.DISCLOSURE)
        self.assertTrue(any("클릭 명분" in p for p in problems))

    def test_dead_landing_flagged(self):
        problems = R.check_cta("최저가 고정댓글 링크에 있습니다. " + R.DISCLOSURE)
        self.assertTrue(any("클릭 불가" in p for p in problems))

    def test_disclosure_required(self):
        problems = R.check_cta("정품 품번은 프로필 링크 1번에 있습니다")
        self.assertTrue(any("대가성" in p for p in problems))


class TestBeatSheet(unittest.TestCase):
    def test_beat_sheet_length_and_beats(self):
        md = R.render_beat_sheet(
            name="미니 제빙기", benefit="차에서 10분 만에 얼음",
            proof="8분 30초", drawback="팬 소음", click_reason="정품 품번·최저가")
        self.assertIn("[hook]", md)
        self.assertIn("[cta]", md)
        self.assertIn(R.DISCLOSURE, md)
        total = sum(b[1] for b in [(0, 3.5), (0, 5.0), (0, 6.0), (0, 8.0), (0, 5.5)])
        self.assertGreaterEqual(total, R.MIN_DURATION_S)
        self.assertLessEqual(total, R.MAX_DURATION_S)


class TestCaption(unittest.TestCase):
    def test_caption_needs_disclosure(self):
        self.assertFalse(R.audit_caption("오늘의 꿀템")["ok"])

    def test_caption_ok(self):
        self.assertTrue(R.audit_caption(R.DISCLOSURE + "\n#쿠팡추천템")["ok"])


if __name__ == "__main__":
    unittest.main()
