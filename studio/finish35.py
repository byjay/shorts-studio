"""35mm 광학 마감 — 헐레이션·원근 CA·흑색 리프트+tanh 숄더·은염 그레인·테이프 파티나.

출처: 코드 애니메이션 작품 `the-last-page`(ChetasLua, 무라이선스 → **코드 복사 금지**)의
`comp.finish()` 가 하는 일을 **수식만** 우리 파이프라인용으로 다시 구현한 것. 기법(아이디어)은
저작권 대상이 아니지만 파일을 옮겨 쓰지는 않았다.

지금 `motion.grade()` 는 대비 × 비네트 × 스크림 + 가우시안 그레인 한 번이다. 이 모듈은 그
위에 필름 같은 5단을 얹는다:

  1. 헐레이션  — 밝은 부분이 주변으로 번지며 붉게 달아오르는 것(3스케일, 1/4 해상도)
  2. 원근 CA   — 화면 가장자리에서 R/B 채널이 미세하게 어긋나는 색수차(중심은 0)
  3. 톤 커브   — 흑색 리프트(검정이 살짝 뜨는 필름) + tanh 숄더(하이라이트가 뭉개지며 말림)
  4. 은염 그레인 — 휘도 가중(어두운 곳은 거칠고 밝은 하늘은 깨끗), 타일 캐시로 저비용
  5. 테이프 파티나 — 색차 소프트닝 + 라인 지터 + 스캔라인(≤0.8%)

공개 API (motion.grade 가 이 계약으로 호출한다 — 바꾸지 말 것)
    selected_mode() -> "full" | "lite" | "off"          # SHORTS_FINISH 환경변수
    finish(im, seed=0, grain=1.6, mode="full")          # 마감 1회
    finish_lite(im, frame=0, ...)                       # 합성 프레임용 경량
    halation / chromatic_aberration / tone_curve / grain / patina   # 단품

측정(이 박스 2코어, 1080×1920, 3회 최소값):
    full 162.5ms / lite 114.0ms  (halation 31.3, ca 11.4, tone 22.7, patina 40.4, grain 16.0)
    → `python3 -m studio.finish35 --bench`
"""
from __future__ import annotations

import math
import os
import time

import numpy as np
from PIL import Image

try:
    import cv2
except Exception:  # pragma: no cover - cv2 없으면 느린 numpy 경로
    cv2 = None

LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
MODES = ("full", "lite", "off")

# ---------------------------------------------------------------- precomputed
_CACHE: dict = {}


def _key(*parts):
    return tuple(round(p, 4) if isinstance(p, float) else p for p in parts)


def _vignette(h: int, w: int, amt: float) -> np.ndarray:
    k = _key("vig", h, w, amt)
    if k not in _CACHE:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        r = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2)
        _CACHE[k] = (1.0 - amt * np.clip((r - 0.55) / 0.75, 0, 1) ** 1.5)[:, :, None]
    return _CACHE[k]


def _ca_maps(h: int, w: int, px: float):
    """원근 색수차용 좌표맵(중심 기준 확대/축소). 프레임마다 재사용."""
    k = _key("ca", h, w, px)
    if k not in _CACHE:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        cx, cy = w / 2.0, h / 2.0
        maps = []
        for s in (1.0 + px / max(w, h), 1.0 - px / max(w, h)):
            maps.append(((xx - cx) / s + cx).astype(np.float32))
            maps.append(((yy - cy) / s + cy).astype(np.float32))
        _CACHE[k] = (maps[0], maps[1], maps[2], maps[3])
    return _CACHE[k]


_GRAIN_TILES: dict = {}


def _grain_tile(idx: int, size: int = 256) -> np.ndarray:
    k = idx % 8
    if k not in _GRAIN_TILES:
        rng = np.random.RandomState(1000 + k)
        g = rng.normal(0.0, 1.0, (size, size)).astype(np.float32)
        # 살짝 뭉쳐야 '은염'처럼 보인다(픽셀 단위 순수 잡음은 디지털 티가 난다)
        if cv2 is not None:
            g = cv2.GaussianBlur(g, (0, 0), 0.6)
            g = (g - g.mean()) / (g.std() + 1e-6)
        _GRAIN_TILES[k] = g.astype(np.float32)
    return _GRAIN_TILES[k]


def _grain_field(h: int, w: int, frame: int) -> np.ndarray:
    """프레임별 그레인 판. 타일을 오프셋해 이어붙인다(캐시 재사용, 전체 프레임 rng 없음)."""
    t = _grain_tile(frame)
    ts = t.shape[0]
    oy = (frame * 37) % ts
    ox = (frame * 59) % ts
    ry = int(math.ceil((h + oy) / ts))
    rx = int(math.ceil((w + ox) / ts))
    big = np.tile(t, (ry, rx))
    return big[oy:oy + h, ox:ox + w]


def _blur(x: np.ndarray, sigma: float) -> np.ndarray:
    if cv2 is not None:
        return cv2.GaussianBlur(x, (0, 0), sigma, borderType=cv2.BORDER_REFLECT)
    k = max(1, int(round(sigma)))          # 폴백: 박스 근사
    for _ in range(3):
        x = (np.roll(x, k, 0) + np.roll(x, -k, 0) + np.roll(x, k, 1) + np.roll(x, -k, 1) + x) / 5.0
    return x


def _down(x: np.ndarray, f: int) -> np.ndarray:
    return x[::f, ::f]


def _up(x: np.ndarray, size) -> np.ndarray:
    h, w = size
    if cv2 is not None:
        return cv2.resize(x, (w, h), interpolation=cv2.INTER_LINEAR)
    im = Image.fromarray(np.clip(x, 0, 1).astype(np.float32), mode="F").resize((w, h), Image.BILINEAR)
    return np.asarray(im, dtype=np.float32)


# ------------------------------------------------------------------- primitives
def to_float(im: Image.Image) -> np.ndarray:
    return (np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0)


def to_pil(x: np.ndarray) -> Image.Image:
    return Image.fromarray((np.clip(x, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8))


def halation(x: np.ndarray, amt: float = 0.22, threshold: float = 0.60,
             tint=(1.0, 0.42, 0.30)) -> np.ndarray:
    """밝은 영역이 주변으로 번지며 따뜻하게 달아오르는 필름의 헐레이션."""
    if amt <= 0:
        return x
    h, w = x.shape[:2]
    lum = x @ LUMA
    hi = np.clip(lum - threshold, 0.0, None)
    small = _down(hi, 4)
    b1 = _blur(small, 1.2)
    b2 = _blur(small, 3.0)
    b3 = _blur(_down(hi, 16), 2.0)
    bloom = 0.55 * _up(b1, (h, w)) + 0.30 * _up(b2, (h, w)) + 0.15 * _up(b3, (h, w))
    return x + (amt * bloom)[:, :, None] * np.array(tint, dtype=np.float32)


def chromatic_aberration(x: np.ndarray, px: float = 0.9) -> np.ndarray:
    """원근 색수차: 중심은 그대로, 가장자리에서 R은 바깥, B는 안쪽으로."""
    if px <= 0 or cv2 is None:
        return x
    h, w = x.shape[:2]
    mx, my, nx, ny = _ca_maps(h, w, px)
    out = x.copy()
    out[:, :, 0] = cv2.remap(x[:, :, 0], mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    out[:, :, 2] = cv2.remap(x[:, :, 2], nx, ny, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return out


def tone_curve(x: np.ndarray, lift: float = 0.018, shoulder: float = 0.72,
               gain: float = 1.02, roll: float = 0.06) -> np.ndarray:
    """흑색 리프트 + 소프트 니 숄더 — **흰색은 1.0 그대로 보존**한다.

    tanh 숄더는 화사한 장면에는 예쁘지만, 흰색을 0.86 까지 깎아 **한글 타이포가
    회색으로 죽는다**(2026-12-01 실측 비교에서 확인). 그래서 흰끌에서 0으로
    수렴하는 다항 롤오프를 쓴다( knee~1 구간만 눌리고, 1.0 → 1.0).
    """
    y = x * gain
    if lift:
        y = lift + (1.0 - lift) * y
    knee = float(np.clip(shoulder, 0.4, 0.98))
    t = np.clip((y - knee) / max(1e-6, 1.0 - knee), 0.0, 1.0)
    y = y - roll * (t * t) * (1.0 - t)
    return np.clip(y, 0.0, 1.0)


def _apply_grain(x: np.ndarray, frame: int, amount: float,
                 shadow_weight: float = 0.75) -> np.ndarray:
    """은염 그레인 본체(공개 이름 `grain` 과 분리 — finish() 안에서 이름이 가려지지 않게)."""
    if amount <= 0:
        return x
    h, w = x.shape[:2]
    g = _grain_field(h, w, frame)
    lum = x @ LUMA
    weight = 1.0 - shadow_weight * np.clip(lum, 0, 1)
    return x + (g * weight * amount)[:, :, None]


def grain(x: np.ndarray, frame: int = 0, amount: float = 0.016,
          shadow_weight: float = 0.75) -> np.ndarray:
    """은염 그레인: 어두운 곳이 거칠고 밝은 곳은 깨끗하다(휘도 가중)."""
    return _apply_grain(x, frame, amount, shadow_weight)


def patina(x: np.ndarray, frame: int = 0, amount: float = 0.6) -> np.ndarray:
    """테이프 파티나: 색차 소프트닝 + 라인 지터 + 스캔라인."""
    if amount <= 0 or cv2 is None:
        return x
    ycc = cv2.cvtColor((np.clip(x, 0, 1) * 255).astype(np.uint8), cv2.COLOR_RGB2YCrCb)
    y, cr, cb = cv2.split(ycc)
    h, w = y.shape[:2]
    f = 2    # 색차만 낮은 해상도로 흐리게(테이프의 색 번짐), 루마는 그대로
    cr_s = _blur(cr[::f, ::f].astype(np.float32), 1.6)
    cb_s = _blur(cb[::f, ::f].astype(np.float32), 1.6)
    cr = (1 - amount) * cr.astype(np.float32) + amount * _up(cr_s, (h, w))
    cb = (1 - amount) * cb.astype(np.float32) + amount * _up(cb_s, (h, w))
    jitter = ((frame * 7) % 3) - 1        # 8행 묶음마다 색차 ±1px (스캔 헤드 흔들림)
    if jitter:
        cr = np.roll(cr, jitter, axis=1)
    rows = np.arange(h, dtype=np.float32)
    scan = 1.0 - 0.008 * (0.5 + 0.5 * np.sin(rows * math.pi / 2.0 + frame * 0.7))
    y = y.astype(np.float32) * scan[:, None]
    out = cv2.cvtColor(cv2.merge([y.astype(np.uint8), cr.astype(np.uint8), cb.astype(np.uint8)]),
                       cv2.COLOR_YCrCb2RGB)
    return out.astype(np.float32) / 255.0


# ------------------------------------------------------------------------ entry
def selected_mode(default: str | None = None) -> str:
    """마감 등급 선택. `SHORTS_FINISH` = full | lite | off (기본 full)."""
    v = (os.environ.get("SHORTS_FINISH") or "").strip().lower()
    if v in MODES:
        return v
    return default or "full"


def finish(im: Image.Image, seed: int = 0, grain: float = 1.6, mode: str | None = None,
           frame: int | None = None, hal: float = 0.22, ca_px: float = 0.9,
           lift: float = 0.018, shoulder: float = 0.72, patina_amt: float = 0.6,
           vignette: float = 0.10) -> Image.Image:
    """마감 1회. mode = full | lite | off.

    `seed`/`grain` 은 motion.grade() 가 넘기는 값이다(호출 계약 유지). `grain` 은 0~255
    스케일의 진폭(1.6 = 기존 템플릿과 같은 세기)이며 내부 0~1 진폭으로 환산한다.
    `frame` 을 주면 그레인/파티나의 시간 변조 기준으로 쓴다(없으면 seed).
    """
    mode = mode or selected_mode()
    if mode == "off":
        return im
    f = int(seed if frame is None else frame)
    g = float(np.clip(grain, 0.0, 20.0)) / 100.0
    x = to_float(im)
    if mode == "lite":
        x = halation(x, max(0.10, hal * 0.65), threshold=0.66)
        x = tone_curve(x, 0.0, max(shoulder, 0.8), 1.0)
        x = _apply_grain(x, f, g * 0.6)
        return to_pil(x)
    x = halation(x, hal)
    x = chromatic_aberration(x, ca_px)
    x = tone_curve(x, lift, shoulder)
    x = patina(x, f, patina_amt)
    x = _apply_grain(x, f, g)
    if vignette:
        x = x * _vignette(x.shape[0], x.shape[1], vignette)
    return to_pil(x)


def finish_lite(im: Image.Image, frame: int = 0, hal: float = 0.14,
                shoulder: float = 0.8, grain_amt: float = 0.009) -> Image.Image:
    """합성 프레임(타입·캡션 위)용 경량 마감: 헐레이션+숄더+그레인만."""
    x = to_float(im)
    x = halation(x, hal, threshold=0.66)
    x = tone_curve(x, 0.0, shoulder, 1.0)
    x = _apply_grain(x, frame, grain_amt)
    return to_pil(x)


# ----------------------------------------------------------------------- bench
def _synth(h: int = 1920, w: int = 1080) -> Image.Image:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    x = np.stack([
        0.5 + 0.4 * np.sin(xx / 120.0),
        0.45 + 0.35 * np.cos(yy / 90.0),
        0.35 + 0.3 * np.sin((xx + yy) / 200.0),
    ], axis=2)
    return to_pil(x)


def bench(h: int = 1920, w: int = 1080, reps: int = 3) -> dict:
    im = _synth(h, w)
    x = to_float(im)
    steps = {
        "halation": lambda: halation(x, 0.22),
        "ca": lambda: chromatic_aberration(x, 0.9),
        "tone": lambda: tone_curve(x),
        "patina": lambda: patina(x, 3),
        "grain": lambda: grain(x, 3),
        "finish_full": lambda: finish(im, 3, mode="full"),
        "finish_lite": lambda: finish(im, 3, mode="lite"),
    }
    out = {"size": f"{w}x{h}", "reps": reps, "ms": {}}
    for name, fn in steps.items():
        fn()  # warm caches
        ts = []
        for _ in range(reps):
            t0 = time.perf_counter()
            fn()
            ts.append((time.perf_counter() - t0) * 1000)
        out["ms"][name] = round(min(ts), 1)
    return out


if __name__ == "__main__":
    import argparse
    import json

    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", action="store_true")
    ap.add_argument("--src", help="입력 이미지")
    ap.add_argument("--out", help="출력 이미지")
    ap.add_argument("--mode", default="full", choices=MODES)
    a = ap.parse_args()
    if a.bench:
        print(json.dumps(bench(), ensure_ascii=False, indent=1))
    if a.src:
        src = Image.open(a.src).convert("RGB")
        res = finish(src, 1, mode=a.mode)
        res.save(a.out or "finish35_out.png")
        print("saved", a.out or "finish35_out.png")
