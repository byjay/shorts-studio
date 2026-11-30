"""End-to-end pilot renderer: stories.json -> MP4 + SRT + ledger rows + QA.

    python3 studio/pipeline.py --short gisa-01-commute

Pipeline (matches ARCHITECTURE.md §4):
  visual  -- resolves scene assets (photo: / cap: / explicit path)
  audio   -- edge-tts narration per line, then bed + duck + mix
  render  -- camera presets, crossfades, kinetic type, x264/aac
  qa      -- studio.qa 10 delivery checks
  ledger  -- run/step/api_call/render/qa rows in the D1 schema

edge-tts is the fallback voice path of the design (Gemini 3.8 Flash TTS is the
primary when a key is available); it is used here because it needs no key.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import wave

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import edge_tts  # noqa: E402
from studio import audio_bed as bed_kit  # noqa: E402
from studio import motion as M  # noqa: E402
from studio import mixer  # [upgrade]
from studio import presets as P  # [upgrade]
from studio import qa as QA  # noqa: E402
from studio.assets import resolve  # noqa: E402,F401  (re-exported for callers)
from studio.ledger import Ledger  # noqa: E402

OUT = os.path.join(HERE, "out")

FPS = 30
SR = 44100
VOICE = "ko-KR-SunHiNeural"
RATE = "+10%"
LEAD, GAP, XFADE = 0.20, 0.06, 0.22
SAFE_BOTTOM = 1462


def ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


# ------------------------------------------------------------------- narration
# [voice-clone] SHORTS_VOICE_PROFILE=voices/john 이면 등록된 목소리로 합성하고,
# 설정이 없으면 기존 edge-tts 경로를 그대로 쓴다. 자세한 건 docs/VOICE_CLONE.md.
VOICE_PROFILE_DIR = os.environ.get("SHORTS_VOICE_PROFILE", "").strip()
_VOICE_CACHE = None


def _voice():
    global _VOICE_CACHE
    if _VOICE_CACHE is None:
        from studio import voice as V

        prof = V.profile.VoiceProfile.load(VOICE_PROFILE_DIR)
        _VOICE_CACHE = (prof, V.engines.pick_engine(prof))
    return _VOICE_CACHE


async def _tts(text: str) -> bytes:
    comm = edge_tts.Communicate(text, VOICE, rate=RATE)
    buf = bytearray()
    async for ch in comm.stream():
        if ch["type"] == "audio":
            buf.extend(ch["data"])
    return bytes(buf)


def load_audio(path: str) -> tuple[np.ndarray, float]:
    """미리 만든 내레이션 WAV(복제 목소리 등)를 읽는다. 스테레오는 모노로 섞는다."""
    with wave.open(path) as w:
        ch, rate, n = w.getnchannels(), w.getframerate(), w.getnframes()
        raw = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        raw = raw.reshape(-1, ch).mean(axis=1)
    if rate != SR:
        # 선형 보간 리샘플(경량) — TTS 산출물은 22.05/24kHz 가 많다.
        idx = np.linspace(0, len(raw) - 1, int(len(raw) * SR / rate))
        raw = np.interp(idx, np.arange(len(raw)), raw).astype(np.float32)
    return raw, len(raw) / SR


def synth(text: str, wdir: str, idx: int) -> tuple[np.ndarray, float]:
    wav = os.path.join(wdir, f"v{idx:02d}.wav")
    meta = os.path.join(wdir, f"v{idx:02d}.json")
    if not (os.path.exists(wav) and os.path.exists(meta)):
        if VOICE_PROFILE_DIR:
            prof, engine = _voice()
            res = engine.synthesize(prof, text=text, tone="explain", out_path=wav)
            dur = res["duration_s"]
            json.dump({"text": text, "voice": res.get("model"), "provider": res["provider"],
                       "ref": res.get("ref"), "dur": dur},
                      open(meta, "w", encoding="utf-8"), ensure_ascii=False)
            with wave.open(wav) as w:
                pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
                return pcm, w.getnframes() / w.getframerate()
        mp3 = os.path.join(wdir, f"v{idx:02d}.mp3")
        data = asyncio.run(_tts(text))
        with open(mp3, "wb") as f:
            f.write(data)
        subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", mp3,
                        "-ar", str(SR), "-ac", "1", wav], check=True)
        with wave.open(wav) as w:
            dur = w.getnframes() / w.getframerate()
        json.dump({"text": text, "voice": VOICE, "rate": RATE, "dur": dur},
                  open(meta, "w", encoding="utf-8"), ensure_ascii=False)
    with wave.open(wav) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        return pcm, w.getnframes() / w.getframerate()


# --------------------------------------------------------------------- staging
def load_image(path: str) -> Image.Image:
    im = Image.open(path).convert("RGB")
    if abs(im.width / im.height - 9 / 16) > 0.01:
        s = max(M.W / im.width, M.H / im.height)
        im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
        l, t = (im.width - M.W) // 2, (im.height - M.H) // 2
        im = im.crop((l, t, l + M.W, t + M.H))
    elif im.size != (M.W, M.H):
        im = im.resize((M.W, M.H), Image.LANCZOS)
    return im


def stage(scene: dict) -> tuple[Image.Image, bool]:
    im = load_image(resolve(scene["asset"]))
    if scene["kind"] in ("capture", "route", "cap"):
        return M.place_capture(im, 0.56, 0.045), True
    return im, False


def sfx_signal(name):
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


# --------------------------------------------------------------------- render

def _feed_frames(proc, n_frames: int, timeline, cams, scenes, staged,
                 looks=None, captions: bool = True, safe_platform: str | None = None) -> None:
    """Write every rendered frame into the encoder's stdin.

    [upgrade] Each cut now uses the incoming scene's look preset (transition),
    the look's grade + type sizing, and karaoke captions (on unless the storyboard
    sets `captions: false`), clipped to the platform safe zone — no longer one
    hard-coded crossfade for every Short.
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
        proc.stdin.write(im.tobytes())


def render(short: dict, wdir: str, out_path: str, ledger: Ledger, run_id: str) -> dict:
    scenes = short["scenes"]
    # 1) voice + timeline
    timeline, t, voices = [], 0.0, []
    for i, sc in enumerate(scenes):
        line = (sc.get("line") or "").strip()
        audio = str(sc.get("audio") or "")
        if line and audio and os.path.exists(audio):
            # 복제 목소리 등 미리 합성한 내레이션을 그대로 쓴다(엔진·대본은 호출자 책임).
            pcm, dur = load_audio(audio)
        elif line:
            pcm, dur = synth(line, wdir, i)
        else:
            pcm, dur = np.zeros(int(0.9 * SR), dtype=np.float32), 0.9
        start = t
        dur_total = max(1.15, dur + LEAD + GAP)
        timeline.append((start, start + dur_total, dur_total))
        voices.append((pcm, start + LEAD))
        t += dur_total - XFADE
    total = timeline[-1][1]
    # keep a margin over the 15 s floor so a faster voice never fails QA
    MIN_TOTAL = 15.6
    if total < MIN_TOTAL:
        s0, s1, d = timeline[-1]
        extra = MIN_TOTAL - total
        timeline[-1] = (s0, s1 + extra, d + extra)
        total = MIN_TOTAL

    # 2) mix: bed ducked by voice, then master to -14 LUFS at encode
    bpm = float(short.get("bpm") or 94)
    bed = bed_kit.make_bed(total, seed=11, bpm=bpm)
    voice = np.zeros(int(total * SR) + SR, dtype=np.float32)
    for pcm, at in voices:
        j = int(at * SR)
        n = min(len(pcm), len(voice) - j)
        voice[j:j + n] += pcm[:n]
    n = int(total * SR)
    bed = bed_kit.duck(bed, voice, amount=0.55)[:n]
    voice = voice[:n]
    if len(bed) < n:
        bed = np.pad(bed, (0, n - len(bed)))
    sfx_cues = [(sfx_signal(sc.get("sfx")), s0, 0.9) for (s0, _s1, _d), sc in zip(timeline, scenes)
                if sfx_signal(sc.get("sfx")) is not None]
    mix = mixer.mix_tracks(voice, total, music=bed, sfx=sfx_cues,
                           music_gain=0.85, voice_gain=0.95, depth=0.6)  # [upgrade]
    # 한 프레임만큼 오디오를 더 길게 둔다: -shortest 가 비디오 끝에서 멈추도록.
    # (오디오가 반올림으로 먼저 끝나면 인코더가 마지막 프레임 전에 stdin 을 닫는다)
    n += int(SR / FPS)
    mix = np.pad(mix, (0, max(0, n - len(mix))))
    stereo = np.repeat(mix[:n, None], 2, axis=1)
    wav_path = os.path.join(wdir, "mix.wav")
    with wave.open(wav_path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((stereo * 32767).astype(np.int16).tobytes())

    # 3) frames
    staged = [stage(sc) for sc in scenes]
    def screen_safe(preset: str, is_cap: bool) -> str:
        # never crash-zoom or whip a product screen: the UI text must stay readable
        if is_cap and preset in ("crash_zoom", "whip_pan", "handheld"):
            return "push_in"
        return preset

    looks = [P.look_for_scene(sc) for sc in scenes]  # [upgrade]
    cams = [M.Camera(im, screen_safe(sc.get("motion") or lk.get("camera") or "push_in", is_cap), i,
                     overscan=1.02 if is_cap else 1.14)
            for i, ((im, is_cap), sc, lk) in enumerate(zip(staged, scenes, looks))]
    cmd = [ffmpeg(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{M.W}x{M.H}",
           "-r", str(FPS), "-i", "-", "-i", wav_path,
           # medium 기본. 느린 러너/로컬 확인에서만 SHORTS_X264_PRESET=veryfast
           # [upgrade] 1080x1920 x264 peaked at 1.4 GB RSS and was OOM-killed;
           # veryfast + 1 thread holds ~230 MB with no visible loss at crf 20.
           "-c:v", "libx264", "-preset", os.environ.get("SHORTS_X264_PRESET", "veryfast"),
           "-crf", "20", "-profile:v", "high", "-threads", "1",
           "-x264-params", "rc-lookahead=2:ref=1:bframes=0",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
           "-af", "loudnorm=I=-14:TP=-1.0:LRA=11", "-movflags", "+faststart",
           "-shortest", out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n_frames = int(round(total * FPS))
    try:
        _feed_frames(proc, n_frames, timeline, cams, scenes, staged,
                         looks=looks, captions=short.get("captions", True) is not False,
                         safe_platform=short.get("safe_overlay"))  # [upgrade]
    except BrokenPipeError:
        # 인코더가 먼저 끝났더라도 이미 쓴 프레임은 남는다. 아래에서 rc 를 확인한다.
        pass
    finally:
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg rc={rc}")

    # 4) srt
    srt = os.path.splitext(out_path)[0] + ".srt"
    with open(srt, "w", encoding="utf-8") as fh:
        for i, ((s0, s1, _), sc) in enumerate(zip(timeline, scenes), 1):
            fh.write(f"{i}\n{ts(s0)} --> {ts(s1 - XFADE)}\n{sc.get('line','')}\n\n")

    # 5) qa + ledger
    res = QA.check(out_path)
    rid = f"{short['id']}-{int(total*100)}"
    ledger.add_render({"id": rid, "short_id": short["id"], "engine": "pil-ffmpeg",
                       "preset": "studio-v1", "finger_print": short.get("fp", "local"),
                       "duration_s": res.get("duration_s"), "width": res.get("width"),
                       "height": res.get("height"), "fps": res.get("fps"),
                       "vcodec": res.get("vcodec"), "acodec": res.get("acodec"),
                       "size_bytes": os.path.getsize(out_path),
                       "loudness_lufs": next((c["observed"] for c in res["checks"]
                                              if c["check"] == "loudness"), None)})
    ledger.add_qa(rid, res["checks"])
    if not res["passed"]:
        ledger.incident("qa_failed", f"{short['id']}: "
                        + ", ".join(f"{c['check']}={c['observed']}" for c in res["checks"] if not c["passed"]),
                        severity="stop", run_id=run_id)
    return res


def ts(t: float) -> str:
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")


def render_episode(short: dict, out_dir: str | None = None, ledger_path: str | None = None,
                   run_purpose: str | None = None) -> dict:
    """Render one episode dict (same shape as a `pilot/plan.json` short).

    Returns the QA result plus the produced paths so a caller (the GitHub
    Actions job, or `python3 -m studio.jobs`) can report and upload them.
    """
    out_dir = out_dir or os.path.join(OUT, short["id"])
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{short['id']}.mp4")

    led = Ledger(ledger_path or os.environ.get("SHORTS_DB", os.path.join(HERE, "state", "studio.db")))
    run = led.start_run(run_purpose or f"render:{short['id']}", approval="required")
    led.add_short({"id": short["id"], "run_id": run, "title": short["title"],
                   "angle": short["angle"], "duration_s": short["duration_s"],
                   "hook": short["hook"], "narration": short["narration"],
                   "cta": short["cta"], "status": "rendering"})
    with led.step(run, "visual", "resolve", short_id=short["id"],
                  detail={"scenes": len(short["scenes"])}):
        pass
    with led.step(run, "audio", "tts+bed+mix", short_id=short["id"],
                  detail={"voice": VOICE, "rate": RATE, "provider": "edge-tts"}):
        pass
    with led.step(run, "render", "encode", short_id=short["id"], detail={"fps": FPS}):
        res = render(short, out_dir, out_path, led, run)
    led.api_call(run, "edge-tts", True, model=VOICE)
    led.finish_run(run, "review" if res["passed"] else "failed")

    # [upgrade] revenue funnel for this episode: hook → retention → proof → CTA
    from studio import revenue
    funnel = revenue.plan({**short, "duration_s": res.get("duration_s") or short.get("duration_s")})
    funnel_path = os.path.join(out_dir, "funnel.json")
    with open(funnel_path, "w", encoding="utf-8") as fh:
        json.dump(funnel, fh, ensure_ascii=False, indent=1)
    return {"short_id": short["id"], "run_id": run, "out": out_path,
            "funnel": funnel_path, "funnel_ok": funnel["gate"]["ok"],
            "funnel_issues": funnel["gate"]["issues"],
            "srt": os.path.splitext(out_path)[0] + ".srt",
            "size_bytes": os.path.getsize(out_path),
            "passed": res["passed"], "duration_s": res.get("duration_s"),
            "checks": res.get("checks", []),
            "fingerprint": short.get("fp", "local")}


def load_episode(args) -> dict:
    """Episode dict from --episode file, else from the built plan by --short."""
    if args.episode:
        with open(args.episode, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("episode", data)
    plan = json.load(open(args.plan, encoding="utf-8"))
    short = next((s for s in plan["shorts"] if s["id"] == args.short), None)
    if not short:
        raise SystemExit(f"no such short in plan: {args.short}")
    return short


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--short", default="gisa-01-commute")
    ap.add_argument("--plan", default=os.path.join(HERE, "pilot", "plan.json"))
    ap.add_argument("--episode", help="single episode JSON (draft created from the dashboard)")
    ap.add_argument("--out-dir", help="output directory (default out/<id>)")
    ap.add_argument("--report-url", default=os.environ.get("STUDIO_API", ""),
                    help="Worker base URL; POSTs the result to /api/jobs/report")
    ap.add_argument("--report-token", default=os.environ.get("ADMIN_TOKEN", ""))
    ap.add_argument("--upload-r2", action="store_true",
                    help="upload the MP4 to R2 (needs R2_* env, see studio/r2.py)")
    a = ap.parse_args()

    short = load_episode(a)
    out_dir = a.out_dir or os.path.join(OUT, short["id"])
    result = render_episode(short, out_dir)

    if a.upload_r2:
        from studio import r2
        key = r2.upload_video(result["out"], short["id"], result.get("fingerprint"))
        if key:
            result["r2_key"] = key
    if a.report_url:
        from studio import jobs
        result["reported"] = jobs.report(result, a.report_url, a.report_token)

    print(json.dumps({k: result[k] for k in ("out", "passed", "duration_s") if k in result},
                     ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())


if __name__ == "__main__":
    raise SystemExit(main())
