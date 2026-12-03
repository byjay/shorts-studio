# tests/test_engine_select.py
import unittest
from unittest.mock import patch
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from studio import engine_select


class TestEngineSelect(unittest.TestCase):

    def test_status_shape(self):
        status = engine_select.hq_status()
        self.assertIn("available", status)
        self.assertIn("reasons", status)
        self.assertIn("checks", status)
        self.assertIsInstance(status["available"], bool)
        self.assertIsInstance(status["reasons"], list)
        self.assertIsInstance(status["checks"], dict)

    def test_select_pil_forced(self):
        engine, reason = engine_select.select("pil")
        self.assertEqual(engine, engine_select.PIL_ENGINE)
        self.assertEqual(reason, "")

    @patch("studio.engine_select.hq_status")
    def test_select_auto_falls_back_when_hq_missing(self, mock_status):
        mock_status.return_value = {
            "available": False,
            "reasons": ["x"],
            "checks": {"playwright": False}
        }
        engine, reason = engine_select.select("auto")
        self.assertEqual(engine, engine_select.PIL_ENGINE)
        self.assertEqual(reason, "x")

    @patch("studio.engine_select.hq_status")
    def test_select_hq_forced_unavailable(self, mock_status):
        mock_status.return_value = {
            "available": False,
            "reasons": ["playwright 미설치"],
            "checks": {"playwright": False}
        }
        engine, reason = engine_select.select("hq")
        self.assertEqual(engine, engine_select.PIL_ENGINE)
        self.assertIn("playwright 미설치", reason)

    def test_render_hq_requires_show(self):
        with self.assertRaises((FileNotFoundError, RuntimeError)):
            engine_select.render_hq(
                show_json="non_existent_show.json",
                audio_wav="dummy.wav",
                out_mp4="dummy.mp4"
            )


if __name__ == "__main__":
    unittest.main()
