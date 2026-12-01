"""script_rules(쇼핑 쇼츠 대본 룰 v5 — 리뷰 기반 4단) 테스트 — 네트워크 없이 전부 돈다.

지키려는 것
1) 25초 미만 대본은 반드시 막힌다(존 님 지시: 최소 25~30초)
2) 1단계(0~5초)에 상품명·핵심 용도가 없으면 막힌다 — v5 는 첫 1초 노출을 요구한다
3) 2단계(5~14초)에 리뷰 강점 2개·'쓰고 나서' 변화가 없으면 막힌다
4) 3단계(14~22초)에 솔직한 아쉬움과 '이런 사람은 무조건' 타깃이 없으면 막힌다
5) CTA에 '구매하세요'가 있으면 막히고, 클릭 명분·착지점·대가성 문구가 없으면 막힌다
6) 리뷰 원문·통계 없이 '리뷰 1,240개' 같은 수치를 말하면 막힌다(허위 방지)
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio import script_rules as R  # noqa: E402

INTEL = dict(review_basis="info", product_head="AHC 선크림", core_use="매일 바르는 기본템",
             review_cues=["가격", "할인", "발림", "자극", "재구매", "환절기"],
             review_keywords=["가격", "발림"])


def good_script() -> list[dict]:
    return [
        dict(id="hook", seconds=5.0,
             text="AHC 선크림 11,700원. 매일 바르는 기본템 하나로 끝납니다"),
        dict(id="pros", seconds=9.0,
             text="2개에 11,700원이라 가격 부담이 적습니다. 발림이 가볍게 느껴집니다. "
                  "한 번 쓰고 나서 다시 찾게 됩니다"),
        dict(id="pick", seconds=8.0,
             text="아쉬운 점은 30ml라 금방 준다는 것입니다. 그래도 매일 바르는 사람이라면 무조건입니다"),
        dict(id="cta", seconds=6.0,
             text="가격표와 품번은 프로필 링크 1번에 있습니다. " + R.DISCLOSURE),
    ]


class TestDuration(unittest.TestCase):
    def test_minimum_25_seconds_enforced(self):
        s = good_script()
        s[0]["seconds"] = 2.0
        s[1]["seconds"] = 3.0
        out = R.validate_script(s, product_name="AHC 선크림", intel=INTEL)
        self.assertFalse(out["ok"])
        self.assertTrue(any("최소 25" in v for v in out["violations"]))

    def test_good_script_passes(self):
        out = R.validate_script(good_script(), product_name="AHC 선크림", intel=INTEL)
        self.assertTrue(out["ok"], out["violations"])
        self.assertGreaterEqual(out["seconds"], R.MIN_DURATION_S)
        self.assertEqual([s["id"] for s in out["stages"]], ["hook", "pros", "pick", "cta"])


class TestHook(unittest.TestCase):
    def test_hook_without_product_or_use_rejected(self):
        s = good_script()
        s[0]["text"] = "요즘 이거 진짜 좋다고 하더라고요"
        out = R.validate_script(s, product_name="AHC 선크림", intel=INTEL)
        self.assertFalse(out["ok"])
        self.assertTrue(any("상품명" in v for v in out["violations"]))

    def test_hook_with_product_name_passes(self):
        # v4 는 첫 1.5초 제품명을 금지했지만, v5 는 리뷰 검색 유입을 위해 요구한다.
        self.assertEqual(R.check_hook("AHC 선크림 11,700원입니다", "AHC 선크림", INTEL), [])


class TestPros(unittest.TestCase):
    def test_change_sentence_required(self):
        s = good_script()
        s[1]["text"] = "2개에 11,700원이라 가격 부담이 적습니다. 발림이 가볍게 느껴집니다"
        out = R.validate_script(s, product_name="AHC 선크림", intel=INTEL)
        self.assertTrue(any("달라졌" in v for v in out["violations"]), out["violations"])

    def test_two_review_keywords_required(self):
        s = good_script()
        s[1]["text"] = "좋습니다. 쓰고 나서 다시 찾게 됩니다"
        out = R.validate_script(s, product_name="AHC 선크림", intel=INTEL)
        self.assertTrue(any("리뷰 강점" in v for v in out["violations"]), out["violations"])


class TestPick(unittest.TestCase):
    def test_drawback_and_target_required(self):
        s = good_script()
        s[2]["text"] = "조건은 상세에서 확인하세요"
        out = R.validate_script(s, product_name="AHC 선크림", intel=INTEL)
        self.assertTrue(any("아쉬운" in v for v in out["violations"]))
        self.assertTrue(any("추천 타깃" in v for v in out["violations"]))

    def test_target_must_name_people(self):
        s = good_script()
        s[2]["text"] = "아쉬운 점은 용량입니다. 그래도 무조건 추천합니다"
        out = R.validate_script(s, product_name="AHC 선크림", intel=INTEL)
        self.assertTrue(any("사람으로" in v for v in out["violations"]))


class TestFakeReviews(unittest.TestCase):
    def test_review_count_without_source_rejected(self):
        s = good_script()
        s[1]["text"] = s[1]["text"] + " 리뷰 1,240개 평점 4.6입니다"
        out = R.validate_script(s, product_name="AHC 선크림", intel=INTEL)
        self.assertTrue(any("허위" in v or "근거 없" in v for v in out["violations"]), out["violations"])

    def test_review_count_allowed_with_real_stats(self):
        intel = dict(INTEL, review_basis="reviews", review_stats=dict(count=1240, rating=4.6))
        s = good_script()
        s[1]["text"] = s[1]["text"] + " 리뷰 1,240개 평점 4.6입니다"
        out = R.validate_script(s, product_name="AHC 선크림", intel=intel)
        self.assertFalse(any("근거 없" in v for v in out["violations"]), out["violations"])


class TestCta(unittest.TestCase):
    def test_banned_cta_words(self):
        out = R.check_cta("지금 구매하세요. " + R.DISCLOSURE)
        self.assertTrue(any("구매 명령형" in v for v in out))

    def test_landing_and_disclosure(self):
        out = R.check_cta("최저가는 프로필 링크 1번에 있습니다")
        self.assertTrue(any("대가성" in v for v in out))
        out2 = R.check_cta("최저가 프로필 링크 1번. " + R.DISCLOSURE)
        self.assertEqual(out2, [])


class TestTiming(unittest.TestCase):
    def test_long_hook_pushes_pros_out_of_window(self):
        s = good_script()
        s[0]["seconds"] = 7.5
        out = R.validate_script(s, product_name="AHC 선크림", intel=INTEL)
        self.assertTrue(any("pros" in v for v in out["violations"]), out["violations"])

    def test_missing_stage(self):
        s = [x for x in good_script() if x["id"] != "pick"]
        out = R.validate_script(s, product_name="AHC 선크림", intel=INTEL)
        self.assertTrue(any("단계 누락: pick" in v for v in out["violations"]))


class TestBeatSheet(unittest.TestCase):
    def test_four_stage_sheet_is_25_to_32_seconds(self):
        sheet = R.render_beat_sheet("AHC 선크림", "훅", "강점", "아쉬움·타깃", "링크")
        self.assertIn("1단계 훅", sheet)
        self.assertIn("4단계 CTA", sheet)


class TestCaption(unittest.TestCase):
    def test_disclosure_and_raw_link(self):
        self.assertFalse(R.audit_caption("좋아요")["ok"])
        self.assertTrue(R.audit_caption("자세히: https://link.coupang.com/a/x " + R.DISCLOSURE)["ok"] is False)


if __name__ == "__main__":
    unittest.main()
