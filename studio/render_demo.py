"""Render a 6-second motion proof for Shorts Studio (no API keys, no network).

    python3 studio/render_demo.py

It proves three things the architecture claims:
  * camera presets (crash_zoom / handheld / pull_out) render from a single still,
  * type reveal is driven by the scene clock, not a fixed animation,
  * the audio bed in studio/audio_bed.py mixes to -14 LUFS with no
    third-party samples.

Output: out/demo_motion.mp4 (+ .srt). QA with studio/qa.py.
"""
from __future__ import annotations

import os
import subprocess
import sys
import wave

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from studio import audio_bed as bed_kit  # noqa: E402  (합성 베드: 외부 샘플 0)
from studio import motion as M  # noqa: E402
from studio.assets import resolve  # noqa: E402

OUT = os.path.join(HERE, "out")

FPS = 30
SCENES = [
    dict(dur=2.1, kind="photo", asset="photo:exam_room.png", preset="crash_zoom", seed=1,
         kicker="CBT 모의고사", head=["실전처럼", "풀어봤습니까?"], sfx="whoosh"),
    dict(dur=2.2, kind="photo", asset="photo:01_subway_morning.png", preset="handheld", seed=2,
         kicker="로그인 없이", head=["10문항이면", "충분합니다"], sfx="tick"),
    dict(dur=2.3, kind="capture", asset="cap:elec_industrial/018_q1_00_explain.png",
         preset="push_in", seed=3, kicker="보기 → 채점 → 해설",
         head=["해설까지", "한 화면에서"], sfx="whoosh"),
]
XFADE = 0.24


def ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def load(path: str) -> Image.Image:
    im = Image.open(path).convert("RGB")
    # captures are 1080x1920 already; photos are not -- cover-crop to 9:16 first
    if abs(im.width / im.height - 9 / 16) > 0.01:
        s = max(M.W / im.width, M.H / im.height)
        im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
        left = (im.width - M.W) // 2
        top = (im.height - M.H) // 2
        im = im.crop((left, top, left + M.W, top + M.H))
    return im


def build_audio(total: float) -> str:
    bed = bed_kit.make_bed(total, seed=7, bpm=92)
    t = 0.0
    for i, sc in enumerate(SCENES):
        if i:
            w = bed_kit.whoosh(0.5, 0.10)
            j = int(t * bed_kit.SR)
            bed[j:j + len(w)] += w[: len(bed) - j]
        t += sc["dur"] - XFADE
    bed = np.clip(bed, -1, 1)
    stereo = np.repeat(bed[:, None], 2, axis=1)
    pcm = (stereo * 32767).astype(np.int16)
    path = os.path.join(OUT, "demo_bed.wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(bed_kit.SR)
        w.writeframes(pcm.tobytes())
    return path


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    total = sum(s["dur"] for s in SCENES) - XFADE * (len(SCENES) - 1)
    wav = build_audio(total)
    out = os.path.join(OUT, "demo_motion.mp4")

    staged = []
    for sc in SCENES:
        im = load(resolve(sc["asset"]))
        if sc.get("kind") == "capture":       # seat the screen on the brand canvas
            im = M.place_capture(im, 0.56, 0.045)
        staged.append(im)
    cams = [M.Camera(im, sc["preset"], sc["seed"],
                     overscan=1.02 if sc.get("kind") == "capture" else 1.14)
            for im, sc in zip(staged, SCENES)]
    starts = []
    t = 0.0
    for s in SCENES:
        starts.append(t)
        t += s["dur"] - XFADE

    cmd = [ffmpeg(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{M.W}x{M.H}", "-r", str(FPS), "-i", "-",
           "-i", wav,
           "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-profile:v", "high",
           "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
           "-af", "loudnorm=I=-14:TP=-1.0:LRA=11",
           "-movflags", "+faststart", "-shortest", out]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n = int(round(total * FPS))
    for f in range(n):
        now = f / FPS
        # which scenes are live here (2 during a crossfade)
        layers = []
        for i, st in enumerate(starts):
            end = st + SCENES[i]["dur"]
            if st - 1e-6 <= now < end:
                p = (now - st) / SCENES[i]["dur"]
                base = cams[i].frame(p)
                layers.append((i, p, base))
        if len(layers) == 2:
            (i0, _, a), (i1, _, b) = layers
            k = (now - starts[i1]) / XFADE
            im = M.crossfade(a, b, k)
            active = i1 if k > 0.5 else i0
            pp = layers[1][1] if k > 0.5 else layers[0][1]
        else:
            active, pp, im = layers[0][0], layers[0][1], layers[0][2]
        im = M.grade(im, grain=2.0, seed=f, bottom=0.62, start=0.42)
        sc = SCENES[active]
        if sc.get("kind") == "capture":
            layer = M.kinetic_type(sc["kicker"], sc["head"], pp, y=1345,
                                   head_size=70, kicker_size=30)
        else:
            layer = M.kinetic_type(sc["kicker"], sc["head"], pp)
        im = Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")
        proc.stdin.write(im.tobytes())

    proc.stdin.close()
    rc = proc.wait()
    print("rendered", out, f"{total:.2f}s", "rc", rc)

    # SRT from the type copy
    with open(os.path.join(OUT, "demo_motion.srt"), "w", encoding="utf-8") as f:
        for i, (st, sc) in enumerate(zip(starts, SCENES), 1):
            e = st + sc["dur"] - (XFADE if i < len(SCENES) else 0)
            f.write(f"{i}\n{ts(st)} --> {ts(e)}\n{' '.join(sc['head'])}\n\n")
    return rc


def ts(t: float) -> str:
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")


if __name__ == "__main__":
    raise SystemExit(main())
