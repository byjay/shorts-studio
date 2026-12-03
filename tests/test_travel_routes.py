"""여행 루트 엔진·카탈로그 — 50도시, 스키마, 300초 상한, 에피소드 편성."""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from studio import travel_data as TD  # noqa: E402
from studio import travel_routes as TR  # noqa: E402


class TestCatalog(unittest.TestCase):
    def test_fifty_cities(self):
        self.assertEqual(len(TD.CITIES), 50)
        self.assertEqual(len(TD.CITY_KEYS), 50)
        self.assertIn("busan", TD.CITIES)
        self.assertIn("reykjavik", TD.CITIES)

    def test_validate_clean(self):
        self.assertEqual(TD.validate(), [])

    def test_jeju_coast_and_attractions(self):
        self.assertGreaterEqual(len(TD.JEJU_COAST), 25)
        self.assertGreaterEqual(len(TD.ATTRACTIONS), 40)
        self.assertGreaterEqual(len(TD.all_attraction_countries()), 10)
        self.assertIn("beach", TD.CITIES["jeju"]["tags"])

    def test_distances_are_real(self):
        self.assertAlmostEqual(TD.haversine_km(35.1796, 129.0756, 33.4996, 126.5312), 291, delta=15)
        self.assertAlmostEqual(TD.haversine_km(37.5665, 126.9780, 35.6762, 139.6503), 1160, delta=40)


class TestGeometry(unittest.TestCase):
    def test_slerp_midpoint_not_linear(self):
        lat, lng = TR.slerp(37.5665, 126.9780, 40.7128, -74.0060, 0.5)
        self.assertGreater(lat, 60.0)          # 극지 근처로 올라간다(선형이면 39도)
        self.assertTrue(-180 <= lng <= 180)

    def test_orbit_is_round_on_ground(self):
        pts = TR.orbit(33.5, 126.5, radius_m=1000, turns=1.0, n=16)
        a = TD.haversine_km(33.5, 126.5, pts[0]["lat"], pts[0]["lng"])
        b = TD.haversine_km(33.5, 126.5, pts[4]["lat"], pts[4]["lng"])
        self.assertAlmostEqual(a, 1.0, delta=0.08)
        self.assertAlmostEqual(b, 1.0, delta=0.08)

    def test_orbit_aims_at_center(self):
        pts = TR.orbit(33.5, 126.5, 2000, 0.5, 700, 600, n=8)
        for p in pts[:4]:
            brg = TR.bearing(p["lat"], p["lng"], 33.5, 126.5)
            diff = abs(((p["headingDeg"] - brg + 540) % 360) - 180)
            self.assertLess(diff, 25.0, "선회 카메라가 중심을 조준하지 않는다")

    def test_flight_path_profile(self):
        pts = TR.flight_path("busan", "jeju")
        alts = [p["altitudeMeters"] for p in pts]
        self.assertGreater(max(alts), 3000)
        self.assertLess(alts[0], 1000)
        self.assertLess(alts[-1], 2000)
        self.assertEqual(pts[0]["distanceFromStartMeters"], 0)
        self.assertGreater(pts[-1]["distanceFromStartMeters"], 250_000)
        for key in ("lat", "lng", "altitudeMeters", "headingDeg", "pitchDeg", "rollDeg", "landmarkName"):
            self.assertIn(key, pts[0])


class TestEpisodes(unittest.TestCase):
    def test_long_episode_schema(self):
        ep = TR.build_episode("busan", "jeju", "long", 90)
        self.assertEqual(ep["format"], "long")
        self.assertEqual(len(ep["scenes"]), 4)
        self.assertAlmostEqual(sum(s["min_s"] for s in ep["scenes"]), 90, delta=0.5)
        for sc in ep["scenes"]:
            self.assertEqual(sc["kind"], "aerial")
            for key in ("onscreen", "kicker", "chapter", "hud_left", "hud_right", "min_s", "aerial", "line"):
                self.assertIn(key, sc)
            a = sc["aerial"]
            self.assertIn("center", a)
            self.assertGreaterEqual(a["tiles"], 8)
            self.assertTrue(a["path"])

    def test_long_is_capped_at_300s(self):
        ep = TR.build_episode("seoul", "newyork", "long", 500)
        self.assertLessEqual(sum(s["min_s"] for s in ep["scenes"]), 300.01)
        self.assertEqual(ep["max_duration_s"], 300.0)

    def test_shorts_episode(self):
        ep = TR.build_episode("busan", "osaka", "shorts", 30)
        self.assertEqual(ep["format"], "shorts")
        self.assertEqual(len(ep["scenes"]), 3)
        self.assertLessEqual(sum(s["min_s"] for s in ep["scenes"]), 59.0)

    def test_narration_length_budget(self):
        ep = TR.build_episode("jeju", "tokyo", "long", 60)
        for sc in ep["scenes"]:
            self.assertLessEqual(len(sc["line"]), 30, "TTS 한 줄은 30자 이하(CPU 복제 시간)")

    def test_zoom_covers_orbit(self):
        """선회 반경이 모자이크보다 크면 화면이 하늘로 뜬다(2026-12-03 실측)."""
        ep = TR.build_episode("busan", "jeju", "long", 90)
        for sc in ep["scenes"][:1] + ep["scenes"][2:3]:
            a = sc["aerial"]
            scale = 127000.0 / (2 ** a["zoom"])      # m/px (위도 35° 근사)
            span = a["tiles"] * 256 * scale
            self.assertGreater(span, 4500, f"모자이크 폭 {span:.0f} m — 선회 반경을 못 덮는다")

    def test_jeju_coast_episode(self):
        ep = TR.jeju_coast_episode(spots=5, fmt="shorts", seconds=30)
        self.assertEqual(len(ep["scenes"]), 5)
        self.assertEqual(ep["format"], "shorts")
        self.assertLessEqual(sum(s["min_s"] for s in ep["scenes"]), 31.0)
        names = [s["onscreen"] for s in ep["scenes"]]
        self.assertTrue(all(names))

    def test_batch_plan_writes_files(self):
        out = os.path.join("state", "test_episodes")
        rows = TR.batch_plan(fmt="shorts", routes=[("busan", "jeju"), ("jeju", "seoul")], out_dir=out)
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertTrue(os.path.exists(r["path"]))
        import shutil
        shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
