"""4단 대본 엔진 테스트 — 프롬프트·파싱·교정·화면 재료(네트워크 없음)."""
from __future__ import annotations

import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio import product_intel as PI  # noqa: E402
from studio import script_engine as SE  # noqa: E402
from studio import script_rules as R  # noqa: E402


def product():
    return dict(id="9663157579", name="클린드롭 딥 클린 초고농축 캡슐세제, 1개, 150개입",
                category_name="생활", price_krw=7400, discount_pct=81, keyword="캡슐세제",
                selling_point="81% 할인")


class PromptTest(unittest.TestCase):
    def test_prompt_has_four_stages_and_honesty_rule(self):
        intel = PI.plan(product(), use_llm=False)
        p = SE.prompt_for(product(), intel)
        for stage in ("hook 0~5초", "pros 5~14초", "pick 14~22초", "cta 22~28초"):
            self.assertIn(stage, p)
        self.assertIn("리뷰 원문을 받지 않았다", p)      # info 기반이면 허위 리뷰 금지
        self.assertIn(R.DISCLOSURE, p)

    def test_review_basis_changes_the_rule(self):
        intel = dict(PI.plan(product(), use_llm=False), review_basis="reviews")
        p = SE.prompt_for(product(), intel)
        self.assertIn("리뷰 원문을 받았으므로", p)


class ParseTest(unittest.TestCase):
    def test_parses_stages_json(self):
        text = json.dumps({"stages": [
            dict(id="hook", seconds=5, text="훅", headline="헤드", emphasis=["가성비"]),
            dict(id="pros", seconds=9, text="강점"), dict(id="pick", seconds=8, text="타깃"),
            dict(id="cta", seconds=6, text="링크")]}, ensure_ascii=False)
        beats = SE.parse(text)
        self.assertEqual([b["id"] for b in beats], ["hook", "pros", "pick", "cta"])
        self.assertEqual(beats[0]["headline"], "헤드")

    def test_parses_legacy_beats_and_maps_ids(self):
        text = json.dumps({"beats": [dict(id="hook", seconds=5, text="훅"),
                                     dict(id="value", text="가치"),
                                     dict(id="review", text="리뷰"), dict(id="cta", text="링크")]},
                          ensure_ascii=False)
        self.assertEqual([b["id"] for b in SE.parse(text)], ["hook", "pros", "pick", "cta"])

    def test_garbage_returns_empty(self):
        self.assertEqual(SE.parse("not json"), [])


class RepairTest(unittest.TestCase):
    def setUp(self):
        self.prod = product()
        self.intel = PI.plan(self.prod, use_llm=False)

    def test_template_repairs_to_passing_script(self):
        beats = SE.repair(SE.template(self.prod, self.intel), self.prod, self.intel)
        out = R.validate_script(beats, product_name=self.prod["name"], intel=self.intel)
        self.assertTrue(out["ok"], out["violations"])
        self.assertTrue(25 <= out["seconds"] <= 32)

    def test_broken_beats_are_fixed_not_rewritten(self):
        beats = [dict(id="hook", seconds=1.0, text="좋아요"),
                 dict(id="pros", seconds=2.0, text="좋아요"),
                 dict(id="pick", seconds=2.0, text="좋아요"),
                 dict(id="cta", seconds=2.0, text="링크")]
        fixed = SE.repair(beats, self.prod, self.intel)
        self.assertIn("캡슐세제", fixed[0]["text"])
        self.assertTrue(any(c in fixed[2]["text"] for c in R.DRAWBACK_CUES))
        self.assertIn("무조건", fixed[2]["text"])
        self.assertIn("파트너스", fixed[3]["text"])
        self.assertGreaterEqual(sum(b["seconds"] for b in fixed), 25.0)

    def test_arrow_is_spoken_not_drawn(self):
        beats = SE.template(self.prod, self.intel)
        beats[1]["text"] = "한 개씩 사던 습관 → 두 개 묶음"
        fixed = SE.repair(beats, self.prod, self.intel)
        self.assertNotIn("→", fixed[1]["text"])
        self.assertIn("이제는", fixed[1]["text"])

    def test_duplicate_drawback_is_not_repeated(self):
        beats = SE.template(self.prod, self.intel)
        bad = str(self.intel["drawback"]).replace("아쉬운 점은 ", "")
        beats[2]["text"] = f"솔직히 {bad}"
        fixed = SE.repair(beats, self.prod, self.intel)
        self.assertEqual(fixed[2]["text"].count(bad[:12]), 1, fixed[2]["text"])


class ScreenMaterialTest(unittest.TestCase):
    def setUp(self):
        self.prod = product()
        self.intel = PI.plan(self.prod, use_llm=False)
        self.beats = SE.repair(SE.template(self.prod, self.intel), self.prod, self.intel)

    def test_timeline_has_four_rows_with_screen_material(self):
        rows = SE.timeline(self.beats, self.prod, self.intel)
        self.assertEqual([r["stage"] for r in rows], ["hook", "pros", "pick", "cta"])
        self.assertEqual(rows[0]["at"], 0.0)
        self.assertEqual(rows[-1]["end"], 28.0)
        self.assertTrue(all(r["headline"] for r in rows))
        self.assertTrue(any(r["popup"] for r in rows), rows)

    def test_headline_uses_review_language(self):
        h = SE.headline_for("pros", self.intel)
        self.assertTrue(h)
        self.assertLessEqual(len(h), 16)

    def test_emphasis_only_uses_words_in_text(self):
        rows = SE.timeline(self.beats, self.prod, self.intel)
        for r in rows:
            for w in r["emphasis"]:
                core = w.replace(" ", "")[:2]
                self.assertIn(core, r["text"].replace(" ", ""), (r["stage"], w))

    def test_popup_uses_db_numbers_only(self):
        self.assertEqual(SE.popup_for("hook", self.prod, self.intel), "")
        pop = SE.popup_for("pros", self.prod, self.intel)
        self.assertTrue(pop)
        # 2026-12-03 동종 비교(카탈로그 실측)가 있으면 그 문장이 팝업이다.
        # 어느 쪽이든 팝업의 숫자는 intel/상품 DB 값이어야 한다(지어낸 수치 금지).
        pool = (json.dumps(self.intel, ensure_ascii=False)
                + json.dumps(self.prod, ensure_ascii=False)).replace(",", "")
        for token in re.findall(r"\d[\d,]*", pop):
            self.assertIn(token.replace(",", ""), pool, pop)
        cmp_line = (self.intel.get("peer_compare") or {}).get("short_line") or ""
        if cmp_line:
            self.assertEqual(pop, cmp_line[:24])
        else:
            self.assertTrue(str(self.prod["price_krw"]) in pop.replace(",", "")
                            or str(self.prod["discount_pct"]) in pop)


if __name__ == "__main__":
    unittest.main()


class CutBoundaryTest(unittest.TestCase):
    """길이 제한 컷이 단어·문장을 망가뜨리지 않는다 — 2026-12-01 검수."""

    def test_short_name_is_untouched(self):
        from studio import script_engine as SE
        self.assertEqual(SE._cut("탐사 실속형 배변패드, 100개입, 1개", 22),
                         "탐사 실속형 배변패드, 100개입, 1개")

    def test_comma_boundary_is_preferred_without_ellipsis(self):
        from studio import script_engine as SE
        out = SE._cut("가나다라마바사, 아자차카타파하, 1개", 18)
        self.assertNotIn("…", out)
        self.assertTrue("가나다라마바사" in out, out)

    def test_ellipsis_never_precedes_a_period(self):
        from studio import script_engine as SE
        out = SE._cut("OYEAH 다용도 핸디형 4 in 1 무선 진공청소기, 화이트", 22)
        self.assertNotIn("….", out)
