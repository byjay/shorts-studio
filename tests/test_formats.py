"""포맷(9:16/16:9) 전환과 fastrender 실물 렌더 — 3초 클립으로 회귀를 잡는다."""
import json
import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from studio import formats, motion, aerial  # noqa: E402


class TestFormats(unittest.TestCase):
    def tearDown(self):
        formats.restore()

    def test_aliases(self):
        self.assertEqual(formats.get("long")["w"], 1920)
        self.assertEqual(formats.get("16:9")["name"], "long")
        self.assertEqual(formats.get(None)["name"], "shorts")
        with self.assertRaises(ValueError):
            formats.get("nope")

    def test_apply_mutates_and_restores(self):
        formats.apply("long")
        self.assertEqual((motion.W, motion.H), (1920, 1080))
        self.assertEqual((aerial.W, aerial.H), (1920, 1080))
        self.assertTrue(motion.SAFE_BOTTOM < 1080)
        formats.restore()

    def test_qa_target_long(self):
        t = formats.qa_target("long")
        self.assertEqual((t["width"], t["height"]), (1920, 1080))
        self.assertEqual(t["duration_max"], 300.0)
        self.assertEqual(t["fps_min"], 23.5)

    def test_clamp_duration(self):
        self.assertEqual(formats.clamp_duration("long", 999), 300.0)
        self.assertEqual(formats.clamp_duration("shorts", 3), 15.0)


class TestFastRender(unittest.TestCase):
    def test_title_clip_renders(self):
        from studio import fastrender

        out_dir = os.path.join("state", "test_fastrender")
        os.makedirs(out_dir, exist_ok=True)
        ep = {"id": "unit", "title": "단위", "format": "long", "bpm": 90, "max_duration_s": 60,
              "scenes": [{"kind": "title", "line": "짧은 시험", "onscreen": "시험", "kicker": "테스트",
                          "min_s": 1.0}]}
        try:
            r = fastrender.render_episode(ep, os.path.join(out_dir, "t.mp4"), work_dir=out_dir)
            self.assertTrue(os.path.exists(r["out"]))
            self.assertGreater(os.path.getsize(r["out"]), 10_000)
            self.assertGreaterEqual(r["frames"], 1)
            from studio import qa
            info = qa.probe(r["out"])
            self.assertEqual((info["width"], info["height"]), (1920, 1080))
            self.assertAlmostEqual(info["fps"], 24.0, delta=0.5)
        finally:
            shutil.rmtree(out_dir, ignore_errors=True)

    def test_split_source(self):
        from studio import fastrender

        class _Src:
            def __init__(self, v):
                self.v = v

            def frame_np(self, p):
                import numpy as np
                return np.full((100, 100, 3), self.v, dtype=np.uint8)

        s = fastrender._SplitSource(_Src(10), _Src(200), (100, 200))
        f = s.frame_np(0.5)
        self.assertEqual(f.shape, (200, 100, 3))
        self.assertEqual(int(f[10, 10, 0]), 10)
        self.assertEqual(int(f[150, 10, 0]), 200)


if __name__ == "__main__":
    unittest.main()
