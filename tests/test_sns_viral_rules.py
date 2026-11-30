"""sns_viral_rules(전 SNS 바이럴 룰 v1) 테스트 — 네트워크 없이 전부 돈다.

지키려는 것
1) 스레드: 첫 줄 40자 초과·첫 줄 질문·본문 링크는 막힌다(실측 역효과/정책)
2) 스레드: 링크는 첫 답글로 분리되고, 만든 글이 검사를 통과한다
3) 릴스: 20초 미만·CTA 없는 캡션·대가성 누락은 막힌다
4) 블로그: 45자 초과·숫자 없음·괄호/연도 장식은 막힌다
5) 표본이 적거나(n<5) 업계 관행인 규칙은 '강제'로 표시되지 않는다(존 님 규칙: 증거 없는 강제 금지)
"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio import sns_viral_rules as V  # noqa: E402


class TestThreads(unittest.TestCase):
    def test_long_first_line_blocked(self):
        text = "자취 3년이 돈 아깝게 산 것 5가지랑 살아남은 것 5가지를 오늘 다 정리해봤습니다\n본문"
        out = V.audit_threads_post(text)
        self.assertFalse(out["ok"])
        self.assertTrue(any("TH-01" in v for v in out["violations"]))

    def test_question_first_line_blocked(self):
        out = V.audit_threads_post("자취하면서 이건 진짜 돈 주고 사길 잘했다 싶은 템이 뭐야?\n목록은 아래")
        self.assertFalse(out["ok"])
        self.assertTrue(any("TH-02" in v for v in out["violations"]))

    def test_link_in_body_blocked(self):
        out = V.audit_threads_post("창틀 테이프 대신 문풍지로 바꿨습니다\n정리 링크 https://example.com/x")
        self.assertFalse(out["ok"])
        self.assertTrue(any("TH-05" in v for v in out["violations"]))

    def test_good_post_passes_and_link_moves_to_reply(self):
        r = V.render_threads_post(
            hook="창틀 테이프 뜯다가 벽지까지 뜯겼습니다",
            body="문풍지로 바꾸고 나서는 붙였다 떼도 벽지가 안 뜯깁니다. 3개 써보고 1개만 남겼어요.",
            closing_question="다들 창틀은 뭘로 막아?",
            link="https://link.example/list",
        )
        self.assertTrue(r["audit"]["ok"], r["audit"])
        self.assertIn("https://", r["first_reply"])
        self.assertNotIn("https://", r["post"])

    def test_missing_closing_line_warns_not_blocks(self):
        out = V.audit_threads_post("나 이제 자취 안할거야")
        self.assertTrue(out["ok"])          # 차단하지 않는다(표본 적음)
        self.assertTrue(out["warnings"])


class TestReels(unittest.TestCase):
    def test_short_duration_blocked(self):
        out = V.audit_reels_duration(12)
        self.assertFalse(out["ok"])
        self.assertTrue(any("RE-01" in v for v in out["violations"]))

    def test_duration_target_warns(self):
        out = V.audit_reels_duration(36)
        self.assertTrue(out["ok"])
        self.assertEqual(out["warnings"], [])

    def test_caption_without_cta_blocked(self):
        out = V.audit_reels_caption("자취 5년 차가 고른 살림템 3가지")
        self.assertFalse(out["ok"])
        self.assertTrue(any("RE-03" in v for v in out["violations"]))

    def test_affiliate_needs_disclosure(self):
        out = V.audit_reels_caption("자취 살림템 3가지, 아무 댓글 남겨주세요", affiliate=True)
        self.assertFalse(out["ok"])
        self.assertTrue(any("RE-05" in v for v in out["violations"]))

    def test_render_reels_script(self):
        r = V.render_reels_script("자취 7년이 뽑은 살림템", ["문풍지", "하수구 트랩", "필터 샤워기"],
                                  "정리본은 댓글에 남겨주세요")
        self.assertTrue(r["caption_audit"]["ok"], r["caption_audit"])
        self.assertIn("3. 필터 샤워기", r["caption"])

    def test_item_count_guard(self):
        with self.assertRaises(ValueError):
            V.render_reels_script("훅", ["하나", "둘"], "댓글 주세요")


class TestBlog(unittest.TestCase):
    def test_too_long_title_blocked(self):
        out = V.audit_blog_title("자취 시작할 때 사야 하는 다이소 꿀템 9가지 품번까지 전부 총정리해서 알려드립니다 진짜")
        self.assertFalse(out["ok"])
        self.assertTrue(any("BL-01" in v for v in out["violations"]))

    def test_title_without_number_blocked(self):
        out = V.audit_blog_title("자취 시작할 때 사야 하는 다이소 꿀템 정리")
        self.assertFalse(out["ok"])
        self.assertTrue(any("BL-02" in v for v in out["violations"]))

    def test_bracket_and_year_blocked(self):
        out = V.audit_blog_title("[2026] 자취 꿀템 5가지 추천 총정리")
        self.assertFalse(out["ok"])
        joined = " ".join(out["violations"])
        self.assertIn("BL-04", joined)
        self.assertIn("연도", joined)

    def test_render_title_passes(self):
        t = V.render_blog_title("자취 방 수납", 5, "추천")
        self.assertTrue(V.audit_blog_title(t)["ok"], (t, V.audit_blog_title(t)))
        self.assertLessEqual(len(t), V.BLOG_TITLE_MAX)

    def test_render_title_rejects_bad_count(self):
        with self.assertRaises(ValueError):
            V.render_blog_title("자취 수납", 99)


class TestEvidenceGrades(unittest.TestCase):
    def test_weak_rules_are_not_enforced(self):
        weak = [r for r in V.RULES if r.grade in (V.GRADE_WEAK, V.GRADE_INDUSTRY)]
        self.assertTrue(weak)
        for r in weak:
            self.assertFalse(r.enforced, f"{r.id} 표본 부족/업계 관행인데 강제로 표시됨")

    def test_measured_rules_have_n_and_evidence(self):
        for r in V.RULES:
            if r.grade == V.GRADE_MEASURED and r.enforced:
                self.assertGreater(r.n, 0, f"{r.id} 실측인데 표본 수 없음")
                self.assertTrue(r.evidence, f"{r.id} 실측인데 근거 문장 없음")

    def test_every_rule_has_unique_id(self):
        ids = [r.id for r in V.RULES]
        self.assertEqual(len(ids), len(set(ids)))

    def test_collected_total(self):
        self.assertGreaterEqual(V.COLLECTED["total"], 100)
        self.assertEqual(V.COLLECTED["total"],
                         V.COLLECTED["naver_blog"] + V.COLLECTED["threads"]
                         + V.COLLECTED["instagram_reel"] + V.COLLECTED["youtube"])

    def test_dispatcher(self):
        self.assertFalse(V.audit("threads", text="")["ok"])
        with self.assertRaises(ValueError):
            V.audit("tiktok", text="x")

    def test_rules_table_lists_all(self):
        table = V.rules_table()
        for r in V.RULES:
            self.assertIn(r.id, table)


if __name__ == "__main__":
    unittest.main()
