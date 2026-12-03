"""3D 접지 카메라 — 평면 호모그래피 워프 (motion.Camera 의 3D 짝).

왜 필요한가
-----------
`motion.Camera` 는 정지 이미지 **한 장**을 2D 어파인으로 확대·이동한다. 그래서 제품
카드가 아무리 커도 "사진이 움직인다"로 읽히고, 배경과 제품이 같은 속도로 흐른다.
실사 제품 광고는 반대로 **층이 따로 논다**: 카메라가 살짝 돌면 가까운 제품 카드는
원근이 생기고(윗변·아랫변이 어긋나는 사다리꼴), 먼 배경은 그보다 적게 움직인다.

이 모듈은 그 두 가지를 실제 기하로 만든다(the-last-page 의 `cam.py` 기법을 클린룸
재구현 — 코드 복사 아님, 수학만).
  ① 평면마다 3×3 호모그래피를 **직접** 계산해 PIL PERSPECTIVE 워프로 그린다.
  ② 카메라는 미터가 아니라 **픽셀 단위**로 다룬다: 기준 자세에서 평면이 정확히
     지정한 픽셀 사각형에 앉도록 초점거리 f 와 깊이 z 를 맞춘다(1 world unit = 1 px).

    cam = Camera3D(f=1400)                     # 기준 초점거리(px)
    cam.pose(eye=(12, -4, 40), yaw=1.2, pitch=0.4, roll=-0.2)
    stack = PlaneStack([(bg_tex, dict(center=(540, 960), size=(1242, 2208), z=4200, blur=6)),
                        (card_tex, dict(center=(540, 860), size=(920, 940), z=1400))])
    frame = stack.render(cam, (1080, 1920))

카메라 좌표계는 화면 좌표와 같다: X 오른쪽, Y 아래, Z 앞(화면 안쪽). 회전은 yaw(Y축)
→ pitch(X축) → roll(Z축) 순서로 적용한다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageFilter

W, H = 1080, 1920
FOCAL = 1400.0                 # 기준 초점거리(px) — 깊이 1400 평면이 1:1 픽셀로 앉는다
CARD_Z = 1400.0                # 제품 카드 깊이
BG_Z = 4200.0                  # 배경 깊이(카드의 3배) → 패럴랙스 1/3
NEAR = 60.0                    # 근평면(px). 이보다 가까우면 그 프레임은 기준 자세로 되돌린다


def _rot(yaw: float, pitch: float, roll: float) -> np.ndarray:
    """카메라 회전행렬(도 단위) — yaw, pitch, roll."""
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    cr, sr = math.cos(math.radians(roll)), math.sin(math.radians(roll))
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]], dtype=np.float64)
    rx = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]], dtype=np.float64)
    rz = np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]], dtype=np.float64)
    return rz @ rx @ ry


@dataclass
class Camera3D:
    """핀홀 카메라. 자세는 eye(px) + yaw/pitch/roll(도)로만 준다."""

    f: float = FOCAL
    cx: float = W / 2
    cy: float = H / 2
    eye: tuple[float, float, float] = (0.0, 0.0, 0.0)
    yaw: float = 0.0
    pitch: float = 0.0
    roll: float = 0.0

    def pose(self, eye=None, yaw: float | None = None, pitch: float | None = None,
             roll: float | None = None) -> "Camera3D":
        if eye is not None:
            self.eye = tuple(float(v) for v in eye)          # type: ignore[assignment]
        if yaw is not None:
            self.yaw = float(yaw)
        if pitch is not None:
            self.pitch = float(pitch)
        if roll is not None:
            self.roll = float(roll)
        return self

    # -- geometry ---------------------------------------------------------
    def H_plane(self, center, size, z: float) -> np.ndarray:
        """평면(카메라를 향한 빌보드) → 이미지 호모그래피.

        `center`·`size` 는 픽셀 단위(기준 자세에서 그대로 앉는 크기), `z` 는 깊이(px).
        반환값은 **텍스처 픽셀 → 출력 픽셀** 이다.
        """
        cw, ch = float(size[0]), float(size[1])
        # 기준 자세에서 center 픽셀에 앉도록 월드 좌표 되돌리기
        wx = (float(center[0]) - self.cx) * z / self.f
        wy = (float(center[1]) - self.cy) * z / self.f
        origin = np.array([wx - cw * z / self.f / 2, wy - ch * z / self.f / 2, z], dtype=np.float64)
        ex = np.array([cw * z / self.f, 0.0, 0.0], dtype=np.float64)      # 텍스처 u 방향
        ey = np.array([0.0, ch * z / self.f, 0.0], dtype=np.float64)      # 텍스처 v 방향
        R = _rot(self.yaw, self.pitch, self.roll)
        eye = np.array(self.eye, dtype=np.float64)
        c0, c1, c2 = R @ (origin - eye), R @ ex, R @ ey
        K = np.array([[self.f, 0, self.cx], [0, self.f, self.cy], [0, 0, 1]], dtype=np.float64)
        return K @ np.column_stack([c1, c2, c0])

    def depth_of(self, center, z: float) -> float:
        """이 자세에서 평면 중심의 카메라 앞 깊이(근평면 검사용)."""
        wx = (float(center[0]) - self.cx) * z / self.f
        wy = (float(center[1]) - self.cy) * z / self.f
        R = _rot(self.yaw, self.pitch, self.roll)
        c = R @ (np.array([wx, wy, z]) - np.array(self.eye))
        return float(c[2])


def warp_texture(tex: Image.Image, Hm: np.ndarray, size: tuple[int, int]) -> Image.Image:
    """텍스처를 호모그래피로 워프한다(PIL PERSPECTIVE = 출력→입력 역변환).

    알파가 있는 텍스처는 **프리멀티플라이(RGBa)로 워프**하고 RGBA 로 돌려준다. 안 하면 투명
    영역의 RGB(0,0,0)와 카드의 흰 패널이 보간되어 카드 테두리에 회색 후광이 생긴다(2026-12-01).

    2026-12-03 수리: 예전에는 numpy 로 직접 프리멀티플라이한 배열을 'RGBA' 로 넘겼다. Pillow 가
    RGBA 변형을 내부에서 다시 프리멀티플라이하는 버전(13.0 실측)에서는 **이중 프리멀티플라이**가 되어
    흰 패널 옆 그림자 경계가 255 로 하얗게 떴다(정답 181, 경계 3천 px). 'RGBa' 모드는 '이미
    프리멀티플라이됨'으로 다뤄져 다시 곱해지지 않으므로(13.0 실측, tests/test_cam3d_premul) 그 경로만
    쓴다. C 구현이라 numpy 경로보다 2배 빠르다.
    `PlaneStack` 은 텍스처를 미리 RGBa 로 바꿔 두어 프레임마다 다시 변환하지 않는다.
    """
    M = np.linalg.inv(Hm @ np.array([[1.0 / tex.width, 0, 0],
                                     [0, 1.0 / tex.height, 0],
                                     [0, 0, 1.0]]))
    if abs(M[2, 2]) < 1e-12:
        M = M / 1e-12
    M = M / M[2, 2]
    coeffs = (M[0, 0], M[0, 1], M[0, 2], M[1, 0], M[1, 1], M[1, 2], M[2, 0], M[2, 1])
    if tex.mode not in ("RGBA", "RGBa", "LA", "PA") and "transparency" not in tex.info:
        return tex.convert("RGB").transform(size, Image.PERSPECTIVE, coeffs,
                                            resample=Image.BICUBIC)
    pre = tex if tex.mode == "RGBa" else tex.convert("RGBA").convert("RGBa")
    return pre.transform(size, Image.PERSPECTIVE, coeffs, resample=Image.BICUBIC).convert("RGBA")


#: 이 이상 흐린(심도) 평면은 반해상도로 워프한 뒤 키운다 — σ≥2 블러 아래에서는 차이가 안 보이고
#: 배경 워프 비용이 약 1/4 로 준다(2026-12-03 실측, 변경 기록 참고).
LOWRES_BLUR = 2.0


class PlaneStack:
    """깊이가 다른 평면 여러 장을 한 카메라로 찍어 합성한다(뒤 → 앞)."""

    def __init__(self, planes: list[tuple[Image.Image, dict]], bg_color=(13, 15, 20)):
        self.planes = []
        for tex, spec in sorted(planes, key=lambda pt: -float(pt[1].get("z", CARD_Z))):
            im = tex.convert("RGBA")
            blur = float(spec.get("blur") or 0)
            if blur > 0:                                   # 심도: 먼 평면만 살짝 흐리게
                im = im.filter(ImageFilter.GaussianBlur(blur))
            # 프리멀티플라이는 텍스처마다 한 번만(프레임마다 하면 그 자체가 렌더 시간의 1/3 이었다)
            self.planes.append((im.convert("RGBa"), spec))
        self.bg = tuple(bg_color[:3])

    def render(self, cam: Camera3D, size: tuple[int, int] = (W, H)) -> Image.Image:
        out = Image.new("RGBA", size, self.bg + (255,))
        for tex, spec in self.planes:
            z = float(spec.get("z", CARD_Z))
            depth = cam.depth_of(spec["center"], z)
            if depth <= NEAR:
                continue                                   # 근평면 뒤 — 그리지 않는다
            Hm = cam.H_plane(spec["center"], spec["size"], z)
            if float(spec.get("blur") or 0) >= LOWRES_BLUR and not spec.get("full_res"):
                half = (max(1, size[0] // 2), max(1, size[1] // 2))
                sx, sy = half[0] / size[0], half[1] / size[1]
                warped = warp_texture(tex, np.diag([sx, sy, 1.0]) @ Hm, half).resize(size, Image.BILINEAR)
            else:
                warped = warp_texture(tex, Hm, size)
            out = Image.alpha_composite(out, warped)
        return out.convert("RGB")


# ------------------------------------------------------------------- 3D 무빙
#: 값은 픽셀·도 단위. eye 는 카드 깊이 기준 이동량(= 카드가 그만큼 움직인다).
#: yaw/pitch 는 제품 카드에 실제 원근(사다리꼴)을 만들고, 배경은 1/3 속도로 따라온다.
MOVES3D: dict[str, dict] = {
    # 각 무빙의 진폭은 **카드가 글자 존(412 위 / 자막 필 1334 아래)을 넘지 않는** 선에서
    # 정했다(tests/test_typo_layout.py 의 3D 검사가 이 값을 직접 재계산한다).
    "orbit_card": dict(eye_x=(-24, 24), eye_y=(5, -3), eye_z=(16, 52),
                       yaw=(-3.0, 3.0), pitch=(1.2, -0.8), roll=(-0.4, 0.4)),
    "tilt_reveal": dict(eye_x=(14, -12), eye_y=(-3, 4), eye_z=(46, 12),
                        yaw=(2.9, -2.2), pitch=(-1.2, 1.0), roll=(0.5, -0.4)),
    "float_push": dict(eye_x=(-10, 10), eye_y=(3, -2), eye_z=(-6, 70),
                       yaw=(-1.8, 2.0), pitch=(0.6, 1.4), roll=(0.3, -0.3)),
    "crane_up": dict(eye_x=(-12, 0), eye_y=(10, -8), eye_z=(8, 60),
                     yaw=(-2.0, 1.2), pitch=(1.4, -0.7), roll=(0.0, 0.4)),
}
ALIASES3D = {"dolly_orbit": "orbit_card", "parallax_occlude": "tilt_reveal",
             "reveal_pan": "tilt_reveal", "rack_focus": "float_push"}


def _ease(t: float, kind: str = "inout") -> float:
    t = min(1.0, max(0.0, t))
    if kind == "out":
        return 1 - (1 - t) ** 3
    if kind == "in":
        return t ** 3
    return 0.5 - 0.5 * math.cos(math.pi * t)


class CardCamera:
    """`motion.Camera` 와 같은 인터페이스(`frame(p)`)를 갖는 3D 카메라.

    파이프라인은 카메라 종류를 몰라도 된다 — 전환·그레이드·타이포는 그대로 합성된다.
    """

    def __init__(self, planes: list[tuple[Image.Image, dict]], move: str = "orbit_card",
                 seed: int = 0, ease: str = "inout", overscan: float = 1.0):
        self.stack = PlaneStack(planes)
        self.move = MOVES3D.get(move) or MOVES3D[ALIASES3D.get(move, "orbit_card")]
        self.ease = ease
        self.seed = seed

    def _cam(self, p: float) -> Camera3D:
        e = _ease(p, self.ease)
        m = self.move

        def at(v):
            return v[0] + (v[1] - v[0]) * e

        cam = Camera3D().pose(eye=(at(m["eye_x"]), at(m["eye_y"]), at(m["eye_z"])),
                             yaw=at(m["yaw"]), pitch=at(m["pitch"]), roll=at(m["roll"]))
        return cam

    def frame(self, p: float, seconds_per_frame: float = 1 / 30) -> Image.Image:
        return self.stack.render(self._cam(p), (W, H))
