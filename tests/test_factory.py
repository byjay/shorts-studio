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
                    price_krw=23230, keyword="세제")

    def test_hook_without_product_or_use_gets_one(self):
        beats = [dict(id="hook", seconds=3.5, text="진짜 쓸 만할까"),
                 dict(id="pros", seconds=5, text="가치"),
                 dict(id="pick", seconds=9, text="아쉬운 점: 무겁다"),
                 dict(id="cta", seconds=4, text="프로필 링크 1번")]
        fixed = F.repair_beats(beats, self.product())
        self.assertTrue("대박세제" in fixed[0]["text"] or "세제" in fixed[0]["text"],
                        fixed[0]["text"])

    def test_v4_beats_become_four_stages_with_disclosure(self):
        beats = [dict(id="hook", seconds=3.5, text="진짜 쓸 만할까"),
                 dict(id="value", seconds=5, text="가치"),
                 dict(id="proof", seconds=3.0, text="근거"),
                 dict(id="review", seconds=9, text="아쉬운 점 1가지: 무겁다"),
                 dict(id="cta", seconds=4, text="프로필 링크 1번")]
        fixed = F.repair_beats(beats, self.product())
        self.assertEqual([b["id"] for b in fixed], ["hook", "pros", "pick", "cta"])
        total = sum(b["seconds"] for b in fixed)
        self.assertGreaterEqual(total, 25.0)
        self.assertIn("아쉬", fixed[2]["text"])
        self.assertIn("무조건", fixed[2]["text"])
        self.assertIn("파트너스", fixed[3]["text"])
        self.assertGreaterEqual(fixed[2]["seconds"], 6.0)
        self.assertTrue(any(cue in fixed[-1]["text"] for cue in ("가격", "품번", "최저가")))
        self.assertTrue(fixed[1]["text"] and fixed[2]["headline"] and fixed[3]["headline"])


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
                    script=dict(beats=[dict(id="hook", seconds=5.0, text="훅"),
                                       dict(id="cta", seconds=6.0, text="CTA")]))
        ep = F.episode_for(item, None, [dict(index=0, audio="/tmp/a.wav")], Path(tempfile.mkdtemp()))
        self.assertEqual(ep["scenes"][0]["audio"], "/tmp/a.wav")
        self.assertEqual(ep["scenes"][1]["audio"], "")
        self.assertTrue(Path(ep["scenes"][0]["asset"]).exists())


if __name__ == "__main__":
    unittest.main()


class SilentVoiceTest(unittest.TestCase):
    """내레이션이 없는 편에서 믹서가 죽지 않는다 — 2026-12-01 CI IndexError 재발 방지."""

    def test_duck_survives_without_narration(self):
        import numpy as np

        from studio import audio_bed as B

        bed = np.ones(B.SR, dtype=np.float32) * 0.2
        voice = np.zeros(B.SR, dtype=np.float32)
        out = B.duck(bed, voice, amount=0.5)
        self.assertEqual(out.shape, bed.shape)
        self.assertTrue(np.allclose(out, bed))


class PrepNarrationTest(unittest.TestCase):
    """프로필 없는 환경에서도 내레이션은 **렌더 전에** 만들어진다(구간 병렬의 전제)."""

    def test_narration_is_written_before_render(self):
        import wave
        from unittest import mock

        beats = [dict(id="hook", text="첫 문장"), dict(id="pros", text="둘째 문장")]

        def fake_synth(text, wdir, idx):
            os.makedirs(wdir, exist_ok=True)
            p = os.path.join(wdir, f"v{idx:02d}.wav")
            with wave.open(p, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(24000)
                w.writeframes(b"\x00\x10" * 2400)

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("studio.pipeline.synth", side_effect=fake_synth):
            rows, engine = F._synth_narration(beats, Path(tmp) / "voice")
            self.assertEqual([r["index"] for r in rows], [0, 1])
            self.assertTrue(all(os.path.exists(r["audio"]) for r in rows))
            self.assertTrue(engine.startswith("edge"), engine)


class DisclosureDedupTest(unittest.TestCase):
    def test_cta_line_drops_disclosure_sentence(self):
        disc = "쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
        cleaned = F._without_disclosure(f"가격표와 품번은 프로필 링크 1번에 정리해 뒀어요. {disc}", disc)
        self.assertEqual(cleaned, "가격표와 품번은 프로필 링크 1번에 정리해 뒀어요.")
        self.assertEqual(F._without_disclosure(disc, disc), "")


class ProductMergeTest(unittest.TestCase):
    """상품 DB 병합 — 있는 가격·링크를 빈 값으로 지우지 않는다(2026-12-03 실측 사고)."""

    def test_manual_price_and_affiliate_survive_zero_price_row(self):
        base = dict(id="7869821820", name="보조배터리", price_krw=8420,
                    affiliate_url="https://link.coupang.com/a/x", image_url="")
        extra = dict(id="7869821820", price_krw=0, affiliate_url="", image_url="https://cdn/x.jpg")
        out = F._merge_product(base, extra)
        self.assertEqual(out["price_krw"], 8420)
        self.assertTrue(out["affiliate_url"].startswith("https://link.coupang.com"))
        self.assertEqual(out["image_url"], "https://cdn/x.jpg")

    def test_worker_catalog_fills_missing_fields_only(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "catalog_sync", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                         "tools", "catalog_sync.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore
        old = dict(id="1", name="이름", price_krw=None, image_url="https://cdn/a.jpg")
        new = dict(id="1", name="", price_krw=15190, image_url="", source="d1")
        out = mod.merge_row(old, new)
        self.assertEqual(out["name"], "이름")
        self.assertEqual(out["price_krw"], 15190)
        self.assertEqual(out["image_url"], "https://cdn/a.jpg")
        self.assertIn("d1", out["sources"])
