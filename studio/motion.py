"""Camera-motion primitives for the Shorts Studio renderer.

The look that reads as "higgsfield-grade" on a phone is not a 3D model: it is a
still frame moved like a camera, cut on a beat, with type locked to the
narration. This module supplies the moves as data (presets) and one sampler that
draws any of them as an affine transform with sub-frame motion blur.

Presets are intentionally few and named after how they feel, because the writer
agent picks one by name from `presets.json`.
"""
from __future__ import annotations

import math
import os

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

W, H = 1080, 1920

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
                 overscan: float = 1.14):
        self.im = img.convert("RGB")
        self.p = PRESETS.get(preset) or PRESETS[ALIASES.get(preset, "push_in")]
        self.rng = np.random.RandomState(seed)
        self.overscan = overscan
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
          start: float = 0.0) -> Image.Image:
    """One-pass finish: contrast, vignette, bottom scrim (from `start`), grain.

    Processed in row bands so peak memory stays ~1 frame instead of five, which
    matters when the render farm also runs ffmpeg on the same box.
    """
    k, b = _finish_tables(bottom, start)
    a = np.asarray(im, dtype=np.uint8)
    out = np.empty((H, W, 3), dtype=np.uint8)
    band = 512
    buf = np.empty((band, W, 3), dtype=np.float32)
    o8 = np.empty((band, W, 3), dtype=np.uint8)
    noise = _noise_band(seed, band, W) if grain else None # [upgrade]
    for y in range(0, H, band):
        h = min(band, H - y)
        blk = buf[:h]
        np.multiply(a[y:y + h], k[y:y + h], out=blk, dtype=np.float32)
        blk += b[y:y + h]
        if grain:
            blk += noise[:h] * grain
        np.clip(blk, 0, 255, out=blk)
        o8[:h] = blk.astype(np.uint8)
        out[y:y + h] = o8[:h]
    return Image.fromarray(out)


_NOISE_CACHE: dict = {}


def _noise_tile(seed: int) -> np.ndarray:
    """96x54 grain tile (cached). Full-frame float caches cost ~200 MB."""# [upgrade]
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
    key = (weight, size)
    if key not in _fonts:
        _fonts[key] = ImageFont.truetype(os.path.join(FONT_DIR, f"Pretendard-{weight}.otf"), size)
    return _fonts[key]


_FIT_CACHE: dict = {}


def _fit_head(head, size: int, max_width: int, max_lines: int = 3):
    """헤드라인을 화면 폭에 맞춘다 — 한국어 문장은 공백이 적어 넘치는 일이 잦다.

    글자 단위로 줄바꿈하고, 3줄을 넘으면 폰트를 줄여 다시 맞춘다. 결과는 캐시(프레임마다 호출됨).
    """
    key = (tuple(head), int(size), int(max_width))
    if key in _FIT_CACHE:
        return _FIT_CACHE[key]
    s = int(size)
    lines: list[str] = []
    f = font("Black", s)
    for s in range(int(size), max(20, int(size * 0.45)), -2):
        f = font("Black", s)
        lines = []
        for raw in head:
            cur = ""
            for ch in str(raw):
                if f.getlength(cur + ch) <= max_width or not cur:
                    cur += ch
                else:
                    lines.append(cur)
                    cur = ch
            if cur:
                lines.append(cur)
        if len(lines) <= max_lines:
            break
    _FIT_CACHE[key] = (lines, s, f)
    return _FIT_CACHE[key]


def kinetic_type(kicker: str, head: list[str], p: float, accent=(255, 214, 64),
                 y: int = 1180, head_size: int = 92, kicker_size: int = 40) -> Image.Image:
    """Transparent type layer: kicker, up to 3 headline lines revealed by word.

    Reveal is driven by the narration clock (p), so type lands on the syllable
    instead of sliding in decoratively -- the single biggest 'cheap vs premium'
    tell in short-form.
    """
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    margin = 84

    if kicker:
        fk = font("Bold", kicker_size)
        kp = min(1.0, max(0.0, (p - 0.02) / 0.18))
        if kp > 0:
            d.text((margin, y - int(kicker_size * 2.1)), kicker, font=fk,
                   fill=(255, 255, 255, int(210 * kp)))

    fit_lines, fit_size, fh = _fit_head(head, head_size, W - margin * 2)
    words = [w for line in fit_lines for w in line.split()]
    total = max(1, len(words))
    shown = int(round(total * min(1.0, p / 0.55)))
    i = 0
    for line in fit_lines:
        x = margin
        for w in line.split():
            a = 255 if i < shown else 0
            if a:
                d.text((x, y), w, font=fh, fill=(255, 255, 255, a))
            x += d.textlength(w + " ", font=fh)
            i += 1
        y += int(fit_size * 1.13)

    # accent bar grows with the reveal
    bw = int((W - margin * 2) * min(1.0, p / 0.7))
    if bw > 0:
        d.rectangle([margin, y + 18, margin + bw, y + 26], fill=accent + (235,))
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
})


# [upgrade] ---- karaoke captions (word-synced, the thing viewers judge editors on)
def _fit_words(words, fnt, max_w):
    lines = [[]]
    cur = 0
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    for w in words:
        width = int(probe.textlength(w + " ", font=fnt))
        if lines[-1] and cur + width > max_w:
            lines.append([w])
            cur = width
        else:
            lines[-1].append(w)
            cur += width
    keep = [ln for ln in lines if ln][:3]
    for ln in keep:
        if sum(len(x) + 1 for x in ln) > 0 and len(ln) == 1 and len(ln[0]) > 12:
            pass
    return keep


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


def caption_box(caption: str, head_size: int = 64, y: int = 1540,
                max_w: int = 840, margin: int = 84):
    fh = font("Black", head_size)
    lines = _fit_words(caption.split(), fh, max_w)
    h = int(head_size * 1.22) * max(1, len(lines))
    return (margin, y, margin + max_w, y + h)


def kinetic_subtitle(caption: str, p: float, accent=(255, 214, 64),
                     y: int = 1540, size: int = 64, max_w: int = 840,
                     stroke: int = 6) -> Image.Image:
    """Whole phrase visible, the word being spoken lit up in the accent color."""
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    words = caption.split()
    if not words:
        return layer
    fh = font("Black", size)
    fs = font("Bold", size)
    lines = _fit_words(words, fh, max_w)
    timing = word_times(caption)
    p = min(1.0, max(0.0, p))
    active = 0
    for i, (_, _, t0, t1) in enumerate(timing):
        if t0 <= p:
            active = i
    margin = 84
    cy = y
    flat = 0
    for line in lines:
        x = margin
        for w in line:
            t0, t1 = timing[flat][2], timing[flat][3]
            seen = p >= t0 - 1e-6
            hot = seen and (p < t1 or flat == active)
            # two font sizes only: a per-frame size key made PIL cache a font
            # for every word of every frame and OOM-killed the render
            f = font("Black", size + 4) if hot else fs
            fill = (255, 255, 255, 255 if seen else 90)
            if hot:
                fill = tuple(accent) + (255,)
            d.text((x + 3, cy + 4), w, font=f, fill=(0, 0, 0, 170),
                   stroke_width=stroke, stroke_fill=(0, 0, 0, 170))
            d.text((x, cy), w, font=f, fill=fill,
                   stroke_width=stroke, stroke_fill=(0, 0, 0, 210))
            x += int(d.textlength(w + " ", font=f))
            flat += 1
        cy += int(size * 1.22)
    return layer


def caption_band(caption: str, p: float, accent=(255, 214, 64), y: int = 1540,
                 size: int = 64) -> Image.Image:
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    l, t, r, b = caption_box(caption, size, y)
    ImageDraw.Draw(layer).rounded_rectangle([l - 22, t - 14, r + 22, b + 14], 18,
                                            fill=(0, 0, 0, 120))
    return Image.alpha_composite(layer, kinetic_subtitle(caption, p, accent, y, size))
