"""통화 유래 목소리 — 정리 체인·기본 프로필 우선순위.

2026-12-04 실측으로 체인 기대값을 바꿨다(먹먹함 원인).
  · 합성음 2-4 kHz 에너지: 예전 체인(afftdn nf=-28 + agate) 4.00% → 0.02%
  · f99: 3.9 kHz → 1.3 kHz
  그래서 게이트·디노이즈는 기본 OFF, 저역 80 Hz 하이패스 + 3 kHz 명료도 보정만 건다.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio.voice import preprocess, profile


class TestCleanChain(unittest.TestCase):
    def test_chain_keeps_presence_band(self):
        af = preprocess.clean_speech_af(-16.0)
        self.assertIn("highpass=f=80", af)
        self.assertIn("f=3000", af)
        self.assertIn("loudnorm=I=-16.0", af)
        # 먹먹함의 원인이었던 기본 게이트/디노이즈는 꺼져 있어야 한다
        self.assertNotIn("afftdn", af)
        self.assertNotIn("agate", af)
        self.assertNotIn("nf=-28", af)

    def test_chain_without_loudnorm(self):
        af = preprocess.clean_speech_af(None)
        self.assertNotIn("loudnorm", af)
        self.assertIn("highpass", af)

    def test_denoise_is_opt_in_with_safe_floor(self):
        af = preprocess.clean_speech_af(-16.0, denoise=True, gate=True)
        self.assertIn("afftdn", af)
        self.assertIn("nf=-50", af)          # 말소리 고역을 지우던 -28 이 아니다
        self.assertIn("agate", af)


class TestProfilePriority(unittest.TestCase):
    def test_wideband_profile_preferred(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        wide = os.path.join(root, "voices", "bong_clean2", "profile.json")
        env = os.environ.pop("SHORTS_VOICE_PROFILE", None)
        try:
            res = profile.default_profile_dir()
            if os.path.isfile(wide):
                self.assertEqual(os.path.basename(res), "bong_clean2")
            else:
                self.assertTrue(res == "" or os.path.isfile(os.path.join(res, "profile.json")))
        finally:
            if env is not None:
                os.environ["SHORTS_VOICE_PROFILE"] = env

    def test_profile_loads_with_ref_text(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p = os.path.join(root, "voices", "bong_clean2")
        if not os.path.isdir(p):
            self.skipTest("bong_clean2 프로필 없음")
        prof = profile.VoiceProfile.load(p)
        ref = prof.ref_for("explain")
        self.assertGreater(ref.duration_s, 3.0)
        self.assertGreater(len(ref.text), 5)
        self.assertTrue(os.path.isfile(prof.abs(ref.wav)))


if __name__ == "__main__":
    unittest.main()
