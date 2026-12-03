"""통화 유래 클린 목소리 — 정리 체인·기본 프로필 우선순위 (2026-12-03)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio.voice import preprocess, profile


class TestCleanChain(unittest.TestCase):
    def test_chain_has_noise_and_breath_gate(self):
        af = preprocess.clean_speech_af(-16.0)
        self.assertIn("highpass=f=100", af)
        self.assertIn("afftdn", af)
        self.assertIn("nf=-28", af)
        self.assertIn("agate", af)
        self.assertIn("loudnorm=I=-16.0", af)

    def test_chain_without_loudnorm(self):
        af = preprocess.clean_speech_af(None)
        self.assertNotIn("loudnorm", af)
        self.assertIn("agate", af)

    def test_can_disable_gate(self):
        af = preprocess.clean_speech_af(-16.0, gate=False, denoise=False)
        self.assertNotIn("agate", af)
        self.assertNotIn("afftdn", af)


class TestProfilePriority(unittest.TestCase):
    def test_clean_profile_preferred(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        clean = os.path.join(root, "voices", "bong_clean", "profile.json")
        env = os.environ.pop("SHORTS_VOICE_PROFILE", None)
        try:
            res = profile.default_profile_dir()
            if os.path.isfile(clean):
                self.assertEqual(os.path.basename(res), "bong_clean")
            else:
                self.assertTrue(res == "" or os.path.isfile(os.path.join(res, "profile.json")))
        finally:
            if env is not None:
                os.environ["SHORTS_VOICE_PROFILE"] = env


if __name__ == "__main__":
    unittest.main()
