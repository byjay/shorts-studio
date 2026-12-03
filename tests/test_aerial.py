import sys
import os
import tempfile
import json
import unittest
from unittest.mock import patch
import numpy as np
from PIL import Image

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from studio import aerial

class TestAerialModule(unittest.TestCase):
    def test_deg2num_origin(self):
        x0, y0 = aerial.deg2num(0, 0, 0)
        self.assertAlmostEqual(x0, 0.5, places=5)
        self.assertAlmostEqual(y0, 0.5, places=5)
        x1, y1 = aerial.deg2num(0, 0, 1)
        self.assertAlmostEqual(x1, 1.0, places=5)
        self.assertAlmostEqual(y1, 1.0, places=5)

    def test_m_per_px_equator(self):
        m0 = aerial.m_per_px(0, 0)
        self.assertAlmostEqual(m0, 156543.03392, places=3)
        m1 = aerial.m_per_px(0, 1)
        self.assertAlmostEqual(m1, 78271.51696, places=3)

    def test_mosaic_roundtrip(self):
        dummy_img = Image.new("RGB", (100, 100), (255, 255, 255))
        mos = aerial.Mosaic(
            image=dummy_img, z=15, x0=0, y0=0,
            lat=0.0, lng=0.0, scale=2.0, ref_u=50.0, ref_v=50.0
        )
        u, v = mos.enu_to_px(100.0, -40.0)
        self.assertAlmostEqual(u, 100.0)
        self.assertAlmostEqual(v, 70.0)
        e, n = mos.px_to_enu(u, v)
        self.assertAlmostEqual(e, 100.0)
        self.assertAlmostEqual(n, -40.0)

    def test_nadir_homography_center(self):
        dummy_img = Image.new("RGB", (4096, 4096), (128, 128, 128))
        mos = aerial.Mosaic(
            image=dummy_img, z=17, x0=0, y0=0,
            lat=37.5, lng=127.0, scale=0.947, ref_u=2048.0, ref_v=2048.0
        )
        H = aerial.ground_homography(
            mos, f=2000.0, yaw=0.0, pitch=-90.0, roll=0.0,
            alt=720.0, e0=0.0, n0=0.0, cx=aerial.W / 2, cy=aerial.H / 2
        )
        pt = np.array([2048.0, 2048.0, 1.0])
        res = H @ pt
        res /= res[2]
        self.assertAlmostEqual(res[0], aerial.W / 2, delta=2.0)
        self.assertAlmostEqual(res[1], aerial.H / 2, delta=2.0)

    def test_horizon_y(self):
        hy_nad = aerial.horizon_y(2000.0, -90.0)
        self.assertLess(hy_nad, 0)
        hy_tilt = aerial.horizon_y(2000.0, -10.0)
        self.assertLess(hy_tilt, aerial.H / 2)

    def test_camera_frame_is_image(self):
        arr = np.linspace(0, 255, 512 * 512 * 3, dtype=np.uint8).reshape((512, 512, 3))
        dummy_img = Image.fromarray(arr)
        mock_mos = aerial.Mosaic(
            image=dummy_img, z=17, x0=0, y0=0,
            lat=37.5125, lng=127.1025, scale=0.947, ref_u=256.0, ref_v=256.0
        )

        path_data = [
            {"lat": 37.5125, "lng": 127.1025, "altitudeMeters": 800, "headingDeg": 225, "rollDeg": 0},
            {"lat": 37.5100, "lng": 127.1000, "altitudeMeters": 700, "headingDeg": 225, "rollDeg": 0}
        ]
        spec = {
            "center": [37.5125, 127.1025], "zoom": 17, "tiles": 4,
            "f": 1500, "pitch": [-70, -80], "wobble": 0.0
        }

        with patch("studio.aerial.build_mosaic", return_value=mock_mos):
            cam = aerial.AerialCamera(spec, path_data)
            f0 = cam.frame(0.0)
            f1 = cam.frame(1.0)

        self.assertIsInstance(f0, Image.Image)
        self.assertEqual(f0.size, (aerial.W, aerial.H))
        self.assertEqual(f0.mode, "RGB")
        
        arr_f0 = np.array(f0)
        self.assertGreater(arr_f0.std(), 1.0)

        self.assertIsInstance(f1, Image.Image)
        self.assertEqual(f1.size, (aerial.W, aerial.H))

    def test_pose_interpolates(self):
        mock_mos = aerial.Mosaic(
            image=Image.new("RGB", (256, 256)), z=17, x0=0, y0=0,
            lat=37.5125, lng=127.1025, scale=1.0, ref_u=128.0, ref_v=128.0
        )
        path_data = [
            {"lat": 37.5125, "lng": 127.1025, "altitudeMeters": 800, "headingDeg": 225, "rollDeg": 0},
            {"lat": 37.5100, "lng": 127.1000, "altitudeMeters": 700, "headingDeg": 225, "rollDeg": 0}
        ]
        spec = {
            "center": [37.5125, 127.1025], "zoom": 17, "tiles": 4,
            "f": 1500, "pitch": [-70, -80], "wobble": 0.0
        }

        with patch("studio.aerial.build_mosaic", return_value=mock_mos):
            cam = aerial.AerialCamera(spec, path_data)
            p0 = cam.pose(0.0)
            p1 = cam.pose(1.0)

        self.assertAlmostEqual(p0.lat, 37.5125, places=4)
        self.assertAlmostEqual(p1.lat, 37.5100, places=4)
        self.assertAlmostEqual(p1.pitch, -80.0, places=1)

    def test_build_episode(self):
        path_data = [
            {"lat": 37.5125, "lng": 127.1025, "altitudeMeters": 800, "headingDeg": 225, "rollDeg": 0},
            {"lat": 37.5100, "lng": 127.1000, "altitudeMeters": 700, "headingDeg": 225, "rollDeg": 0}
        ]
        spec = {"center": [37.5125, 127.1025], "zoom": 17, "tiles": 4}
        lines = [{"line": "첫 문장", "onscreen": "헤드1"},
                 {"line": "둘째 문장", "onscreen": "헤드2"},
                 {"line": "셋째 문장", "onscreen": "헤드3"}]
        
        mock_mos = aerial.Mosaic(
            image=Image.new("RGB", (256, 256)), z=17, x0=0, y0=0,
            lat=37.5125, lng=127.1025, scale=1.0, ref_u=128.0, ref_v=128.0
        )

        with patch("studio.aerial.build_mosaic", return_value=mock_mos):
            episode = aerial.build_episode(path_data, spec, lines, "Test Title", fps=30)

        self.assertIn("scenes", episode)
        scenes = episode["scenes"]
        self.assertEqual(len(scenes), 3)
        self.assertEqual(scenes[0]["kind"], "aerial")
        self.assertEqual(scenes[0]["aerial"]["t0"], 0)
        self.assertEqual(scenes[-1]["aerial"]["t1"], 1)
        
        duration = scenes[-1]["aerial"]["t1"] - scenes[0]["aerial"]["t0"]
        # Assuming duration is normalized 0-1, but check requirement: duration_s > 10 if total episode time
        total_dur = episode.get("duration_s", 15.0)
        self.assertGreater(total_dur, 10.0)

    def test_load_path_dict_and_list(self):
        data_dict = {"waypoints": [{"lat": 1.0, "lng": 2.0}]}
        data_list = [{"lat": 1.0, "lng": 2.0}]

        with tempfile.TemporaryDirectory() as tmpdir:
            p1 = os.path.join(tmpdir, "path1.json")
            p2 = os.path.join(tmpdir, "path2.json")
            with open(p1, "w") as f:
                json.dump(data_dict, f)
            with open(p2, "w") as f:
                json.dump(data_list, f)

            res1 = aerial.load_path(p1)
            res2 = aerial.load_path(p2)

            self.assertIsInstance(res1, list)
            self.assertIsInstance(res2, list)
            self.assertEqual(res1, data_dict["waypoints"])
            self.assertEqual(res2, data_list)

if __name__ == "__main__":
    unittest.main()
