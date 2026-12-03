"""장면 타이밍 = 음성 길이 역산 (2026-12-03)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio import scene_timing as ST


class TestFitSceneSpans(unittest.TestCase):
    def test_spans_follow_audio(self):
        durs = [3.0, 6.0, 2.0]
        spans, total = ST.fit_scene_spans(durs, lead=0.2, tail=0.4, gap=0.1)
        self.assertEqual(len(spans), 3)
        self.assertAlmostEqual(spans[0][0], 0.0)
        # 각 장면 길이 = 음성 + lead (하한 1.4초)
        self.assertAlmostEqual(spans[0][1] - spans[0][0], 3.2, places=2)
        self.assertAlmostEqual(spans[1][1] - spans[1][0], 6.2, places=2)
        # 짧은 문장은 min_span 으로 늘어난다
        self.assertAlmostEqual(spans[2][1] - spans[2][0], 2.2, places=2)
        self.assertAlmostEqual(total, 3.2 + 0.1 + 6.2 + 0.1 + 2.2 + 0.4, places=2)

    def test_empty(self):
        self.assertEqual(ST.fit_scene_spans([]), ([], 0.0))

    def test_normalized_covers_unit(self):
        spans, total = ST.fit_scene_spans([4.0, 5.0])
        norm = ST.normalized_spans(spans, total)
        self.assertAlmostEqual(norm[0][0], 0.0)
        self.assertLess(norm[-1][1], 1.0)          # tail 만큼 남는다
        self.assertGreater(norm[-1][1], 0.9)

    def test_scene_at(self):
        spans, _ = ST.fit_scene_spans([2.0, 2.0])
        self.assertEqual(ST.scene_at(spans, 0.1), 0)
        self.assertEqual(ST.scene_at(spans, spans[1][0] + 0.1), 1)
        self.assertEqual(ST.scene_at(spans, 999), 1)

    def test_aerial_episode_uses_durs(self):
        from studio import aerial

        lines = [{"line": f"줄{i}", "onscreen": f"화면{i}", "kicker": "k"} for i in range(4)]
        spec = {"center": [37.5, 127.0], "zoom": 15}
        ep = aerial.build_episode([], spec, lines, "테스트", durs=[2.0, 6.0, 3.0, 5.0])
        self.assertAlmostEqual(ep["duration_s"], 2.18 + 0.12 + 6.18 + 0.12 + 3.18 + 0.12 + 5.18 + 0.35,
                               places=1)
        t0 = [s["aerial"]["t0"] for s in ep["scenes"]]
        self.assertEqual(t0[0], 0.0)
        # 긴 문장(6초)의 장면 비중이 짧은 문장(2초)보다 크다
        self.assertGreater(ep["scenes"][1]["aerial"]["t1"] - ep["scenes"][1]["aerial"]["t0"],
                           ep["scenes"][0]["aerial"]["t1"] - ep["scenes"][0]["aerial"]["t0"])
        self.assertIn("start_s", ep["scenes"][0])

    def test_aerial_episode_without_durs_keeps_legacy(self):
        from studio import aerial

        lines = [{"line": "a"}, {"line": "b"}, {"line": "c"}]
        ep = aerial.build_episode([], {}, lines, "레거시")
        self.assertAlmostEqual(ep["duration_s"], 15.6, places=1)
        self.assertAlmostEqual(ep["scenes"][1]["aerial"]["t0"], 1 / 3, places=4)


if __name__ == "__main__":
    unittest.main()
