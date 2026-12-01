"""Camera-motion primitives for the Shorts Studio renderer.

The look that reads as "higgsfield-grade" on a phone is not a 3D model: it is a
still frame moved like a camera, cut on a beat, with type locked to the
narration. This module supplies the moves as data (presets) and one sampler that
draws any of them as an affine transform with sub-frame motion blur.

Presets are intentionally few and named after how they feel, because the writer
agent picks one by name from `presets.json`.

Typography rule (2026-12-01 수리): **글자는 카메라 밖에서 그린다.** 카메라 프리셋은
소스를 최대 13 % 확대하며 잘라내므로, 카드 이미지 안에 글자를 구워 넣으면 좌우가
잘린다(실사고). 그래서 카드 플레이트는 그림만 담고, 모든 텍스트는 이 모듈의
`kinetic_type`/`caption_band` 가 프레임 위에 직접 얹는다. 여백은 좌우 최소
`MARGIN`(80 px)을 지키고, 한 글자도 프레임 밖으로 나가지 않는다.
"""
from __future__ import annotations

import math
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from studio import finish35

W, H = 1080, 1920

MARGIN = 80                 # 좌우 최소 여백 — 이 값 아래로는 어떤 글자도 내려가지 않는다
LINE_H = 1.18               # Pretendard Black 한글 행간(받침·내림자까지 겹치지 않는 값)
SAFE_BOTTOM = 1459          # universal 안전영역 하단(플랫폼 UI 가 덮는 구간 위)
KICKER_Y = 190              # 헤더 존(키커·배지) 고정 y — 모든 컷에서 같은 자리

# --- 1080x1920 세로 쇼츠 '황금비' 존 (2026-12-01 재조정) ----------------------
# 글자가 화면을 지배하면 제품이 주인공이 아니게 된다(존 님 지적: "글자가 너무 비율이
# 안 맞다"). 그래서 세로 화면을 세 존으로 고정하고, 존 밖으로 글자가 나가지 못하게 한다.
#   TOP_ZONE     (110~412)  키커·가격 배지·헤드라인(2줄·54~64 px)
#   PRODUCT_ZONE (430~1330) 제품 카드 — 이 구간에는 어떤 글자도 얹지 않는다(0 px)
#   CAPTION_TOP  (1352~)    자막(2줄·44~50 px), 쇼츠 UI 버튼 위
TOP_ZONE = (110, 412)
PRODUCT_ZONE = (430, 1330)
CAPTION_TOP = 1352

# Type is set in Pretendard (SIL Open Font License 1.1) — the two weights the
# channel uses. SHORTS_FONT_DIR overrides for a system font install.
FONT_DIR = os.environ.get(
    "SHORTS_FONT_DIR",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "fonts"),
)
if not os.path.isdir(FONT_DIR):
    # 저장소 밖 실행(예: 스크립트를 다른 데서 import)에서만 쓰는 마지막 수단.
    for cand in ("/usr/share/fonts/truetype/pretendard", "/usr/share/fonts/opentype/pretendard",
                 "/usr/local/share/fonts"):
        if os.path.isdir(cand) and any(f.startswith("Pretendard-") for f in os.listdir(cand)):
            FONT_DIR = cand
            break
    else:
        raise RuntimeError(
            "Pretendard 서체를 찾을 수 없습니다: SHORTS_FONT_DIR 를 지정하거나 "
            f"{os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}/assets/fonts 를 유지하세요.")

PRESETS = {
    # name:        zoom start, zoom end, pan (x,y) start, pan end, rotation deg, shake, shutter
    "push_in":     dict(z0=1.00, z1=1.09, p0=(0.0, 0.0), p1=(0.0, -0.015), rot=0.0,  shake=0.0, shutter=0.0),
    "pull_out":    dict(z0=1.10, z1=1.00, p0=(0.0, 0.01), p1=(0.0, 0.0),   rot=0.0,  shake=0.0, shutter=0.0),
    "crash_zoom":  dict(z0=1.00, z1=1.30, p0=(0.0, 0.0),  p1=(0.0, -0.04), rot=-0.6, shake=0.0, shutter=1.8, ease="out"),
    "whip_pan":    dict(z0=1.06, z1=1.06, p0=(-0.10, 0.0), p1=(0.10, 0.0), rot=0.0,  shake=0.0, shutter=2.4, ease="inout"),
    "dolly_right": dict(z0=1.04, z1=1.05, p0=(-0.05, 0.0), p1=(0.05, 0.0), rot=0.0,  shake=0.0, shutter=0.0),
    "parallax_u":  dict(z0=1.02, z1=1.06, p0=(0.0, 0.02),  p1=(0.0, -0.02), rot=0.0,  shake=0.0, shutter=0.0),
    "handheld":    dict(z0=1.03, z1=1.04, p0=(0.0, 0.0),   p1=(0.0, 0.0),   rot=0.4,  shake=1.6, shutter=0.9),
}

# readable aliases used by pilot/stories.json
ALIASES = {"parallax_l": "whip_pan", "screen_scroll": "push_in", "focus_shift": "push_in"}


def _ease(t: float, kind: str = "inout") -> float:
    t = min(1.0, max(0.0, t))
    if kind == "out":
        return 1 - (1 - t) ** 3
    if kind == "in":
        return t ** 3
    return 0.5 - 0.5 * math.cos(math.pi * t)


class Camera:
    """A still frame moved by one preset; call .frame(p) for p in 0..1."""

    def __init__(self, img: Image.Image, preset: str = "push_in", seed: int = 0,
                 overscan: float = 1.14, max_zoom: float | None = None):
        self.im = img.convert("RGB")
        self.p = PRESETS.get(preset) or PRESETS[ALIASES.get(preset, "push_in")]
        self.rng = np.random.RandomState(seed)
        self.overscan = overscan
        # 카드 플레이트처럼 가장자리에 헤더(키커·배지)가 있는 소스는 확대를 제한한다:
        # z 만큼 확대하면 상하 (H*overscan - H/z)/2 px 이 잘려 나간다.
        self.max_zoom = max_zoom
        self.base = max(W / self.im.width, H / self.im.height) * overscan
        # scale the source up once so affine sampling stays cheap
        tw, th = int(self.im.width * self.base) + 2, int(self.im.height * self.base) + 2
        self.big = self.im.resize((tw, th), Image.LANCZOS)
        self.scale = self.base

    @property
    def name(self) -> str:
        return self.p

    def _affine(self, p: float) -> tuple[float, float, float, float, float, float]:
        pr = self.p
        e = _ease(p, pr.get("ease", "inout"))
        z = pr["z0"] + (pr["z1"] - pr["z0"]) * e
        if self.max_zoom:
            z = min(z, self.max_zoom)
        px = pr["p0"][0] + (pr["p1"][0] - pr["p0"][0]) * e
        py = pr["p0"][1] + (pr["p1"][1] - pr["p0"][1]) * e
        rot = pr["rot"] * math.pi / 180 * e
        if pr["shake"]:
            px += float(self.rng.normal(0, 0.0016)) * pr["shake"]
            py += float(self.rng.normal(0, 0.0016)) * pr["shake"]
            rot += float(self.rng.normal(0, 0.0006)) * pr["shake"]
        # map output pixel -> source pixel
        s = 1.0 / z
        ca, sa = math.cos(rot) * s, math.sin(rot) * s
        cx, cy = self.big.width / 2, self.big.height / 2
        a, b = ca, -sa
        d, ee = sa, ca
        c = cx - (a * (W / 2 + px * W) + b * (H / 2 + py * H))
        f = cy - (d * (W / 2 + px * W) + ee * (H / 2 + py * H))
        return (a, b, c, d, ee, f)

    def crop_px(self, p: float = 1.0) -> tuple[int, int]:
        """이 프레임이 잘라내는 좌우 여백(px). 플레이트 안전영역 계산에 쓴다."""
        pr = self.p
        e = _ease(p, pr.get("ease", "inout"))
        z = pr["z0"] + (pr["z1"] - pr["z0"]) * e
        px = abs(pr["p0"][0] + (pr["p1"][0] - pr["p0"][0]) * e)
        left = (self.big.width - W / z) / 2 - px * W * 0.5
        return max(0, int(round(left))), max(0, int(round(abs(px) * W)))

    def frame(self, p: float, seconds_per_frame: float = 1 / 30) -> Image.Image:
        """One output frame, motion-blurred along the move for this frame."""
        shutter = self.p.get("shutter", 0.6)
        if shutter < 0.9:
            return self.big.transform((W, H), Image.AFFINE, self._affine(p),
                                      resample=Image.BILINEAR)
        # two extra sub-samples inside the shutter window, averaged
        acc = np.zeros((H, W, 3), dtype=np.float32)
        n = 2
        dp = seconds_per_frame * shutter / 2 / 2  # half-shutter, divided by duration proxy
        for k in range(n):
            off = (k / (n - 1) - 0.5) * dp * 8
            im = self.big.transform((W, H), Image.AFFINE, self._affine(min(1.05, max(-0.05, p + off))),
                                    resample=Image.BILINEAR)
            acc += np.asarray(im, dtype=np.float32)
        acc /= n
        return Image.fromarray(acc.clip(0, 255).astype(np.uint8))


# --------------------------------------------------------------------- grade
_VIGNETTE = None


def _vignette() -> np.ndarray:
    global _VIGNETTE
    if _VIGNETTE is None:
        yy, xx = np.mgrid[0:H, 0:W]
        r = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
        _VIGNETTE = (1 - 0.28 * np.clip((r - 0.55) / 0.75, 0, 1) ** 1.5).astype(np.float32)
    return _VIGNETTE


_FINISH: dict = {}
_NOISE = None


def _finish_tables(bottom: float, start: float = 0.0):
    """Contrast + vignette + bottom scrim folded into one multiply-add.

    `start` is where the scrim begins as a fraction of height, so a device mock
    in the top half is not dimmed before the copy band.
    """
    key = (round(bottom, 3), round(start, 3))
    if key not in _FINISH:
        vig = _vignette()                                  # (H, W)
        t = np.arange(H, dtype=np.float32) / H
        ramp = np.clip((t - start) / max(1e-6, 1.0 - start), 0.0, 1.0)
        scrim = (1.0 - bottom * ramp)[:, None]              # (H, 1)
        base = vig * scrim                                  # (H, W)
        k = (base * 1.045)[:, :, None]                      # (H, W, 1)
        b = ((128.0 - 128.0 * 1.045) * base)[:, :, None]
        _FINISH[key] = (k.astype(np.float32), b.astype(np.float32))
    return _FINISH[key]


def grade(im: Image.Image, grain: float = 0.0, seed: int = 0, bottom: float = 0.0,
          start: float = 0.0, film: str | None = None) -> Image.Image:
    """One-pass finish: contrast, vignette, bottom scrim (from `start`), 35mm, grain.

    Processed in row bands so peak memory stays ~1 frame instead of five, which
    matters when the render farm also runs ffmpeg on the same box.

    `film` selects the optical finish (`studio.finish35`): full | lite | off.
    None → SHORTS_FINISH 환경변수(기본 full). 필름 마감을 켜면 그레인은 그쪽이
    휘도 가중으로 넣으므로 여기서는 넣지 않는다(이중 그레인 방지).
    """
    if film is None:
        # 공장은 편당 900~1,100 프레임을 3~4분 안에 내야 한다. 실측(이 박스, 1080x1920)
        # off 176 ms / lite 333 ms / full 484 ms per frame → 기본은 lite,
        # SHORTS_FINISH=full 로 5단 전부(CA·파티나·비네트)를 켠다.
        film = finish35.selected_mode("lite")
    k, b = _finish_tables(bottom, start)
    a = np.asarray(im, dtype=np.uint8)
    out = np.empty((H, W, 3), dtype=np.uint8)
    band = 512
    buf = np.empty((band, W, 3), dtype=np.float32)
    o8 = np.empty((band, W, 3), dtype=np.uint8)
    use_grain = grain and film == "off"
    noise = _noise_band(seed, band, W) if use_grain else None  # [upgrade]
    for y in range(0, H, band):
        h = min(band, H - y)
        blk = buf[:h]
        np.multiply(a[y:y + h], k[y:y + h], out=blk, dtype=np.float32)
        blk += b[y:y + h]
        if use_grain:
            blk += noise[:h] * grain
        np.clip(blk, 0, 255, out=blk)
        o8[:h] = blk.astype(np.uint8)
        out[y:y + h] = o8[:h]
    graded = Image.fromarray(out)
    if film != "off":
        graded = finish35.finish(graded, seed=seed, grain=max(1.6, grain * 1.5), mode=film)
    return graded


_NOISE_CACHE: dict = {}


def _noise_tile(seed: int) -> np.ndarray:
    """96x54 grain tile (cached). Full-frame float caches cost ~200 MB."""  # [upgrade]
    key = seed % 8
    if key not in _NOISE_CACHE:
        rng = np.random.RandomState(key)
        _NOISE_CACHE[key] = rng.normal(0, 1, (96, 54, 1)).astype(np.float32)
    return _NOISE_CACHE[key]


def _noise_band(seed: int, h: int, w: int) -> np.ndarray:
    tile = _noise_tile(seed)
    ry, rx = int(np.ceil(h / tile.shape[0])), int(np.ceil(w / tile.shape[1]))
    return np.tile(tile, (ry, rx, 3))[:h, :w]


# ---------------------------------------------------------------------- type
_fonts: dict = {}


def font(weight: str, size: int):
    key = (weight, int(size))
    if key not in _fonts:
        _fonts[key] = ImageFont.truetype(os.path.join(FONT_DIR, f"Pretendard-{weight}.otf"),
                                         int(size))
    return _fonts[key]


_PROBE = ImageDraw.Draw(Image.new("RGB", (8, 8)))


def text_w(s: str, f) -> float:
    return _PROBE.textlength(s, font=f)


def _split_word(word: str, f, max_w: int) -> list[str]:
    """한 어절이 폭을 넘을 때만 글자 단위로 쪼갠다."""
    parts, cur = [], ""
    for ch in str(word):
        if cur and text_w(cur + ch, f) > max_w:
            parts.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        parts.append(cur)
    return parts


def wrap_paragraph(para: str, f, max_w: int) -> list[str]:
    """어절(공백) 단위 줄바꿈 — 한국어는 어절 중간에서 끊으면 읽기가 나빠진다."""
    lines, cur = [], ""
    for word in str(para).split():
        cand = f"{cur} {word}" if cur else word
        if text_w(cand, f) <= max_w:
            cur = cand
            continue
        if cur:
            lines.append(cur)
        if text_w(word, f) <= max_w:
            cur = word
        else:
            parts = _split_word(word, f, max_w)
            lines.extend(parts[:-1])
            cur = parts[-1]
    if cur:
        lines.append(cur)
    return lines


_FIT_CACHE: dict = {}


def head_layout(head, size: int, max_width: int | None = None, max_lines: int = 3,
                min_size: int | None = None):
    """헤드라인을 (줄 목록, 실제 폰트 크기, 폰트) 로 맞춘다.

    어절 단위로 줄을 바꾸고, 3줄(또는 주어진 줄 수)을 넘으면 폰트를 줄여 다시 맞춘다.
    폭을 넘는 줄이 하나라도 남으면 한 번 더 줄인다 — "한 글자도 잘리지 않는다"가 계약.
    프레임마다 호출되므로 결과를 캐시한다.
    """
    head = [str(h) for h in (head or [""])]
    max_width = int(max_width or (W - MARGIN * 2))
    floor = int(min_size if min_size is not None else max(24, size * 0.48))
    key = (tuple(head), int(size), max_width, int(max_lines), floor)
    if key in _FIT_CACHE:
        return _FIT_CACHE[key]
    lines, s, f = head, int(size), font("Black", int(size))
    for s in range(int(size), floor - 1, -2):
        f = font("Black", s)
        lines = []
        for para in head:
            lines.extend(wrap_paragraph(para, f, max_width))
        if len(lines) <= max_lines and all(text_w(ln, f) <= max_width for ln in lines):
            break
    _FIT_CACHE[key] = (lines, s, f)
    return _FIT_CACHE[key]


def _fit_head(head, size: int, max_width: int, max_lines: int = 3):
    return head_layout(head, size, max_width, max_lines)


def kinetic_type(kicker: str, head: list[str], p: float, accent=(255, 214, 64),
                 y: int = 1180, head_size: int = 92, kicker_size: int = 40,
                 bottom: int | None = None, badge: str = "", footer: str = "",
                 zone: str = "bottom", max_lines: int = 3) -> Image.Image:
    """Transparent type layer: kicker, headline revealed by eojeol, optional badge.

    Reveal is driven by the narration clock (p), so type lands on the syllable
    instead of sliding in decoratively -- the single biggest 'cheap vs premium'
    tell in short-form.

    `bottom` is the top of the caption band (or the safe-area bottom): the block
    never grows past it, so the headline can't be covered by the caption. All
    lines are measured after wrapping, so nothing leaves the 80 px margins.

    `zone="top"` 는 제품 카드 편의 상단 존 배치다: 헤드라인 블록(+액센트 바)이
    TOP_ZONE 안에서 끝나고, 중앙 제품 존(430~)으로 절대 내려가지 않는다. 그래서
    카드 위에 글자가 한 픽셀도 얹히지 않는다(2026-12-01 황금비 재조정).
    """
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    accent = tuple(accent)[:3]

    # 글자 획(stroke)이 여백 밖으로 삐져나가지 않도록 6 px 안쪽에서 시작한다
    inset = 6
    lines, hs, fh = head_layout(head, head_size, W - (MARGIN + inset) * 2, max_lines=max_lines)
    line_h = int(round(hs * LINE_H))
    block_h = line_h * max(1, len(lines))
    bar_h = 8
    total_h = block_h + 26

    if zone == "top":
        # 상단 존 고정: 키커 줄 아래에서 시작하고 블록 끝(+바)이 412 px 를 넘지 않는다.
        lo = KICKER_Y + int(kicker_size * 1.8)
        y = max(lo, min(int(y), TOP_ZONE[1] - total_h))
    else:
        limit = (bottom if bottom is not None else SAFE_BOTTOM) - 8
        y = min(int(y), limit - total_h)
        y = max(y, KICKER_Y + 150)

    # 헤더 존(고정): 좌상단 액센트 바 + 키커, 우상단 가격 배지 — 본문 텍스트와 분리
    # 해서 어떤 비트에서도 같은 자리에 선다.
    if kicker:
        fk = font("Bold", kicker_size)
        kp = min(1.0, max(0.0, (p - 0.02) / 0.18))
        if kp > 0:
            bar_h_ = int(kicker_size * 1.55)
            d.rounded_rectangle([MARGIN, KICKER_Y, MARGIN + 12, KICKER_Y + bar_h_], radius=6,
                                fill=accent + (int(240 * kp),))
            lines_k = wrap_paragraph(kicker, fk, W - MARGIN * 2 - 40)[:1]
            d.text((MARGIN + 32, KICKER_Y + int(kicker_size * 0.22)), lines_k[0], font=fk,
                   fill=(226, 232, 240, int(215 * kp)),
                   stroke_width=2, stroke_fill=(0, 0, 0, int(120 * kp)))

    if badge:
        bf = font("Black", max(30, int(kicker_size * 0.92)))
        pad_x, pad_y = 22, 12
        tw = text_w(badge, bf)
        bw_ = tw + pad_x * 2
        bh_ = int(kicker_size * 0.92) + pad_y * 2
        box = [W - MARGIN - bw_, KICKER_Y - 4, W - MARGIN, KICKER_Y - 4 + bh_]
        d.rounded_rectangle(box, radius=bh_ // 2, fill=tuple(int(c * 0.20) for c in accent) + (210,),
                            outline=accent + (235,), width=2)
        d.text((box[0] + pad_x, box[1] + pad_y - 3), badge, font=bf, fill=accent + (255,))

    words = [w for line in lines for w in line.split()]
    total = max(1, len(words))
    shown = int(round(total * min(1.0, p / 0.6)))
    stroke = max(3, hs // 16)
    i = 0
    cy = y
    for line in lines:
        x = MARGIN + inset
        for w in line.split():
            a = 255 if i < shown else 0
            if a:
                rise = 0 if i < shown - 1 else int(10 * max(0.0, 1 - (p - 0.55) / 0.12))
                d.text((x, cy + rise + 5), w, font=fh, fill=(0, 0, 0, 150),
                       stroke_width=stroke, stroke_fill=(0, 0, 0, 150))
                d.text((x, cy + rise), w, font=fh, fill=(255, 255, 255, a),
                       stroke_width=stroke, stroke_fill=(8, 10, 14, 235))
            x += text_w(w + " ", fh)
            i += 1
        cy += line_h

    # accent bar grows with the reveal (짧게 유지 — 넓은 막대는 싸구려로 읽힌다)
    by = y + block_h + 10 if lines else y
    bar_max = min(260, W - MARGIN * 2)
    bw = int(bar_max * min(1.0, max(0.0, (p - 0.1) / 0.6))) if lines else 0
    if bw > 0:
        d.rounded_rectangle([MARGIN, by, MARGIN + bw, by + bar_h], radius=bar_h // 2,
                            fill=accent + (240,))

    if footer:
        # 대가성 고지 같은 법정 문구 — 자막 밴드 아래, 쇼츠 UI 위(1574)에 둔다
        ff = font("Bold", 26)
        flines = wrap_paragraph(footer, ff, W - MARGIN * 2)[:2]
        for i, ln in enumerate(flines):
            d.text((MARGIN, 1476 + i * 32), ln, font=ff, fill=(176, 182, 194, 220),
                   stroke_width=2, stroke_fill=(0, 0, 0, 140))
    return layer


def crossfade(a: Image.Image, b: Image.Image, k: float) -> Image.Image:
    return Image.blend(a, b, min(1.0, max(0.0, k)))


BG = (13, 15, 20)


def place_capture(screen: Image.Image, width_frac: float = 0.62, top_frac: float = 0.055) -> Image.Image:
    """Seat a 1080x1920 app capture on the brand canvas.

    A product demo has to show the product: full-bleed captures get covered by
    headline type and the screen stops being evidence. Here the capture keeps
    its own pixels at 88 % width, top-aligned at 8 % height, leaving a clean
    band at the bottom for copy -- the layout used by every premium app ad.
    """
    canvas = Image.new("RGB", (W, H), BG)
    tw = int(W * width_frac)
    th = int(screen.height * tw / screen.width)
    sc = screen.resize((tw, th), Image.LANCZOS)
    x = (W - tw) // 2
    y = int(H * top_frac)
    # soft drop shadow so the screen reads as an object, not a crop
    shadow = Image.new("RGBA", (tw + 60, th + 60), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([30, 34, tw + 30, th + 30], 26, fill=(0, 0, 0, 170))
    shadow = shadow.filter(ImageFilter.GaussianBlur(22))
    canvas.paste(shadow, (x - 30, y - 30), shadow)
    canvas.paste(sc, (x, y))
    return canvas


# [upgrade] ---- camera moves the top-10 apps ship as one-tap presets
PRESETS.update({
    "dolly_zoom": dict(z0=1.00, z1=1.16, p0=(0.0, 0.0), p1=(0.0, 0.0), rot=0.0,
                       shake=0.0, shutter=0.0, ease="inout"),
    "tilt_up":    dict(z0=1.06, z1=1.08, p0=(0.0, 0.035), p1=(0.0, -0.035), rot=0.0,
                       shake=0.0, shutter=0.0, ease="inout"),
    "sway_left":  dict(z0=1.05, z1=1.06, p0=(0.0, 0.0), p1=(0.0, 0.0), rot=-0.9,
                       shake=0.7, shutter=0.8, ease="inout"),
    # [retention] 첫 0.4초에 붙는 스냅 푸시 — 이징을 뒤로 몰아 시작이 빠르다
    "snap_push":  dict(z0=1.10, z1=1.00, p0=(0.0, 0.0), p1=(0.0, 0.0), rot=0.0,
                       shake=0.0, shutter=0.6, ease="out"),})


# ------------------------------------------------------------- karaoke captions
def word_times(text: str):
    """(char_start, char_end, t0, t1) per word, weighted by spoken length."""
    words = text.split()
    total = sum(len(w) + 1 for w in words) or 1
    out, t, pos = [], 0.0, 0
    for w in words:
        share = (len(w) + 1) / total
        out.append((pos, pos + len(w), t, t + share))
        t += share
        pos += len(w) + 1
    return out


def caption_layout(caption: str, size: int = 60, max_w: int | None = None, max_lines: int = 3):
    """캡션 줄/폰트 — fit_head 와 같은 규칙(어절 우선, 넘으면 축소)."""
    max_w = int(max_w or (W - MARGIN * 2))
    return head_layout([caption], size, max_w, max_lines, min_size=max(34, int(size * 0.72)))


def caption_box(caption: str, head_size: int = 64, y: int = 1540,
                max_w: int | None = None, margin: int = MARGIN, max_lines: int = 3):
    lines, s, fh = caption_layout(caption, head_size, max_w, max_lines)
    h = int(round(s * LINE_H)) * max(1, len(lines))
    return (margin, y, W - margin, y + h)


def _word_owner(lines: list[str], src_words: list[str]) -> list[list[int]]:
    """줄별 단어가 원본 몇 번째 단어인지 — 어절 쪼김(head_layout 이 긴 어절을 자를 때)도 추적."""
    owners: list[list[int]] = []
    i, consumed = 0, 0
    for line in lines:
        row = []
        for w in line.split():
            row.append(min(i, len(src_words) - 1))
            consumed += len(w)
            if i < len(src_words) - 1 and consumed >= len(src_words[i]):
                i += 1
                consumed = 0
        owners.append(row)
    return owners


def kinetic_subtitle(caption: str, p: float, accent=(255, 214, 64),
                     y: int = 1540, size: int = 64, max_w: int | None = None,
                     stroke: int = 6, max_lines: int = 3) -> Image.Image:
    """Whole phrase visible, the word being spoken lit up in the accent color.

    한 가지 크기만 쓴다: 단어마다 폰트 크기를 바꾸면 폭이 흔들려 줄이 넘치고,
    PIL 폰트 캐시가 단어 수만큼 늘어나 렌더가 OOM 으로 죽는다(2026-11-30 실사고).
    """
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    src = caption.split()
    if not src:
        return layer
    lines, s, fh = caption_layout(caption, size, max_w, max_lines)
    owners = _word_owner(lines, src)
    timing = word_times(caption)
    p = min(1.0, max(0.0, p))
    active = 0
    for i, (_, _, t0, _t1) in enumerate(timing):
        if t0 <= p:
            active = i
    stroke = max(3, int(s * 0.09))
    cy = y
    line_h = int(round(s * LINE_H))
    for li, line in enumerate(lines):
        line_words = line.split()
        width = sum(text_w(w + " ", fh) for w in line_words)
        x = max(MARGIN, (W - int(width)) // 2)      # 캡션은 가운데 정렬이 읽기 좋다
        for wi, w in enumerate(line_words):
            idx = owners[li][wi]
            seen = p >= timing[idx][2] - 1e-6
            hot = seen and idx == active
            fill = (255, 255, 255, 255 if seen else 120)
            if hot:
                fill = tuple(accent) + (255,)
            d.text((x, cy + 4), w, font=fh, fill=(0, 0, 0, 165),
                   stroke_width=stroke, stroke_fill=(0, 0, 0, 165))
            d.text((x, cy), w, font=fh, fill=fill,
                   stroke_width=stroke, stroke_fill=(6, 8, 12, 225))
            x += int(text_w(w + " ", fh))
        cy += line_h
    return layer


def caption_band(caption: str, p: float, accent=(255, 214, 64), y: int = 1540,
                 size: int = 64, max_w: int | None = None, max_lines: int = 3) -> Image.Image:
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    l, t, r, b = caption_box(caption, size, y, max_w, max_lines=max_lines)
    lines, s, _f = caption_layout(caption, size, max_w, max_lines)
    l, r = MARGIN - 18, W - MARGIN + 18
    ImageDraw.Draw(layer).rounded_rectangle([l, t - 12, r, b + 12], 18, fill=(0, 0, 0, 118))
    return Image.alpha_composite(layer, kinetic_subtitle(caption, p, accent, y, size, max_w,
                                                        max_lines=max_lines))
