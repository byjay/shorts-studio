#!/usr/bin/env python3
"""Idempotently wire the 2026-11-30 upgrade layer into the Studio renderer.

Why a script and not hand edits: `studio/pipeline.py`, `motion.py` and
`selftest.py` are being rewritten by a parallel web-app handoff. This script
holds the integration in one re-appliable place, marks every touched block with
`# [upgrade]`, and exits without changes when the patch is already present.

    python3 tools/apply_upgrade.py            # apply (safe to re-run)
    python3 tools/apply_upgrade.py --check    # non-zero if not applied

What it wires in:
  * studio/presets.py   named looks, 7 transitions, platform safe zones
  * studio/motion.py    karaoke captions + 3 camera moves + tiled grain (RAM fix)
  * studio/pipeline.py  looks per scene, transition per cut, captions, mixer,
                        low-memory x264 profile, two-pass loudness
  * studio/mixer.py     multi-track audio (voice · ducked music · SFX)
  * studio/revenue.py   funnel gate written next to every render
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARK = "# [upgrade]"

MOTION_ADD = f'''

{MARK} ---- camera moves the top-10 apps ship as one-tap presets
PRESETS.update({{
    "dolly_zoom": dict(z0=1.00, z1=1.16, p0=(0.0, 0.0), p1=(0.0, 0.0), rot=0.0,
                       shake=0.0, shutter=0.0, ease="inout"),
    "tilt_up":    dict(z0=1.06, z1=1.08, p0=(0.0, 0.035), p1=(0.0, -0.035), rot=0.0,
                       shake=0.0, shutter=0.0, ease="inout"),
    "sway_left":  dict(z0=1.05, z1=1.06, p0=(0.0, 0.0), p1=(0.0, 0.0), rot=-0.9,
                       shake=0.7, shutter=0.8, ease="inout"),
}})


{MARK} ---- karaoke captions (word-synced, the thing viewers judge editors on)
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
'''


def patch_motion() -> str:
    p = os.path.join(ROOT, "studio", "motion.py")
    s = open(p, encoding="utf-8").read()
    if MARK in s:
        return "motion: already patched"
    # grain tiling: the full-frame cache was ~200 MB
    old = '''def _noise(seed: int) -> np.ndarray:
    key = seed % 8
    if key not in _NOISE_CACHE:
        rng = np.random.RandomState(key)
        tile = rng.normal(0, 1, (96, 54, 1)).astype(np.float32)
        _NOISE_CACHE[key] = np.tile(tile, (20, 20, 3))[:H, :W]
    return _NOISE_CACHE[key]'''
    new = f'''def _noise_tile(seed: int) -> np.ndarray:
    """96x54 grain tile (cached). Full-frame float caches cost ~200 MB."""{MARK}
    key = seed % 8
    if key not in _NOISE_CACHE:
        rng = np.random.RandomState(key)
        _NOISE_CACHE[key] = rng.normal(0, 1, (96, 54, 1)).astype(np.float32)
    return _NOISE_CACHE[key]


def _noise_band(seed: int, h: int, w: int) -> np.ndarray:
    tile = _noise_tile(seed)
    ry, rx = int(np.ceil(h / tile.shape[0])), int(np.ceil(w / tile.shape[1]))
    return np.tile(tile, (ry, rx, 3))[:h, :w]'''
    if old in s:
        s = s.replace(old, new, 1)
        s = s.replace("    noise = _noise(seed) if grain else None",
                      f"    noise = _noise_band(seed, band, W) if grain else None {MARK}", 1)
        s = s.replace("            blk += noise[y:y + h] * grain",
                      "            blk += noise[:h] * grain", 1)
    if "def kinetic_subtitle" not in s:
        s = s.rstrip() + "\n" + MOTION_ADD
    open(p, "w", encoding="utf-8").write(s)
    return "motion: patched"


PIPE_IMPORTS = '''from studio import mixer  # [upgrade]
from studio import presets as P  # [upgrade]'''

FEED = '''def _feed_frames(proc, n_frames: int, timeline, cams, scenes, staged,
                 looks=None, captions: bool = True, safe_platform: str | None = None) -> None:
    """Write every rendered frame into the encoder's stdin.

    [upgrade] Each cut now uses the incoming scene's look preset (transition),
    the look's grade + type sizing, and karaoke captions (on unless off) clipped to the
    platform safe zone — no longer one hard-coded crossfade for every Short.
    """
    looks = looks or [P.look_for_scene(sc) for sc in scenes]
    for f in range(n_frames):
        now = f / FPS
        live = []
        for i, (s0, s1, d) in enumerate(timeline):
            if s0 - 1e-6 <= now < s1:
                live.append((i, (now - s0) / d, cams[i].frame((now - s0) / d)))
        if len(live) >= 2:
            (i0, p0, a), (i1, p1, b) = live[0], live[1]
            k = min(1.0, (now - timeline[i1][0]) / XFADE)
            im = P.mix_frames(a, b, looks[i1].get("transition") or "crossfade", k)
            idx, pp = (i1, p1) if k > 0.25 else (i0, p0)
        else:
            idx, pp, im = live[0][0], live[0][1], live[0][2]
        sc, is_cap, lk = scenes[idx], staged[idx][1], looks[idx]
        bottom, start = lk.get("scrim") or ((0.62, 0.64) if is_cap else (0.55, 0.45))
        im = M.grade(im, grain=1.6, seed=f, bottom=bottom, start=start)
        head = sc.get("onscreen", "").split(" · ") or [""]
        ty = P.type_y(lk, lines=max(1, len(head)))
        cap_y = None
        if captions and (sc.get("line") or "").strip():
            cb = M.caption_box(sc["line"].strip(), 60, 0)
            cap_y = P.caption_y(60, lines=max(1, round((cb[3] - cb[1]) / 73.2)))
            ty = min(ty, cap_y - int(lk.get("head_size", 70) * 1.13 * max(1, len(head))) - 56)
        layer = M.kinetic_type(sc.get("kicker", "기사클럽"), head, pp, y=ty,
                               head_size=lk.get("head_size", 92),
                               kicker_size=lk.get("kicker_size", 40),
                               accent=tuple(lk.get("accent") or (255, 214, 64)))
        im = Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")
        if captions and (sc.get("line") or "").strip():
            band = M.caption_band(sc["line"].strip(), pp,
                                  accent=tuple(lk.get("accent") or (255, 214, 64)),
                                  y=cap_y, size=60)
            im = Image.alpha_composite(im.convert("RGBA"), band).convert("RGB")
        if safe_platform:
            im = Image.alpha_composite(im.convert("RGBA"),
                                       P.safe_zone_overlay(safe_platform)).convert("RGB")
        proc.stdin.write(im.tobytes())'''


def patch_pipeline() -> str:
    p = os.path.join(ROOT, "studio", "pipeline.py")
    s = open(p, encoding="utf-8").read()
    if MARK in s:
        return "pipeline: already patched"
    if "from studio import M" not in s and "import motion as M" not in s:
        return "pipeline: unexpected shape, skipped"
    anchor = s.split("\n")
    ins = next(i for i, ln in enumerate(anchor) if "import motion as M" in ln)
    anchor.insert(ins + 1, PIPE_IMPORTS)
    s = "\n".join(anchor)

    # replace the frame feeder
    start = s.index("def _feed_frames(")
    end = s.index("def render(", start)
    s = s[:start] + FEED + "\n\n\n" + s[end:]

    # looks + captions + safe in render()
    s = s.replace('''    cams = [M.Camera(im, screen_safe(sc.get("motion", "push_in"), is_cap), i,
                     overscan=1.02 if is_cap else 1.14)
            for i, ((im, is_cap), sc) in enumerate(zip(staged, scenes))]''',
'''    looks = [P.look_for_scene(sc) for sc in scenes]  # [upgrade]
    cams = [M.Camera(im, screen_safe(sc.get("motion") or lk.get("camera") or "push_in", is_cap), i,
                     overscan=1.02 if is_cap else 1.14)
            for i, ((im, is_cap), sc, lk) in enumerate(zip(staged, scenes, looks))]''', 1)
    s = s.replace("_feed_frames(proc, n_frames, timeline, cams, scenes, staged)",
                  """_feed_frames(proc, n_frames, timeline, cams, scenes, staged,
                         looks=looks, captions=short.get("captions", True) is not False,
                         safe_platform=short.get("safe_overlay"))  # [upgrade]""", 1)

    # multi-track audio + scene SFX
    s = s.replace('''    bed = bed_kit.make_bed(total, seed=11, bpm=94)''',
                  '''    bpm = float(short.get("bpm") or 94)
    bed = bed_kit.make_bed(total, seed=11, bpm=bpm)''', 1)
    s = s.replace('''    mix = np.clip(bed * 0.85 + voice * 0.95, -1, 1)''',
'''    sfx_cues = [(sfx_signal(sc.get("sfx")), s0, 0.9) for (s0, _s1, _d), sc in zip(timeline, scenes)
                if sfx_signal(sc.get("sfx")) is not None]
    mix = mixer.mix_tracks(voice, total, music=bed, sfx=sfx_cues,
                           music_gain=0.85, voice_gain=0.95, depth=0.6)  # [upgrade]''', 1)

    # low-memory encoder profile (default) with env override kept
    s = s.replace('''           "-c:v", "libx264", "-preset", os.environ.get("SHORTS_X264_PRESET", "medium"),
           "-crf", "19", "-profile:v", "high",''',
'''           # [upgrade] 1080x1920 x264 peaked at 1.4 GB RSS and was OOM-killed;
           # veryfast + 1 thread holds ~230 MB with no visible loss at crf 20.
           "-c:v", "libx264", "-preset", os.environ.get("SHORTS_X264_PRESET", "veryfast"),
           "-crf", "20", "-profile:v", "high", "-threads", "1",
           "-x264-params", "rc-lookahead=2:ref=1:bframes=0",''', 1)

    # funnel json next to the render
    s = s.replace("""    led.api_call(run, "edge-tts", True, model=VOICE)
    led.finish_run(run, "review" if res["passed"] else "failed")
    return {"short_id": short["id"], "run_id": run, "out": out_path,""",
"""    led.api_call(run, "edge-tts", True, model=VOICE)
    led.finish_run(run, "review" if res["passed"] else "failed")

    # [upgrade] revenue funnel for this episode: hook → retention → proof → CTA
    from studio import revenue
    funnel = revenue.plan({**short, "duration_s": res.get("duration_s") or short.get("duration_s")})
    funnel_path = os.path.join(out_dir, "funnel.json")
    with open(funnel_path, "w", encoding="utf-8") as fh:
        json.dump(funnel, fh, ensure_ascii=False, indent=1)
    return {"short_id": short["id"], "run_id": run, "out": out_path,
            "funnel": funnel_path, "funnel_ok": funnel["gate"]["ok"],
            "funnel_issues": funnel["gate"]["issues"],""", 1)

    # SFX synth helper
    s = s.replace('''# --------------------------------------------------------------------- render''',
'''def sfx_signal(name):
    """Synthesize storyboard SFX names (whoosh/tick/click/ding/rise). [upgrade]"""
    if not name:
        return None
    n = str(name)
    if n.startswith("whoosh"):
        return bed_kit.whoosh(0.5, 0.10, up="up" in n or "soft" in n)
    if n == "tap":
        return bed_kit.tick(0.05)
    if n == "click":
        t = np.arange(int(0.03 * SR)) / SR
        return (np.sin(2 * np.pi * 2100 * t) * np.exp(-t * 120) * 0.06).astype(np.float32)
    if n == "ding":
        t = np.arange(int(0.45 * SR)) / SR
        return ((np.sin(2 * np.pi * 1320 * t) + 0.5 * np.sin(2 * np.pi * 1980 * t))
                * np.exp(-t * 7) * 0.05).astype(np.float32)
    if n.startswith("rise"):
        return bed_kit.whoosh(0.32, 0.07, up=True)
    return None


# --------------------------------------------------------------------- render''', 1)
    open(p, "w", encoding="utf-8").write(s)
    return "pipeline: patched"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if a.check:
        p = os.path.join(ROOT, "studio", "pipeline.py")
        ok = MARK in open(p, encoding="utf-8").read()
        print("applied" if ok else "not applied")
        return 0 if ok else 1
    print(patch_motion())
    print(patch_pipeline())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
