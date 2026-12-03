"""주소 투어 — 지오코딩 폴백, 거리뷰 실패 표기, 상하 분할 에피소드."""
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from studio import address_tour as AT  # noqa: E402

GEO = {"ok": True, "lat": 35.1587, "lng": 129.1604, "provider": "test", "label": "부산 해운대"}


class TestGeocode(unittest.TestCase):
    def test_empty_address(self):
        self.assertFalse(AT.geocode("")["ok"])

    def test_nominatim_fallback(self):
        payload = [{"lat": "35.15", "lon": "129.16", "display_name": "해운대", "type": "beach"}]
        with patch.object(AT, "_get_json", return_value=payload):
            with patch.dict(os.environ, {"KAKAO_REST_API_KEY": "", "GOOGLE_MAPS_API_KEY": ""}):
                r = AT.geocode("부산 해운대")
        self.assertTrue(r["ok"])
        self.assertEqual(r["provider"], "nominatim")
        self.assertAlmostEqual(r["lat"], 35.15)

    def test_failure_is_reported_not_raised(self):
        with patch.object(AT, "_get_json", side_effect=OSError("net down")):
            with patch.dict(os.environ, {"KAKAO_REST_API_KEY": "", "GOOGLE_MAPS_API_KEY": ""}):
                r = AT.geocode("어딘가")
        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "geocode_failed")
        self.assertIn("tried", r)


class TestStreetView(unittest.TestCase):
    def test_no_key_is_honest(self):
        with patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "", "GMAPS_API_KEY": ""}):
            r = AT.streetview_pan(35.1, 129.1)
        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "no_GOOGLE_MAPS_API_KEY")

    def test_billing_rejection_reason(self):
        import urllib.error

        with patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "k"}):
            err = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
            err.read = lambda: b"billing"
            with patch.object(AT.urllib.request, "urlopen", side_effect=err):
                r = AT.streetview_pan(35.1, 129.1)
        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "billing_not_enabled")


class TestEpisode(unittest.TestCase):
    def _ep(self, fmt="shorts", split=True):
        with patch.object(AT, "streetview_pan", return_value={"ok": False, "reason": "no_key", "paths": []}):
            return AT.address_episode("부산 해운대", fmt=fmt, seconds=20, split=split, geo=GEO)

    def test_split_scenes_have_top_and_bottom(self):
        ep = self._ep("shorts", split=True)
        self.assertEqual(ep["format"], "shorts")
        splits = [s for s in ep["scenes"] if s["kind"] == "split"]
        self.assertTrue(splits, "분할 장면이 없다")
        for s in splits:
            self.assertTrue(s["top"].get("aerial"))
            self.assertTrue(s["bottom"].get("aerial") or s["bottom"].get("images"))
        self.assertEqual(ep["meta"]["streetview"]["reason"], "no_key")
        self.assertFalse(ep["meta"]["streetview"]["ok"])

    def test_long_episode(self):
        ep = self._ep("long", split=True)
        self.assertEqual(len(ep["scenes"]), 4)
        self.assertAlmostEqual(sum(s["min_s"] for s in ep["scenes"]), 20, delta=0.5)

    def test_no_split(self):
        ep = self._ep("shorts", split=False)
        self.assertFalse([s for s in ep["scenes"] if s["kind"] == "split"])

    def test_streetview_ok_uses_images(self):
        with patch.object(AT, "streetview_pan", return_value={"ok": True, "reason": "ok",
                                                              "paths": ["a.jpg", "b.jpg"]}):
            ep = AT.address_episode("부산 해운대", "shorts", 20, split=True, geo=GEO)
        bottom = [s for s in ep["scenes"] if s["kind"] == "split"][0]["bottom"]
        self.assertEqual(bottom["images"], ["a.jpg", "b.jpg"])
        self.assertTrue(ep["meta"]["streetview"]["ok"])

    def test_episode_serialises(self):
        json.dumps(self._ep("long"), ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
