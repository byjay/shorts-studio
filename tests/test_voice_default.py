import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio.voice import profile

class TestVoiceDefault(unittest.TestCase):
    def test_env_wins(self):
        os.environ["SHORTS_VOICE_PROFILE"] = "/custom/path"
        try:
            self.assertEqual(profile.default_profile_dir(), "/custom/path")
        finally:
            del os.environ["SHORTS_VOICE_PROFILE"]

    def test_missing_returns_empty(self):
        os.environ.pop("SHORTS_VOICE_PROFILE", None)
        res = profile.default_profile_dir()
        if res:
            self.assertTrue(os.path.isfile(os.path.join(res, "profile.json")))
        else:
            self.assertEqual(res, "")

    def test_existing_dir_detected(self):
        os.environ.pop("SHORTS_VOICE_PROFILE", None)
        res = profile.default_profile_dir()
        self.assertTrue(res == "" or os.path.isfile(os.path.join(res, "profile.json")))

if __name__ == "__main__":
    unittest.main()
