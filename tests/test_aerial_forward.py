"""전방 시점 항공 카메라 — 시선은 경로 접선, ±45° 스윙, 하늘 프레임 0건 (2026-12-04).

증상(고치기 전): 6.5 km 순항 장면이 프레임 전체가 하늘색으로 비었고, 선회 구간은
진행 방향이 아니라 측면을 봤다. 원인은 세 가지였다.
  1) yaw 를 웨이포인트의 headingDeg 에 그대로 믿었다 — 선회(중심 조준) 경로에서는 접선과 90° 어긋남
  2) 헤이즈 거리 구간이 900 m~5.2 km 고정 — 6.5 km 고도에서는 모든 지면 픽셀이 5 km 밖이라
     가중치가 0.94 로 포화, 프레임이 통째로 하늘색이 됨
  3) 300 km 노선 전체를 한 장면에서 횡단 — 모자이크가 경로를 못 덮어 위쪽이 하늘
"""
import os
import sys
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from studio import aerial  # noqa: E402
from studio import travel_routes as TR  # noqa: E402


def _mos():
    return aerial.Mosaic(image=Image.new("RGB", (512, 512)), z=17, x0=0, y0=0,
                         lat=35.1466, lng=129.1286, scale=1.0, ref_u=256.0, ref_v=256.0)


def _cam(path, spec, size=(1920, 1080)):
    with patch("studio.aerial.build_mosaic", return_value=_mos()):
        return aerial.AerialCamera(spec, path, size=size)


NORTH = [{"lat": 35.0, "lng": 129.0, "altitudeMeters": 900, "headingDeg": 0},
         {"lat": 35.05, "lng": 129.0, "altitudeMeters": 900, "headingDeg": 0}]


class TestForwardHeading(unittest.TestCase):
    def test_yaw_swings_45_around_tangent(self):
        cam = _cam(NORTH, {"center": [35.0, 129.0], "swing": 45, "swing_cycles": 1,
                           "pitch": [-40, -40], "wobble": 0})
        yaws = [cam.pose(p).yaw for p in (0.0, 0.25, 0.5, 0.75, 1.0)]
        self.assertAlmostEqual(yaws[0], 0.0, delta=1.0)      # 정면
        self.assertAlmostEqual(yaws[1], -45.0, delta=1.5)    # 좌 45°
        self.assertAlmostEqual(yaws[2], 0.0, delta=1.0)
        self.assertAlmostEqual(yaws[3], 45.0, delta=1.5)     # 우 45°
        self.assertAlmostEqual(yaws[4], 0.0, delta=1.5)

    def test_yaw_follows_real_tangent_not_metadata(self):
        # 실제로는 동쪽으로 나아가는데 headingDeg 는 0(북)으로 잘못 적혀 있다
        path = [{"lat": 35.0, "lng": 129.0, "altitudeMeters": 900, "headingDeg": 0},
                {"lat": 35.0, "lng": 129.05, "altitudeMeters": 900, "headingDeg": 0}]
        cam = _cam(path, {"center": [35.0, 129.0], "swing": 0, "pitch": [-40, -40], "wobble": 0})
        self.assertAlmostEqual(cam.pose(0.5).yaw, 90.0, delta=2.0)

    def test_orbit_scene_uses_tangent(self):
        # 선회 궤적: 접선은 계속 돌지만 yaw 는 "그 순간의" 접선 ±45 안에 있다
        pts = TR.orbit(33.4586, 126.9425, 2000, 0.5, 700, 600, n=32)
        cam = _cam(pts, {"center": [33.4586, 126.9425], "swing": 45, "pitch": [-40, -40], "wobble": 0})
        for p in np.linspace(0, 1, 9):
            po = cam.pose(float(p))
            t = p
            tan = cam.heading_at(t)
            diff = abs(((po.yaw - tan + 540) % 360) - 180)
            self.assertLessEqual(diff, 46.0, f"p={p} yaw={po.yaw} tangent={tan}")


class TestNoSkyFrame(unittest.TestCase):
    def test_pitch_clamped_below_horizon(self):
        for size in ((1920, 1080), (1080, 1920), (1080, 1080)):
            for pitch in (-5.0, (-5, -8), -12.0, (-20, -24), (-40, -46)):
                cam = _cam(NORTH, {"center": [35.0, 129.0], "pitch": pitch, "wobble": 0.3}, size=size)
                for p in (0.0, 0.3, 0.7, 1.0):
                    po = cam.pose(p)
                    hy = aerial.horizon_y(cam.focal(p), po.pitch, size[1] / 2)
                    self.assertLess(hy, 0.08 * size[1],
                                    f"size={size} spec_pitch={pitch} p={p} horizon_y={hy}")

    def test_safe_pitch_matches_geometry(self):
        # 1920x1080 f=1500 → 지평선이 화면 위로 새지 않는 가장 얕은 각은 약 -17°
        self.assertAlmostEqual(aerial.safe_pitch(1500, 1080), -17.5, delta=0.6)
        self.assertAlmostEqual(aerial.safe_pitch(1500, 1920), -29.3, delta=0.6)


class TestHaze(unittest.TestCase):
    def test_haze_not_saturated_at_cruise_altitude(self):
        f, pitch, alt = 1500.0, -30.0, 6500.0
        w = aerial._haze_weight(alt, f, pitch)
        self.assertLess(float(w.max()), 0.6, "6.5 km 순항에서 안개가 프레임을 덮는다")
        self.assertLess(float(w.mean()), 0.25)

    def test_haze_range_scales_with_altitude(self):
        d0_low, d1_low = aerial.haze_range(800)
        d0_high, d1_high = aerial.haze_range(6500)
        self.assertGreater(d0_high, d0_low)
        self.assertGreater(d1_high, d1_low)


class TestCoverage(unittest.TestCase):
    def test_forward_spec_zoom_covers_path_and_view(self):
        """장면 줌은 '경로 길이 + 화면 위 모서리가 보는 거리×2' 를 덮어야 한다."""
        path = TR.leg_from(35.1466, 129.1286, 227.0, 5000, 780, 1150, n=32)
        for alt, pitch, size in ((950, (-40, -46), (1920, 1080)),
                                 (6500, (-28, -32), (1920, 1080)),
                                 (1700, (-30, -36), (1920, 1080)),
                                 (330, (-40, -42), (1920, 1080)),
                                 (950, (-40, -46), (1080, 1920))):
            spec = TR.forward_spec(path, alt, pitch=pitch, tiles=16, size=size)
            mpp = aerial.m_per_px(35.0, spec["zoom"])
            half = spec["tiles"] * aerial.TILE * mpp / 2.0
            self.assertGreaterEqual(
                half, TR.path_length_m(path) / 2.0,
                f"alt={alt} pitch={pitch} size={size}: 모자이크가 경로를 못 덮는다")

    def test_episode_scenes_are_short_forward_legs(self):
        ep = TR.build_episode("busan", "jeju", "long", 30, narration=False, products=False)
        for sc in ep["scenes"]:
            a = sc["aerial"]
            self.assertIn("swing", a)
            # 기본은 45°(요구값). 바다처럼 한쪽이 빈 장면만 28~30° 로 줄여 쓴다.
            self.assertGreater(a["swing"], 20.0)
            self.assertLessEqual(a["swing"], 45.0)
            length = TR.path_length_m(a["path"])
            self.assertLess(length, 12000, "한 장면에서 노선을 너무 멀리 횡단한다")


if __name__ == "__main__":
    unittest.main()
