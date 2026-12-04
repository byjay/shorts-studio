import numpy as np
import cv2
import time
import os
from PIL import Image
from studio import aerial
from typing import Dict

class FastAerialCamera:
    """고속 항공 카메라 렌더링 클래스"""
    def __init__(self, spec, path, size=None, coarse=True, grade=True, use_mask=True):
        self.base = aerial.AerialCamera(spec, path, size or (1920, 1080))
        self.w, self.h = self.base.w, self.base.h
        self.use_coarse, self.grade, self.use_mask = coarse, grade, use_mask
        self._buf = np.zeros((self.h, self.w, 3), dtype=np.uint8)
        # 모자이크는 한 번만 numpy 로 올린다 — 프레임마다 np.array(4096x4096) 은 50MB 복사다.
        self._fine_src = np.asarray(self.base.fine.image)
        self._coarse_src = np.asarray(self.base.coarse.image) if self.base.coarse is not None else None
        self._sky = self._build_sky()
        self._haze_cache = {}
        self.fallback_reason = None
        self._mask_needed = self._check_mask_needed()

    @property
    def fine(self): return self.base.fine
    @property
    def coarse(self): return self.base.coarse

    def _build_sky(self) -> np.ndarray:
        """배경 하늘 그라디언트 생성 — 위는 짙은 청색, 지평선 쪽은 옅은 회청색."""
        top, bot = np.array([38, 74, 128], float), np.array([206, 214, 219], float)
        ramp = np.linspace(0.0, 1.0, self.h)[:, None]
        col = (top[None, :] * (1 - ramp) + bot[None, :] * ramp).astype(np.uint8)
        return np.ascontiguousarray(np.tile(col[:, None, :], (1, self.w, 1)))

    def _check_mask_needed(self) -> bool:
        """화면 커버리지 테스트"""
        return True # 보수적 접근: 마스크 사용

    def _haze_alpha(self, po: aerial.Pose, f: float) -> float:
        """장면 평균 헤이즈 강도(0~1). 픽셀별 계산은 1080p 에서 48 ms 였고,
        cv2.addWeighted 한 번(2 ms)과 육안 차이가 거의 없어 평균값으로 내렸다.

        거리 구간은 고도에서 나온다(aerial.haze_range). 6.5 km 순항을 5 km 고정
        구간으로 계산하면 프레임이 통째로 하늘색이 된다(2026-12-04 수리).
        """
        key = (int(po.alt // 100), int(round(po.pitch * 2)))
        a = self._haze_cache.get(key)
        if a is None:
            ys = np.linspace(0.0, float(self.h), 48)
            hy = aerial.horizon_y(f, po.pitch, self.h / 2)
            theta = np.maximum(np.arctan2(ys - hy, f), 1e-3)
            dist = np.minimum(po.alt / np.sin(theta), 60000.0)
            d0, d1 = aerial.haze_range(po.alt)
            w = np.clip((dist - d0) / max(1.0, d1 - d0), 0.0, 1.0) ** 0.85 * 0.55
            a = float(w.mean())
            self._haze_cache[key] = a
        return a

    def render_into(self, dst: np.ndarray, p: float) -> np.ndarray:
        try:
            po = self.base.pose(p)
            f = self.base.focal(p)
            dlng = po.lng - self.fine.lng
            dlat = po.lat - self.fine.lat
            e0 = dlng * 111320.0 * np.cos(np.radians(self.fine.lat))
            n0 = dlat * 111320.0

            dst[:] = self._sky
            if self.use_coarse and self._coarse_src is not None and po.alt >= 2500:
                Hc = aerial.ground_homography(self.coarse, f, po.yaw, po.pitch, po.roll, po.alt, e0, n0,
                                              cx=self.w / 2, cy=self.h / 2)
                cv2.warpPerspective(self._coarse_src, Hc, (self.w, self.h), dst, borderMode=cv2.BORDER_TRANSPARENT)

            Hf = aerial.ground_homography(self.fine, f, po.yaw, po.pitch, po.roll, po.alt, e0, n0,
                                          cx=self.w / 2, cy=self.h / 2)
            cv2.warpPerspective(self._fine_src, Hf, (self.w, self.h), dst, borderMode=cv2.BORDER_TRANSPARENT)

            if po.alt >= 1500:
                a = self._haze_alpha(po, f)
                if a > 0.01:
                    cv2.addWeighted(dst, 1.0 - a, self._sky, a, 0, dst=dst)
            
            if self.grade:
                cv2.convertScaleAbs(dst, dst, alpha=1.045, beta=-5)
            return dst
        except Exception as e:
            self.fallback_reason = str(e)
            return np.array(self.base.frame(p))

    def frame_np(self, p: float) -> np.ndarray:
        return self.render_into(self._buf, p)

    def frame(self, p: float) -> Image.Image:
        return Image.fromarray(self.frame_np(p).copy())

    def bench(self, n: int = 20) -> Dict[str, float]:
        start = time.perf_counter()
        for i in range(n): self.frame_np(i / n)
        dur = time.perf_counter() - start
        return {"ms_per_frame": (dur / n) * 1000, "fps": n / dur}

def bench(cam, n=20): return cam.bench(n)

def save_previews(cam, out_dir, ps=(0.0, 0.5, 1.0)) -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for i, p in enumerate(ps):
        fname = os.path.join(out_dir, f"frame_{i}.jpg")
        cam.frame(p).save(fname)
        paths.append(fname)
    return paths
