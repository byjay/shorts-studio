"""3D 카드 워프·합성 회귀 테스트 — 2026-12-03 이중 프리멀티플라이 사고를 다시 만들지 않는다.

지키는 것
1. 반투명 그림자(α=60, 검정) 옆 흰 불투명 패널을 워프해도 그림자 내부·경계가 프리멀티플라이 보간
   정답값을 지킨다(반 픽셀 경계 정답 215.4 — 이중 프리멀티플라이였던 예전 코드는 245).
2. 투명 영역과 흰 패널 사이에 회색 후광이 생기지 않는다(프리멀티플라이 보간).
3. 반해상도(심도 블러) 경로와 전해상도 경로의 결과가 시각적으로 같다(PSNR ≥ 35 dB).
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from studio import cam3d as C  # noqa: E402

SIZE = (240, 240)
BG = (230, 230, 230)


def _texture() -> Image.Image:
    """왼쪽 절반: 흰 불투명 패널, 오른쪽 절반: 검정 α=60 그림자."""
    arr = np.zeros((120, 120, 4), np.uint8)
    arr[:, :60] = (255, 255, 255, 255)
    arr[:, 60:] = (0, 0, 0, 60)
    return Image.fromarray(arr, "RGBA")


def _identity_H(tex: Image.Image, off=(60, 60)) -> np.ndarray:
    """단위 정사각형(0..1) → 출력 픽셀: 텍스처를 (60,60)에 원래 크기로 놓는다."""
    return np.array([[tex.width, 0, off[0]], [0, tex.height, off[1]], [0, 0, 1.0]])


def _composite(warped: Image.Image) -> np.ndarray:
    base = Image.new("RGBA", SIZE, BG + (255,))
    return np.asarray(Image.alpha_composite(base, warped).convert("RGB")).astype(int)


def test_shadow_keeps_correct_value_next_to_white_panel():
    tex = _texture()
    out = _composite(C.warp_texture(tex, _identity_H(tex), SIZE))
    expected = round(230 * (1 - 60 / 255))                       # 176 — 그림자 안쪽 정답
    inner = out[100:140, 130:170]                                # 그림자 내부
    assert abs(int(np.median(inner)) - expected) <= 2, int(np.median(inner))


def test_half_pixel_boundary_matches_premultiplied_answer():
    """x 를 0.5px 밀면 출력 x=120 은 흰 텍셀(59)과 그림자 텍셀(60)의 정확히 중간을 샘플한다.

    프리멀티플라이 보간 정답: rgb_pre=(255+0)/2, α=(255+60)/2 → 배경 230 위 합성 = 215.4.
    (바이큐빅 4탭도 대칭 중점에서는 같은 값.) 이중 프리멀티플라이였던 예전 코드는 245 를 냈다.
    """
    tex = _texture()
    out = _composite(C.warp_texture(tex, _identity_H(tex, off=(60.5, 60.0)), SIZE))
    want = 127.5 + 230 * (1 - 157.5 / 255)
    got = out[120, 120, 0]
    assert abs(got - want) <= 2, (got, want)


def test_premultiplied_texture_takes_same_path():
    tex = _texture()
    a = _composite(C.warp_texture(tex, _identity_H(tex), SIZE))
    b = _composite(C.warp_texture(tex.convert("RGBa"), _identity_H(tex), SIZE))
    assert np.abs(a - b).max() <= 1


def test_no_grey_halo_around_white_card():
    arr = np.zeros((120, 120, 4), np.uint8)
    arr[20:100, 20:100] = (255, 255, 255, 255)                   # 투명 바탕 위 흰 카드
    tex = Image.fromarray(arr, "RGBA")
    # 소수점 오프셋 + 살짝 회전 → 보간이 반드시 일어난다
    th = np.deg2rad(7)
    H = np.array([[120 * np.cos(th), -120 * np.sin(th), 70.4],
                  [120 * np.sin(th), 120 * np.cos(th), 50.7], [0, 0, 1.0]])
    base = Image.new("RGBA", SIZE, (255, 255, 255, 255))         # 흰 배경 위면 어디도 회색이면 안 된다
    out = np.asarray(Image.alpha_composite(base, C.warp_texture(tex, H, SIZE)).convert("RGB"))
    assert out.min() >= 250, out.min()


def test_lowres_blur_path_matches_full_res():
    rng = np.random.default_rng(3)
    bg = Image.fromarray(rng.integers(0, 255, (180, 320, 3), np.uint8), "RGB").convert("RGBA")
    card = _texture()
    planes = [(bg, dict(center=(540, 960), size=(1400, 2400), z=C.CARD_Z * 2.5, blur=3.0)),
              (card, dict(center=(540, 960), size=(600, 600), z=C.CARD_Z))]
    cam = C.Camera3D()
    full = [(t, dict(s, full_res=True)) for t, s in planes]
    a = np.asarray(C.PlaneStack(planes).render(cam, (C.W, C.H))).astype(float)
    b = np.asarray(C.PlaneStack(full).render(cam, (C.W, C.H))).astype(float)
    mse = float(np.mean((a - b) ** 2))
    psnr = 99.0 if mse == 0 else 10 * np.log10(255 ** 2 / mse)
    assert psnr >= 35, psnr
