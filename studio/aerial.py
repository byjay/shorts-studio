"""
motion.Camera 는 2D 확대·이동, cam3d 는 화면과 평행한 빌보드만 찍는다.
이 모듈은 지면을 실제 수평면으로 두고 핀홀 카메라의 지면 호모그래피를 계산해 위성/항공 타일 위를 나는 드론 샷을 만든다.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from functools import lru_cache
import json
import math
import os
import urllib.request

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

# 상수
W = 1080
H = 1920
TILE = 256
TILE_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
CACHE = os.environ.get("AERIAL_TILE_CACHE") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state", "aerial_tiles"
)


def deg2num(lat: float, lng: float, z: int) -> tuple[float, float]:
    """위도, 경도, 줌 레벨을 받아 타일 부동소수점 좌표(x, y)를 반환합니다."""
    n = 2.0 ** z
    lat_rad = math.radians(lat)
    x = (lng + 180.0) / 360.0 * n
    y = (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * n
    return x, y


def m_per_px(lat: float, z: int) -> float:
    """위도와 줌 레벨에서 픽셀당 미터(m/px) 스케일을 계산합니다."""
    return 156543.03392 * math.cos(math.radians(lat)) / (2.0 ** z)


def _fetch(z: int, x: int, y: int, timeout: int = 30) -> Image.Image:
    z_str, x_str, y_str = str(z), str(x), str(y)
    tile_dir = os.path.join(CACHE, z_str, x_str)
    tile_path = os.path.join(tile_dir, f"{y_str}.jpg")
    if os.path.exists(tile_path) and os.path.getsize(tile_path) >= 256:
        try:
            with Image.open(tile_path) as im:
                if im.width >= 8 and im.height >= 8:
                    return im.convert("RGB")
        except Exception:
            pass
    os.makedirs(tile_dir, exist_ok=True)
    url = TILE_URL.format(z=z, x=x, y=y)
    req = urllib.request.Request(url, headers={"User-Agent": "shorts-studio/1.0"})
    last_err = None
    for _ in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
            if len(data) >= 256:
                with open(tile_path, "wb") as f:
                    f.write(data)
                with Image.open(tile_path) as im:
                    if im.width >= 8 and im.height >= 8:
                        return im.convert("RGB")
        except Exception as e:
            last_err = e
    raise RuntimeError(f"tile {z}/{x}/{y} 실패: {last_err}")


@dataclass
class Mosaic:
    image: Image.Image
    z: int
    x0: int
    y0: int
    lat: float
    lng: float
    scale: float
    ref_u: float
    ref_v: float

    def enu_to_px(self, e: float, n: float) -> tuple[float, float]:
        """ENU 좌표를 모자이크 이미지 픽셀 좌표(u, v)로 변환합니다."""
        u = self.ref_u + e / self.scale
        v = self.ref_v - n / self.scale
        return u, v

    def px_to_enu(self, u: float, v: float) -> tuple[float, float]:
        """모자이크 이미지 픽셀 좌표(u, v)를 ENU 좌표(e, n)로 변환합니다."""
        e = (u - self.ref_u) * self.scale
        n = (self.ref_v - v) * self.scale
        return e, n

    def crop_enu(self, e0: float, n0: float, e1: float, n1: float) -> Image.Image:
        """ENU 사각형 영역을 잘라내어 반환합니다."""
        u0, v0 = self.enu_to_px(e0, n0)
        u1, v1 = self.enu_to_px(e1, n1)
        left = int(round(min(u0, u1)))
        upper = int(round(min(v0, v1)))
        right = int(round(max(u0, u1)))
        lower = int(round(max(v0, v1)))
        return self.image.crop((left, upper, right, lower))


def build_mosaic(lat: float, lng: float, zoom: int, tiles: int = 16, threads: int = 6) -> Mosaic:
    """중심 위경도와 줌을 기준으로 위성 타일 모자이크를 생성합니다."""
    cx, cy = deg2num(lat, lng, zoom)
    x0 = int(cx) - tiles // 2
    y0 = int(cy) - tiles // 2
    n_max = 2 ** zoom

    canvas_size = TILE * tiles
    canvas = Image.new("RGB", (canvas_size, canvas_size), (18, 20, 24))

    def fetch_and_paste(i: int, j: int) -> tuple[int, int, Image.Image | None]:
        tx = x0 + j
        ty = y0 + i
        if 0 <= tx < n_max and 0 <= ty < n_max:
            try:
                img = _fetch(zoom, tx, ty)
                return i, j, img
            except Exception as e:
                print(f"경고: 타일 {zoom}/{tx}/{ty} 로드 실패: {e}")
        return i, j, None

    with ThreadPoolExecutor(max_workers=threads) as executor:
        futures = [
            executor.submit(fetch_and_paste, i, j)
            for i in range(tiles)
            for j in range(tiles)
        ]
        for future in as_completed(futures):
            i, j, img = future.result()
            if img is not None:
                canvas.paste(img, (j * TILE, i * TILE))

    scale = m_per_px(lat, zoom)
    ref_u = (cx - x0) * TILE
    ref_v = (cy - y0) * TILE

    return Mosaic(
        image=canvas,
        z=zoom,
        x0=x0,
        y0=y0,
        lat=lat,
        lng=lng,
        scale=scale,
        ref_u=ref_u,
        ref_v=ref_v,
    )


def _rot_world_to_cam(yaw: float, pitch: float, roll: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """오일러 각(yaw, pitch, roll)을 받아 카메라 방향 벡터(right, up, fwd)를 계산합니다."""
    y_rad = math.radians(yaw)
    p_rad = math.radians(pitch)
    r_rad = math.radians(roll)

    fwd = np.array([
        math.sin(y_rad) * math.cos(p_rad),
        math.cos(y_rad) * math.cos(p_rad),
        math.sin(p_rad)
    ], dtype=np.float64)

    right0 = np.array([
        math.cos(y_rad),
        -math.sin(y_rad),
        0.0
    ], dtype=np.float64)

    up_vec = np.cross(right0, fwd)

    right = right0 * math.cos(r_rad) + up_vec * math.sin(r_rad)
    up = -right0 * math.sin(r_rad) + up_vec * math.cos(r_rad)

    return right, up, fwd


def ground_homography(
    mos: Mosaic,
    f: float,
    yaw: float,
    pitch: float,
    roll: float,
    alt: float,
    e0: float,
    n0: float,
    cx: float = W / 2,
    cy: float = H / 2,
) -> np.ndarray:
    """지면 평면에 대한 카메라 호모그래피 행렬을 계산합니다."""
    right, up, fwd = _rot_world_to_cam(yaw, pitch, roll)
    M = np.vstack([right, -up, fwd])
    C = np.array([e0, n0, alt], dtype=np.float64)
    
    a1 = M @ np.array([1.0, 0.0, 0.0])
    a2 = M @ np.array([0.0, 1.0, 0.0])
    b = M @ (-C)
    
    K = np.array([
        [f, 0.0, cx],
        [0.0, f, cy],
        [0.0, 0.0, 1.0]
    ], dtype=np.float64)
    
    H_enu = K @ np.column_stack([a1, a2, b])
    s = mos.scale
    A = np.array([
        [s, 0.0, -mos.ref_u * s],
        [0.0, -s, mos.ref_v * s],
        [0.0, 0.0, 1.0]
    ], dtype=np.float64)
    
    return H_enu @ A


def horizon_y(f: float, pitch: float, cy: float = H / 2) -> float:
    """주어진 피치 각도에 따른 지평선의 수직 픽셀 위치를 계산합니다."""
    return cy + f * math.tan(math.radians(pitch))


def safe_pitch(f: float, h: float, margin_frac: float = 0.06) -> float:
    """하늘이 화면에 들어오지 않는 **가장 얕은** 피치(도, 음수=아래).

    지평선 y = h/2 + f·tan(pitch) 이므로, 지평선이 화면 위쪽 여백(margin)보다
    위로 올라가려면 pitch 가 이 값보다 더 아래를 봐야 한다. 1920x1080·f=1500 이면
    약 -17°, 1080x1920(쇼츠)이면 약 -27° 다. 렌더는 언제나 이 값보다 아래로 고정한다.
    """
    cy = h / 2.0
    return math.degrees(math.atan2(-(cy - margin_frac * h), max(1e-6, f)))


def bearing_deg(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """방위각(0=북, 시계방향) — 경로 접선(진행 방향)을 구할 때 쓴다."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lng2 - lng1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def project_point(
    right: np.ndarray,
    up: np.ndarray,
    fwd: np.ndarray,
    f: float,
    cx: float,
    cy: float,
    E: float,
    N: float,
    U: float,
    alt: float,
    e0: float,
    n0: float,
) -> tuple[float, float] | None:
    """3차원 공간상의 한 점을 카메라 화면에 투영합니다."""
    P = np.array([E - e0, N - n0, U - alt], dtype=np.float64)
    z = np.dot(fwd, P)
    if z <= 1e-3:
        return None
    x = cx + f * np.dot(right, P) / z
    y = cy - f * np.dot(up, P) / z
    return x, y
@lru_cache(maxsize=1)
def _sky() -> np.ndarray:
    """세로 그라디언트 하늘 배경을 생성하고 캐시합니다."""
    arr = np.zeros((H, W, 3), dtype=np.uint8)
    c0 = np.array([38, 74, 128], dtype=float)
    c1 = np.array([122, 158, 196], dtype=float)
    c2 = np.array([206, 214, 219], dtype=float)
    m = int(H * 0.55)
    for y in range(H):
        if y < m:
            r = y / max(1, m)
            col = (1 - r) * c0 + r * c1
        else:
            r = (y - m) / max(1, H - 1 - m)
            col = (1 - r) * c1 + r * c2
        arr[y, :] = np.clip(col, 0, 255).astype(np.uint8)
    return arr


def haze_range(alt: float) -> tuple[float, float]:
    """고도에 맞춘 헤이즈 거리 구간(d0, d1).

    2026-12-04 실측 수리: 예전에는 d0=900 m·d1=5200 m 고정이라, 6.5 km 순항에서는
    화면의 **모든** 지면 픽셀이 5 km 보다 멀어 가중치가 0.94 로 포화됐다. 하늘이 아니라
    지면을 보고 있는데도 프레임 전체가 하늘색 안개로 덮여 "빈 화면"이 나왔다.
    안개는 고도에 비례해 멀리서 시작해야 실제 원경처럼 보인다.
    """
    d0 = max(1200.0, alt * 1.1)
    d1 = max(6000.0, alt * 7.0)
    return d0, d1


def _haze_weight(alt: float, f: float, pitch: float, d0: float | None = None,
                 d1: float | None = None) -> np.ndarray:
    """대기 원근법을 위한 거리별 헤이즈 가중치 배열(H//4, W//4)을 계산합니다."""
    hy = horizon_y(f, pitch)
    dd0, dd1 = haze_range(alt)
    d0 = dd0 if d0 is None else d0
    d1 = dd1 if d1 is None else d1
    ys = np.linspace(2, H - 2, H // 4, dtype=np.float32)
    xs = np.linspace(2, W - 2, W // 4, dtype=np.float32)
    xv, yv = np.meshgrid(xs, ys)

    theta = np.arctan2(yv - hy, f)
    theta = np.maximum(theta, 1e-4)
    dist = alt / np.sin(theta)
    dist = np.minimum(dist, 60000.0)

    w = np.clip((dist - d0) / max(1.0, d1 - d0), 0.0, 1.0) ** 0.85 * 0.55
    return w.astype(np.float32)


def _warp(img: Image.Image, Hm: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """모자이크 이미지를 원근 변환하고 동일한 크기의 마스크를 함께 워프합니다."""
    import cv2
    src_rgb = np.array(img)
    src_a = np.full((img.height, img.width), 255, dtype=np.uint8)
    
    rgb_warp = cv2.warpPerspective(src_rgb, Hm, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    mask_warp = cv2.warpPerspective(src_a, Hm, (W, H), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    return rgb_warp, mask_warp


@dataclass
class Pose:
    lat: float
    lng: float
    alt: float
    yaw: float
    pitch: float
    roll: float


class AerialCamera:
    def __init__(self, spec: dict, path: list[dict], size: tuple[int, int] = (W, H)):
        self.spec = dict(spec)
        self.path = path
        self.w, self.h = size
        z = int(self.spec.get("zoom", 17))
        n = int(self.spec.get("tiles", 16))
        c = self.spec.get("center") or [path[0]["lat"], path[0]["lng"]]
        self.fine = build_mosaic(c[0], c[1], z, n)
        
        coarse_zoom = self.spec.get("coarse_zoom")
        if coarse_zoom is not None:
            cn = int(self.spec.get("coarse_tiles", 8))
            self.coarse = build_mosaic(c[0], c[1], int(coarse_zoom), cn)
        else:
            self.coarse = None
            
        self._sky_arr = _sky()

    def heading_at(self, t: float, dt: float = 0.0025) -> float:
        """경로 접선(진행 방향) 방위각.

        웨이포인트의 headingDeg 를 그대로 믿지 않는다. 그 값은 편성 단계에서 채워지지만
        선회 구간(중심 조준)이나 손으로 만든 경로에서는 접선과 90°까지 어긋난다.
        실제 좌표를 앞뒤로 조금씩 샘플링해 방위각을 새로 계산하면 항상 "지금 나아가는 쪽"이다.
        """
        t = float(np.clip(t, 0.0, 1.0))
        a = self.path_at(max(0.0, t - dt))
        b = self.path_at(min(1.0, t + dt))
        if abs(b["lat"] - a["lat"]) < 1e-9 and abs(b["lng"] - a["lng"]) < 1e-9:
            # 제자리(호버) — 편성된 방위각을 쓴다
            return float(self.path_at(t)["yaw"])
        return bearing_deg(a["lat"], a["lng"], b["lat"], b["lng"])

    def path_at(self, t: float) -> dict:
        t = float(np.clip(t, 0.0, 1.0))
        n_pts = len(self.path)
        if n_pts == 1:
            p = self.path[0]
            return {"lat": p["lat"], "lng": p["lng"], "alt": p.get("altitudeMeters", 500), "yaw": p.get("headingDeg", 0), "roll": p.get("rollDeg", 0)}
        
        idx_f = t * (n_pts - 1)
        a = int(np.floor(idx_f))
        b = min(a + 1, n_pts - 1)
        k = float(idx_f - a)
        
        pa, pb = self.path[a], self.path[b]
        lat = pa["lat"] + (pb["lat"] - pa["lat"]) * k
        lng = pa["lng"] + (pb["lng"] - pa["lng"]) * k
        alt = pa.get("altitudeMeters", 500) + (pb.get("altitudeMeters", 500) - pa.get("altitudeMeters", 500)) * k
        roll = pa.get("rollDeg", 0) + (pb.get("rollDeg", 0) - pa.get("rollDeg", 0)) * k
        
        h0 = pa.get("headingDeg", 0)
        h1 = pb.get("headingDeg", 0)
        dh = ((h1 - h0) + 540) % 360 - 180
        yaw = h0 + dh * k
        
        return {"lat": lat, "lng": lng, "alt": alt, "yaw": yaw, "roll": roll}

    def pose(self, p: float) -> Pose:
        """장면 진행도 p → 카메라 자세.

        시선(yaw)의 기준은 언제나 **경로 접선(전방)** 이고, 그 위에 ±swing 도의 사인파를
        얹는다(기본 45°, 장면당 1회). 피치는 지평선이 화면 위로 새지 않는 범위로 고정해
        "하늘만 보이는 빈 화면"이 구조적으로 나올 수 없게 한다.
        """
        t0 = float(self.spec.get("t0", 0.0))
        t1 = float(self.spec.get("t1", 1.0))
        ease_p = float(self.spec.get("ease_p", 1.0))
        pp = float(np.clip(p, 0.0, 1.0) ** ease_p)

        u = t0 + (t1 - t0) * pp
        wp = self.path_at(u)
        forward = self.heading_at(u)

        # 좌우 스윙: p=0 정면 → 1/4 좌 45° → 1/2 정면 → 3/4 우 45° → 1 정면
        amp = float(self.spec.get("swing", 45.0))
        cycles = float(self.spec.get("swing_cycles", 1.0))
        phase = math.radians(float(self.spec.get("swing_phase", 180.0)))
        swing = amp * math.sin(2.0 * math.pi * cycles * p + phase)
        # 아주 작은 손떨림만 — 미세 흔들림이 없으면 CG 티가 나고, 크면 방향이 흔들린다.
        jitter = float(self.spec.get("wobble", 0.12)) * 1.6 * math.sin(p * 11.0 + 1.7)
        yaw = forward + float(self.spec.get("yaw_offset", 0.0)) + swing + jitter

        p_range = self.spec.get("pitch", [-52, -62])
        if isinstance(p_range, (int, float)):
            pitch = float(p_range)
        else:
            pitch = float(p_range[0]) + (float(p_range[1]) - float(p_range[0])) * pp
        wob = float(self.spec.get("wobble", 0.12))
        pitch += wob * float(np.sin(p * 17.0 + 0.7))
        # 지평선이 프레임 위로 새지 않게 한다(빈 하늘 프레임 0건 보장).
        pitch = min(pitch, safe_pitch(self.focal(p), float(self.h)))

        roll = wp["roll"] * float(self.spec.get("roll_gain", 1.0))
        roll = float(np.clip(roll, -8.0, 8.0))

        return Pose(lat=wp["lat"], lng=wp["lng"], alt=wp["alt"], yaw=yaw, pitch=pitch, roll=roll)

    def focal(self, p: float) -> float:
        f_start = float(self.spec.get("f", 2600))
        f_end = float(self.spec.get("f_end", f_start))
        pp = float(np.clip(p, 0.0, 1.0))
        return f_start + (f_end - f_start) * pp

    def frame(self, p: float) -> Image.Image:
        po = self.pose(p)
        f = self.focal(p)
        
        dlng = po.lng - self.fine.lng
        dlat = po.lat - self.fine.lat
        e0 = dlng * 111320.0 * np.cos(np.radians(self.fine.lat))
        n0 = dlat * 111320.0
        
        base = self._sky_arr.copy().astype(np.float32)
        
        if self.coarse is not None:
            Hc = ground_homography(self.coarse, f, po.yaw, po.pitch, po.roll, po.alt, e0, n0)
            c_rgb, c_mask = _warp(self.coarse.image, Hc)
            m = c_mask.astype(np.float32) / 255.0
            for c_i in range(3):
                base[:, :, c_i] = base[:, :, c_i] * (1 - m) + c_rgb[:, :, c_i].astype(np.float32) * m
                
        Hf = ground_homography(self.fine, f, po.yaw, po.pitch, po.roll, po.alt, e0, n0)
        f_rgb, f_mask = _warp(self.fine.image, Hf)
        fm = f_mask.astype(np.float32) / 255.0
        for c_i in range(3):
            base[:, :, c_i] = base[:, :, c_i] * (1 - fm) + f_rgb[:, :, c_i].astype(np.float32) * fm
            
        img = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "RGB")
        
            
        hz = _haze_weight(po.alt, f, po.pitch)
        small_rgb = np.array(img.resize((W // 4, H // 4), Image.Resampling.BILINEAR), dtype=np.float32)
        sky_small = cv2.resize(self._sky_arr, (W // 4, H // 4), interpolation=cv2.INTER_LINEAR).astype(np.float32)
        
        for c_i in range(3):
            small_rgb[:, :, c_i] = (1 - hz) * small_rgb[:, :, c_i] + hz * sky_small[:, :, c_i]
            
        img = Image.fromarray(np.clip(small_rgb, 0, 255).astype(np.uint8), "RGB").resize((W, H), Image.Resampling.BICUBIC)
        # 업스케일로 뭉개진 에지를 되살린다: 언샤프 → 채도/대비 소폭 상승
        img = img.filter(ImageFilter.UnsharpMask(radius=1.6, percent=85, threshold=3))
        return ImageEnhance.Contrast(ImageEnhance.Color(img).enhance(1.06)).enhance(1.04)

def load_path(path: str | os.PathLike) -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        return data.get("waypoints", [])
    return data


def slug(text: str) -> str:
    import re
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')


def build_episode(path: list[dict], spec: dict, lines: list[dict], title: str, fps: int = 30,
                  durs: list[float] | None = None) -> dict:
    """항공 에피소드 대본 → 장면 목록.

    `durs`(장면별 **합성된 음성 길이**)를 주면 장면 경계를 그 길이에서 역산한다.
    주지 않으면 예전처럼 균등 분할(장면당 5.2초)로 되돌아간다(호환).
    """
    from . import scene_timing as ST

    n = len(lines)
    spans, total = ([], None)
    if durs and len(durs) == n:
        spans, total = ST.fit_scene_spans(durs)
        norm = ST.normalized_spans(spans, total)
    else:
        norm = [(i / n, (i + 1) / n) for i in range(n)]
    scenes = []
    for i in range(n):
        s_spec = dict(spec)
        s_spec["t0"], s_spec["t1"] = norm[i]
        scene = {
            "kind": "aerial",
            "aerial": s_spec,
            "line": lines[i].get("line", ""),
            "onscreen": lines[i].get("onscreen", ""),
            "kicker": lines[i].get("kicker", ""),
            "transition": "crossfade"
        }
        if spans:
            # 렌더러가 비율 대신 절대 초를 쓸 수 있게 같이 남긴다(자막·음성 동기용).
            scene["start_s"], scene["end_s"] = spans[i]
        scenes.append(scene)

    short = {
        "id": "aerial-" + slug(title),
        "title": title,
        "angle": "aerial-drone",
        "hook": lines[0].get("onscreen", ""),
        "narration": " ".join([l.get("line", "") for l in lines]),
        "cta": lines[-1].get("onscreen", ""),
        "scenes": scenes,
        "duration_s": round(total, 2) if total else round(n * 5.2, 2),
        "bpm": 92,
        "captions": True,
        "fps": fps
    }
    return short


DEFAULT_SPEC = {
    "center": [37.5125, 127.1025],
    "zoom": 17,
    "tiles": 16,
    "coarse_zoom": 13,
    "coarse_tiles": 8,
    "f": 2600,
    "pitch": [-52, -62],
}


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Aerial Drone Footage Generator")
    parser.add_argument("--path", required=True, help="Path JSON file")
    parser.add_argument("--spec", help="Spec JSON file")
    parser.add_argument("--preview", default="0.0,0.5,1.0", help="Comma-separated progress values")
    parser.add_argument("--out", default="state/aerial_preview", help="Output directory")
    parser.add_argument("--episode", help="Output episode JSON path")
    parser.add_argument("--title", default="롯데월드타워 상공", help="Episode title")
    parser.add_argument("--lines", help="Lines JSON string")
    
    args = parser.parse_args()
    
    path_data = load_path(args.path)
    spec = DEFAULT_SPEC.copy()
    if args.spec:
        with open(args.spec, "r", encoding="utf-8") as f:
            spec.update(json.load(f))
            
    cam = AerialCamera(spec, path_data)
    os.makedirs(args.out, exist_ok=True)
    
    prev_vals = [float(x) for x in args.preview.split(",")]
    for pv in prev_vals:
        img = cam.frame(pv)
        out_path = os.path.join(args.out, f"p{int(pv * 1000):04d}.png")
        img.save(out_path)
        print(f"Saved: {out_path}")
        
    if args.episode:
        lines = json.loads(args.lines) if args.lines else [
            {"line": "잠실, 롯데월드타워 555미터 상공", "onscreen": "555m 상공", "kicker": "드론 샷"},
            {"line": "구름 위로 펼쳐지는 환상적인 서울의 야경", "onscreen": "서울의 야경", "kicker": "랜드마크"},
            {"line": "도시와 자연이 어우러진 압도적인 스케일", "onscreen": "압도적 스케일", "kicker": "파노라마"}
        ]
        ep = build_episode(path_data, spec, lines, args.title)
        os.makedirs(os.path.dirname(os.path.abspath(args.episode)), exist_ok=True)
        with open(args.episode, "w", encoding="utf-8") as f:
            json.dump(ep, f, ensure_ascii=False, indent=2)
        print(f"Episode saved: {args.episode}")
        
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
