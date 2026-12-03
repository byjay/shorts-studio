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
from studio import timing as T  # [timing] 손그림 타법(2·3프레임)·홀드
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


def voice_dir() -> str:
    """등록된 목소리 폴더 — 환경변수가 없으면 work/voice_profiles/john · voices/john 을 찾는다.

    김뽕님 목소리 자산을 등록만 하면 렌더 명령에 환경변수를 붙이지 않아도 되게 한다
    (없으면 빈 문자열 → edge-tts 폴백).
    """
    if VOICE_PROFILE_DIR:
        return VOICE_PROFILE_DIR
    try:
        from studio import voice as V

        return V.profile.default_profile_dir()
    except Exception:
        return ""


def _voice():
    global _VOICE_CACHE
    if _VOICE_CACHE is None:
        from studio import voice as V

        prof = V.profile.VoiceProfile.load(voice_dir())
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
        if voice_dir():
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


_AERIAL_CAMS: dict = {}
def _aerial(scene: dict, idx: int):
    from studio import aerial   # 지연 import(타일 캐시·cv2 는 필요할 때만)
    spec = dict(scene.get("aerial") or {})
    path_file = str(spec.pop("path_file", ""))
    if not path_file:
        raise RuntimeError("aerial scene 에 path_file 이 없습니다")
    path = aerial.load_path(path_file)
    key = (path_file, spec.get("t0"), spec.get("t1"), spec.get("pitch") and tuple(spec["pitch"]),
           spec.get("f"), spec.get("f_end"), spec.get("zoom"), spec.get("tiles"), tuple(spec.get("center") or ()))
    cam = _AERIAL_CAMS.get(key)
    if cam is None:
        cam = aerial.AerialCamera(spec, path)
        _AERIAL_CAMS[key] = cam
    return cam


def stage(scene: dict) -> tuple[Image.Image, bool]:
    if scene.get("kind") == "aerial" or scene.get("aerial"):
        return Image.new("RGB", (M.W, M.H), (16, 20, 26)), False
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

def scene_look(scene: dict) -> dict:
    """장면 룩 + 장면별 accent 덮어쓰기(한 편 안에서 색을 바꾸지 않을 때 쓴다)."""
    lk = P.look_for_scene(scene)
    if scene.get("accent"):
        lk = dict(lk, accent=tuple(scene["accent"]))
    return lk


def type_plan(sc: dict, lk: dict, captions: bool) -> dict:
    """한 장면의 텍스트 배치를 계산한다 — 줄바꿈·자막 밴드·헤드라인 y 를 함께.

    핵심: 헤드라인 줄 수는 **소스 문자열이 아니라 줄바꿈 후 줄 수**다. 소스 줄 수로
    자리를 계산하면 두 줄로 접힌 헤드라인이 자막 밴드 아래로 밀려 가려졌다(2026-12-01).

    황금비 존(2026-12-01 재조정): 룩이 `type_zone="top"` 이면 헤드라인은 상단 존
    (motion.TOP_ZONE)에만 살고 2줄을 넘지 않는다. 자막도 룩의 상한(`caption_max`)·
    줄 수(`caption_lines`)·고정 y(`caption_y`)를 따르고, 중앙 제품 존은 비워 둔다.
    """
    head = [h for h in str(sc.get("onscreen", "")).split(" · ") if h] or [""]
    head_size = int(lk.get("head_size", 92))
    line = (sc.get("line") or "").strip()
    zone = str(lk.get("type_zone") or "bottom")
    cap_lines = int(lk.get("caption_lines") or (2 if zone == "top" else 3))
    # 장면이 caption_size 를 크게 지정해도 룩의 상한을 넘지 못한다(황금비 계약).
    cap_size = int(sc.get("caption_size") or lk.get("caption_size") or 60)
    cap_size = min(cap_size, int(lk.get("caption_max") or cap_size))
    cap_y, cap_n = None, 0
    if captions and line:
        # 자막은 청크(문장·절) 단위로 1~2줄 — 전체 문장이 아니라 '가장 긴 청크'가 줄 수를 정한다
        cap_n = M.caption_lines_for(line, cap_size, max_lines=cap_lines)
        cap_y = int(lk["caption_y"]) if lk.get("caption_y") else P.caption_y(
            cap_size, lines=max(1, cap_n))
    if zone == "top":
        max_lines = cap_lines                   # 상단 존 헤드라인도 2줄 이내
        lines, hs, _fh = M.head_layout(head, head_size, M.W - M.MARGIN * 2, max_lines=max_lines)
        ty = P.type_y(lk, lines=max(1, len(lines)))
    else:
        max_lines = 3
        room = (cap_y - 40 if cap_y else P.safe_bottom("universal")) - 940
        max_lines = max(1, min(3, int(room / (head_size * M.LINE_H))))
        lines, hs, _fh = M.head_layout(head, head_size, M.W - M.MARGIN * 2, max_lines=max_lines)
        ty = P.type_y(lk, lines=max(1, len(lines)))
        if cap_y:
            # 헤드라인 블록 + 액센트 바(26 px) + 간격(30 px)이 자막 밴드 위에 들어간다
            ty = min(ty, cap_y - int(hs * M.LINE_H) * max(1, len(lines)) - 56)
    return dict(head=head, head_size=hs, lines=len(lines), ty=ty, cap_y=cap_y,
                cap_lines=cap_n, cap_size=cap_size, zone=zone, max_lines=max_lines,
                kicker=str(sc.get("kicker", "") or ""), badge=str(sc.get("badge", "") or ""),
                footer=str(sc.get("footer", "") or ""),
                # 리뷰 키워드 강조 박스·수치 팝업(2026-12-01 존 님 지시)
                highlight=str(sc.get("highlight", "") or ""),
                emphasis=list(sc.get("emphasis") or []),
                popup=str(sc.get("popup", "") or ""))


#: 타이포 리빌 기준 길이(초). kinetic_type 의 리빌 구간(헤드라인 p≤0.6, 배지 p 0.06~0.22 …)은
#: 장면 진행도 비율이라, 기준보다 긴 장면에서는 이 길이에 맞춰 압축한다.
#: 2026-12-03: 상품 편 장면은 6~9초라 헤드라인이 다 뜨는 데 4~5초, 가격 배지는 1~2초 걸렸고
#: 비트가 바뀔 때마다 1초가량 제목이 빈 화면이 나왔다(1초 간격 프레임 감사). 훅은 첫 0.6초 안에
#: 읽혀야 하므로 더 짧게 둔다. 장면/룩의 `type_reveal_s` 로 덮어쓸 수 있다.
REVEAL_REF_S = 1.8
REVEAL_HOOK_S = 1.0


def reveal_clock(p: float, dur: float, hook: bool = False, ref: float | None = None) -> float:
    """장면 진행도 p(0..1) → 타이포 리빌 진행도. 기준보다 짧은 장면은 그대로 둔다."""
    r = float(ref or (REVEAL_HOOK_S if hook else REVEAL_REF_S))
    if r <= 0 or dur <= r:
        return p
    return min(1.0, max(0.0, p) * (float(dur) / r))


def compose_frame(now: float, timeline, cams, scenes, staged, looks,
                  captions: bool = True, safe_platform: str | None = None) -> Image.Image:
    """이 시각의 완성 프레임 1장(카메라 → 그레이드 → 타입 → 자막)."""
    live = []
    for i, (s0, s1, d) in enumerate(timeline):
        if s0 - 1e-6 <= now < s1:
            live.append((i, (now - s0) / d, cams[i].frame((now - s0) / d)))
    if len(live) >= 2:
        (i0, p0, a), (i1, p1, b) = live[0], live[1]
        k = min(1.0, (now - timeline[i1][0]) / XFADE)
        # 장면이 전환을 직접 지정하면 그 것이 우선 — 리텐션 컷(flash_punch)은
        # 훅 → 본문 같은 특정 컷에만 넣고 싶을 때 쓴다.
        trans = scenes[i1].get("transition") or looks[i1].get("transition") or "crossfade"
        im = P.mix_frames(a, b, trans, k)
        idx, pp = (i1, p1) if k > 0.25 else (i0, p0)
    else:
        idx, pp, im = live[0][0], live[0][1], live[0][2]
    sc, is_cap, lk = scenes[idx], staged[idx][1], looks[idx]
    accent = tuple(lk.get("accent") or (255, 214, 64))
    bottom, start = lk.get("scrim") or ((0.62, 0.64) if is_cap else (0.55, 0.45))
    im = M.grade(im, grain=1.6, seed=int(now * FPS), bottom=bottom, start=start)
    plan = type_plan(sc, lk, captions)
    # [timing] 타입 리빌을 손그림 타법으로 내린다. 30fps 연속 보간은 '템플릿'으로 읽히고,
    # 2프레임 타법(f//2)은 한 장을 2프레임 보여주는 셀 애니메이션 리듬을 만든다.
    # `hand_drawn: false` 를 장면/look 에 두면 끈다. 자막은 가독성 때문에 그대로 둔다.
    hand = sc.get("hand_drawn", lk.get("hand_drawn", True)) is not False
    prof = T.profile("hook" if idx == 0 else "type")
    pp_type = prof.p(pp, max(1, int(round(timeline[idx][2] * FPS)))) if hand else pp
    pp_type = reveal_clock(pp_type, timeline[idx][2], hook=idx == 0,
                           ref=sc.get("type_reveal_s") or lk.get("type_reveal_s"))
    layer = M.kinetic_type(plan["kicker"], plan["head"], pp_type, y=plan["ty"],
                           head_size=int(lk.get("head_size", 92)),
                           kicker_size=int(lk.get("kicker_size", 40)),
                           accent=accent, bottom=plan["cap_y"], badge=plan["badge"],
                           footer=plan["footer"], zone=plan["zone"],
                           max_lines=plan["max_lines"], highlight=plan["highlight"])
    im = Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")
    if plan["popup"]:
        im = Image.alpha_composite(im.convert("RGBA"),
                                   M.number_popup(plan["popup"], pp, accent=accent)).convert("RGB")
    if plan["cap_y"]:
        band = M.caption_band((sc.get("line") or "").strip(), pp, accent=accent,
                              y=plan["cap_y"], size=plan["cap_size"],
                              max_lines=plan["max_lines"], emphasis=plan["emphasis"])
        im = Image.alpha_composite(im.convert("RGBA"), band).convert("RGB")
    if safe_platform:
        im = Image.alpha_composite(im.convert("RGBA"),
                                   P.safe_zone_overlay(safe_platform)).convert("RGB")
    return im


def _feed_frames(proc, n_frames: int, timeline, cams, scenes, staged,
                 looks=None, captions: bool = True, safe_platform: str | None = None) -> None:
    """Write every rendered frame into the encoder's stdin.

    [upgrade] Each cut now uses the incoming scene's look preset (transition),
    the look's grade + type sizing, and karaoke captions (on unless the storyboard
    sets `captions: false`), clipped to the platform safe zone — no longer one
    hard-coded crossfade for every Short.
    """
    looks = looks or [scene_look(sc) for sc in scenes]
    for f in range(n_frames):
        proc.stdin.write(compose_frame(f / FPS, timeline, cams, scenes, staged, looks,
                                       captions=captions, safe_platform=safe_platform).tobytes())


def _screen_safe(preset: str, is_cap: bool) -> str:
    # never crash-zoom or whip a product screen: the UI text must stay readable
    if is_cap and preset in ("crash_zoom", "whip_pan", "handheld"):
        return "push_in"
    # 카드 플레이트도 같은 이유로 강한 팬/휩은 피한다(가장자리가 드러나고
    # 제품이 화면 밖으로 나간다). 첫 컷의 펀치는 타입과 플래시 컷이 만든다.
    if not is_cap and preset in ("whip_pan", "crash_zoom"):
        return "snap_push"
    return preset


#: 세로 팬·회전이 있는 무빙 — 제품 카드 편(상단 타입 존)에서는 쓰지 않는다.
#: tilt_up/parallax_u 는 카드를 상하로 70~180 px 밀어, 확대와 겹치면 카드가 상단
#: 헤드라인 존이나 하단 자막 존으로 미끄러져 들어간다(2026-12-01 황금비 재조정).
_VPAN_MOVES = ("tilt_up", "parallax_u", "sway_left", "handheld")


def _card_safe(preset: str) -> str:
    return "push_in" if preset in _VPAN_MOVES else preset


def _card_camera(sc: dict, lk: dict, i: int):
    """제품 카드 편의 3D 카메라 — 배경과 카드를 다른 깊이에 세우고 호모그래피로 찍는다.

    카메라가 살짝 돌면 카드에는 진짜 원근(사다리꼴)이 생기고 배경은 1/3 속도로 따라온다.
    2D 확대·이동과 눈에 보이는 차이가 바로 이것이다(2026-12-01 존 님 지시: cam3d).
    """
    from studio import cam3d

    pl = sc["planes"]
    bg = Image.open(pl["bg"]).convert("RGBA")
    planes = [(bg, dict(center=(M.W / 2, M.H / 2), size=(M.W * 1.18, M.H * 1.18),
                        z=cam3d.BG_Z, blur=float(pl.get("bg_blur") or 3.0)))]
    if pl.get("card") and pl.get("rect"):
        card = Image.open(pl["card"]).convert("RGBA")
        x, y, w, h = pl["rect"]
        planes.append((card, dict(center=(x + w / 2, y + h / 2), size=(w, h),
                                  z=cam3d.CARD_Z)))
    move = sc.get("motion3d") or lk.get("camera3d") or "orbit_card"
    return cam3d.CardCamera(planes, move=move, seed=i)


def mount(scenes: list[dict]):
    """장면 → (플레이트, 룩, 카메라). 렌더와 프레임 미리보기가 같은 것을 쓴다."""
    staged = [stage(sc) for sc in scenes]
    looks = [scene_look(sc) for sc in scenes]
    cams = []
    for i, ((im, is_cap), sc, lk) in enumerate(zip(staged, scenes, looks)):
        if sc.get("kind") == "aerial" or sc.get("aerial"):
            cams.append(_aerial(sc, i))
            continue
        if sc.get("planes") and lk.get("camera3d"):
            cams.append(_card_camera(sc, lk, i))
            continue
        preset = sc.get("motion") or lk.get("camera") or "push_in"
        if str(lk.get("type_zone") or "") == "top":
            preset = _card_safe(preset)
        preset = _screen_safe(preset, is_cap)
        cams.append(M.Camera(im, preset, i,
                             overscan=1.02 if is_cap else (1.03 if sc.get("kind") == "still" else 1.14),
                             max_zoom=1.06 if sc.get("kind") == "still" else None))
    return staged, looks, cams


def timeline_for(scenes: list[dict], wdir: str | None = None):
    """장상 → (타임라인, 총 길이, 목소리 PCM). 렌더와 구간 렌더가 **같은 값**을 쓰게 모아 둔다.

    `wdir` 가 있으면 없는 내레이션을 합성한다(단일 프로세스 렌더). 구간 병렬 렌더는
    이미 만들어진 WAV 만 읽으므로 wdir=None 으로 호출한다.
    """
    timeline, t, voices = [], 0.0, []
    for i, sc in enumerate(scenes):
        line = (sc.get("line") or "").strip()
        audio = str(sc.get("audio") or "")
        if line and audio and os.path.exists(audio):
            # 복제 목소리 등 미리 합성한 내레이션을 그대로 쓴다(엔진·대본은 호출자 책임).
            pcm, dur = load_audio(audio)
        elif line and wdir:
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
    return timeline, total, voices


def build_mix(short: dict, scenes: list[dict], timeline, total: float, voices, wdir: str) -> str:
    """BGM + 더킹 + SFX → 스테레오 WAV. 렌더와 구간 병렬 렌더가 공유한다."""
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
    n += int(SR / FPS)
    mix = np.pad(mix, (0, max(0, n - len(mix))))
    stereo = np.repeat(mix[:n, None], 2, axis=1)
    wav_path = os.path.join(wdir, "mix.wav")
    with wave.open(wav_path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((stereo * 32767).astype(np.int16).tobytes())
    return wav_path


_ENC = ["-c:v", "libx264", "-preset", None, "-crf", "22", "-profile:v", "high", "-threads", "1",
        "-x264-params", "rc-lookahead=2:ref=2:bframes=2", "-pix_fmt", "yuv420p"]
# 2026-12-01: crf 20 + bframes=0 은 27s 편에 48~52MB(≈15Mbps) 였다. 아티팩트 2편이
# 100MB 를 넘어 `gh run download` 가 HTTP 413 으로 막혀 **검수할 수 없는 산출물**이 됐고,
# 24/7 하루 2편 × 14일 보관도 감당이 안 된다. crf 22 + bframe 은 같은 화면에서
# 육안 차이 없이 크기를 절반 이하로 줄인다(정지 카드 중심 소재).
# 품질을 더 올려야 하면 저장소 변수 SHORTS_X264_CRF=19 로 되돌린다.


def _enc_opts() -> list[str]:
    # medium 기본. 느린 러너/로컬 확인에서만 SHORTS_X264_PRESET=veryfast
    # [upgrade] 1080x1920 x264 peaked at 1.4 GB RSS and was OOM-killed;
    # veryfast + 1 thread holds ~230 MB with no visible loss at crf 20.
    opts = list(_ENC)
    opts[3] = os.environ.get("SHORTS_X264_PRESET", "veryfast")
    crf = os.environ.get("SHORTS_X264_CRF")
    if crf:
        opts[5] = str(crf)
    return opts


def render_segment(short: dict, frames: tuple[int, int], out_path: str) -> dict:
    """프레임 구간 [f0, f1) 만 비디오로 인코딩한다(오디오 없음).

    2코어 박스에서 30초 편은 한 프로세스로 300초를 넘긴다. 프레임은 `f`의 순수 함수라
    구간으로 잘라 병렬로 그린 뒤 이어붙이면 결과가 같다(2026-12-01, 렌더 시간 단축).
    """
    scenes = short["scenes"]
    timeline, total, _voices = timeline_for(scenes, None)
    staged, looks, cams = mount(scenes)
    f0, f1 = int(frames[0]), int(frames[1])
    cmd = [ffmpeg(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{M.W}x{M.H}",
           "-r", str(FPS), "-i", "-", *_enc_opts(), "-movflags", "+faststart", out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    captions = short.get("captions", True) is not False
    overlay = os.environ.get("SHORTS_SAFE_OVERLAY") or None
    try:
        for f in range(f0, f1):
            proc.stdin.write(compose_frame(f / FPS, timeline, cams, scenes, staged, looks,
                                           captions=captions, safe_platform=overlay).tobytes())
    except BrokenPipeError:
        pass
    finally:
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg rc={rc} (segment {f0}-{f1})")
    return dict(out=out_path, frames=[f0, f1], n_frames=f1 - f0)


def concat_segments(segments: list[str], wav_path: str, out_path: str) -> str:
    """구간 MP4 들을 이어붙이고 오디오를 붙여 납품 MP4 를 만든다."""
    lst = os.path.join(os.path.dirname(out_path), "segments.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for p in segments:
            f.write(f"file '{os.path.abspath(p)}'\n")
    cmd = [ffmpeg(), "-y", "-loglevel", "error",
           "-f", "concat", "-safe", "0", "-i", lst, "-i", wav_path,
           "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
           "-af", "loudnorm=I=-14:TP=-1.0:LRA=11", "-movflags", "+faststart",
           "-shortest", out_path]
    subprocess.run(cmd, check=True)
    return out_path


def render(short: dict, wdir: str, out_path: str, ledger: Ledger, run_id: str) -> dict:
    scenes = short["scenes"]
    # 1) voice + timeline
    timeline, total, voices = timeline_for(scenes, wdir)
    # 2) mix: bed ducked by voice, then master to -14 LUFS at encode
    wav_path = build_mix(short, scenes, timeline, total, voices, wdir)

    # 3) frames
    staged, looks, cams = mount(scenes)  # [upgrade]
    cmd = [ffmpeg(), "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{M.W}x{M.H}",
           "-r", str(FPS), "-i", "-", "-i", wav_path,
           *_enc_opts(),
           "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
           "-af", "loudnorm=I=-14:TP=-1.0:LRA=11", "-movflags", "+faststart",
           "-shortest", out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n_frames = int(round(total * FPS))
    # 안전영역 가이드는 편집 확인용이다(SHORTS_SAFE_OVERLAY=shorts 일 때만).
    # 예전에는 대본의 safe_overlay 가 그대로 최종 영상에 빨간 박스로 구워졌다.
    overlay = os.environ.get("SHORTS_SAFE_OVERLAY") or None
    try:
        _feed_frames(proc, n_frames, timeline, cams, scenes, staged,
                         looks=looks, captions=short.get("captions", True) is not False,
                         safe_platform=overlay)  # [upgrade]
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
    # [engine] HQ(4K60 캔버스) 와 PIL 파이프라인 중 무엇으로 그릴지 고른다.
    # 조건(플레이라이트·크로미움·v3 쇼 타임라인)이 다 갖춰지지 않으면 이유를 남기고 PIL 로 내려간다.
    from studio import engine_select
    engine, engine_reason = engine_select.select(os.environ.get("SHORTS_ENGINE", "auto"))
    hq_show = short.get("hq_show")
    if engine == engine_select.HQ_ENGINE and not hq_show:
        engine, engine_reason = engine_select.PIL_ENGINE, "hq_show 타임라인 미지정"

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
    with led.step(run, "render", "encode", short_id=short["id"],
                  detail={"fps": FPS, "engine": engine, "engine_reason": engine_reason}):
        if engine == engine_select.HQ_ENGINE:
            # 4K60 캔버스 엔진: 같은 대본·믹스를 쓰되 프레임은 hq 엔진이 그린다.
            timeline, total, voices = timeline_for(short["scenes"], out_dir)
            wav = build_mix(short, short["scenes"], timeline, total, voices, out_dir)
            out_path = engine_select.render_hq(hq_show, wav, out_path)
            res = QA.check(out_path)
        else:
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
            "engine": engine, "engine_reason": engine_reason,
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

