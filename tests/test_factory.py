"""공장·3층 엔진 테스트 — 브라우저·네트워크 없이 규칙만 검사한다."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import factory_auto as F  # noqa: E402
from studio import tiers  # noqa: E402


class RepairBeatsTest(unittest.TestCase):
    def product(self):
        return dict(name="대박세제 식기세척기용 중성세제, 18.75L", category_name="생활용품",
                    price_krw=23230)

    def test_hook_with_product_name_is_replaced(self):
        beats = [dict(id="hook", seconds=3.5, text="대박세제 중성세제 23,230원이면 싸다"),
                 dict(id="value", seconds=5, text="가치"),
                 dict(id="proof", seconds=6.5, text="근거"),
                 dict(id="review", seconds=9, text="아쉬운 점 1가지: 무겁다"),
                 dict(id="cta", seconds=4, text="프로필 링크 1번")]
        fixed = F.repair_beats(beats, self.product())
        self.assertEqual(fixed[0]["text"], F.NEUTRAL_HOOK)

    def test_review_pushed_after_15_seconds_and_disclosure_added(self):
        beats = [dict(id="hook", seconds=3.5, text="진짜 쓸 만할까"),
                 dict(id="value", seconds=5, text="가치"),
                 dict(id="proof", seconds=3.0, text="근거"),
                 dict(id="review", seconds=9, text="아쉬운 점 1가지: 무겁다"),
                 dict(id="cta", seconds=4, text="프로필 링크 1번")]
        fixed = F.repair_beats(beats, self.product())
        start = sum(b["seconds"] for b in fixed[:3])
        self.assertGreaterEqual(start, 15.0)
        review = next(b for b in fixed if b["id"] == "review")["text"]
        self.assertTrue(any(cue in review for cue in ("단점", "아쉬", "한계", "불편")))
        self.assertTrue(any(ch.isdigit() for ch in review))
        self.assertIn("파트너스", fixed[-1]["text"])
        self.assertTrue(any(cue in fixed[-1]["text"] for cue in ("가격", "품번", "최저가")))


class TiersTest(unittest.TestCase):
    def test_status_has_three_layers(self):
        s = tiers.status()
        self.assertEqual(set(s) >= {"primary", "verify", "bulk"}, True)
        self.assertEqual(s["primary"]["role"], "기본 생성·개발·핵심 처리")
        self.assertEqual(s["verify"]["role"], "온라인 검증")
        self.assertEqual(s["bulk"]["role"], "보조·대량 연동")

    def test_generate_falls_back_in_order(self):
        calls = []
        old_configured, old_web, old_flash = tiers.ultra.configured, tiers._web, tiers._flash
        old_claude = tiers._claude
        tiers.ultra.configured = lambda: True
        tiers._claude = lambda prompt, max_tokens: (calls.append("primary"), dict(ok=False, text="", tier="primary", engine="claude", code="x"))[1]
        tiers._web = lambda prompt, timeout=180, want_json=True: (calls.append("verify"), dict(ok=False, text="", tier="verify", engine="gemini_web", code="x"))[1]
        tiers._flash = lambda prompt, json_mode=True, timeout=120: (calls.append("bulk"), dict(ok=True, text="ok", tier="bulk", engine="flash_api", code=""))[1]
        try:
            res = tiers.generate("p")
        finally:
            tiers.ultra.configured = old_configured
            tiers._web = old_web
            tiers._flash = old_flash
            tiers._claude = old_claude
        self.assertEqual(calls, ["primary", "verify", "bulk"])
        self.assertEqual(res["tier"], "bulk")

    def test_verify_prefers_web(self):
        old_web = tiers._web
        tiers._web = lambda prompt, timeout=180: dict(ok=True, text="v", tier="verify", engine="gemini_web", code="")
        try:
            self.assertEqual(tiers.verify("p")["tier"], "verify")
        finally:
            tiers._web = old_web


class FactoryQueueTest(unittest.TestCase):
    def test_queue_dedupes_by_id(self):
        old = F.STATE
        F.STATE = Path(tempfile.mkdtemp())
        try:
            row = dict(id="ep-1", video="", qa_passed=True, script_source="primary:claude",
                       voice_engine="EdgeEngine", photo_source="none", bgm="bed")
            F.queue_local([row])
            F.queue_local([{**row, "video": "/new.mp4"}])
            data = json.loads((F.STATE / "queue.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data["items"]), 1)
            self.assertEqual(data["items"][0]["video"], "/new.mp4")
        finally:
            F.STATE = old


class EpisodeTest(unittest.TestCase):
    def test_episode_uses_photo_and_audio(self):
        item = dict(item_id="i", name="세제", category="생활용품", price_krw=1000,
                    link=dict(slug="cp-x", short_url="https://go.codeb.app/cp-x"),
                    blog=dict(title="t"),
                    threads=dict(text="쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."),
                    script=dict(beats=[dict(id="hook", seconds=3.5, text="훅"),
                                       dict(id="cta", seconds=4, text="CTA")]))
        ep = F.episode_for(item, None, [dict(index=0, audio="/tmp/a.wav")], Path(tempfile.mkdtemp()))
        self.assertEqual(ep["scenes"][0]["audio"], "/tmp/a.wav")
        self.assertEqual(ep["scenes"][1]["audio"], "")
        self.assertTrue(Path(ep["scenes"][0]["asset"]).exists())


if __name__ == "__main__":
    unittest.main()
