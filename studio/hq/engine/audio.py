"""v3 쇼츠 오디오 — edge-tts 나레이션 + 자체 합성 BGM/SFX (저작권 100% 안전, $0).
"""
from __future__ import annotations
import asyncio, os, subprocess, wave, json, math
import numpy as np

SR = 48000
FF = None


def ffmpeg_bin():
    global FF
    if FF is None:
        import imageio_ffmpeg
        FF = imageio_ffmpeg.get_ffmpeg_exe()
    return FF


def run(cmd):
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"cmd failed: {' '.join(map(str,cmd))}\n{p.stderr.decode()[-3000:]}")
    return p


def wav_dur(path):
    with wave.open(path, 'rb') as w:
        return w.getnframes() / w.getframerate()


def read_wav(path):
    with wave.open(path, 'rb') as w:
        n = w.getnframes(); ch = w.getnchannels()
        data = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
    if ch == 2:
        data = data.reshape(-1, 2).mean(axis=1)
    return data


def write_wav(path, x, sr=SR):
    x = np.clip(x, -1, 1)
    if x.ndim == 1:
        x = np.stack([x, x], axis=1)
    pcm = (x * 32767).astype(np.int16)
    with wave.open(path, 'wb') as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(pcm.tobytes())


# ----------------------------- narration -----------------------------
async def _tts_one(text, voice, rate, out_mp3):
    import edge_tts
    c = edge_tts.Communicate(text, voice, rate=rate)
    await c.save(out_mp3)


def tts_line(text, voice, rate, out_wav):
    # [voice-clone] SHORTS_VOICE_PROFILE=voices/john 이면 등록한 실사람 목소리로 합성.
    # 없으면 기존 edge-tts 경로 그대로. 정본: repos/shorts-studio/studio/voice
    prof_dir = os.environ.get('SHORTS_VOICE_PROFILE', '').strip()
    if prof_dir:
        try:
            from voice import engines, profile
            prof = profile.VoiceProfile.load(prof_dir)
            eng = engines.pick_engine(prof)
            res = eng.synthesize(prof, text=text, tone=os.environ.get('SHORTS_VOICE_TONE', 'explain'),
                                 out_path=out_wav)
            return res['duration_s']
        except Exception as e:  # 복제 실패가 렌더 전체를 죽이지 않게 폴백
            print(f'[voice-clone] 합성 실패 -> edge-tts 폴백: {e}', flush=True)
    mp3 = out_wav.replace('.wav', '.mp3')
    for attempt in range(3):
        try:
            asyncio.run(_tts_one(text, voice, rate, mp3))
            break
        except Exception as e:
            if attempt == 2:
                raise
    tmp = out_wav.replace('.wav', '.raw.wav')
    run([ffmpeg_bin(), '-y', '-i', mp3, '-ac', '1', '-ar', str(SR),
         '-af', 'highpass=f=85,acompressor=threshold=-18dB:ratio=2.5:attack=6:release=180', tmp])
    # trim leading/trailing silence, keep 60ms pad
    x = read_wav(tmp)
    idx = np.where(np.abs(x) > 0.012)[0]
    if len(idx):
        pad = int(0.06 * SR)
        a = max(0, idx[0] - pad); b = min(len(x), idx[-1] + pad)
        x = x[a:b]
    write_wav(out_wav, x)
    try:
        os.remove(tmp)
    except OSError:
        pass
    return wav_dur(out_wav)


# ------------------------------- synth -------------------------------
def note_hz(semi_from_a4):
    return 440.0 * (2 ** (semi_from_a4 / 12.0))


def env_adsr(n, a, d, s, r, sr=SR):
    a_n, d_n, r_n = int(a * sr), int(d * sr), int(r * sr)
    s_n = max(0, n - a_n - d_n - r_n)
    e = np.concatenate([
        np.linspace(0, 1, max(1, a_n), endpoint=False),
        np.linspace(1, s, max(1, d_n), endpoint=False),
        np.full(s_n, s),
        np.linspace(s, 0, max(1, r_n)),
    ])
    return e[:n] if len(e) >= n else np.pad(e, (0, n - len(e)))


def tone(freq, n, amp=1.0, timbre=(1.0, .32, .14, .05), sr=SR, detune=0.0):
    t = np.arange(n) / sr
    out = np.zeros(n)
    for i, a in enumerate(timbre):
        out += a * np.sin(2 * np.pi * freq * (i + 1) * (1 + detune) * t + i * 0.7)
    return out * amp


def lowpass(x, cutoff, sr=SR):
    # one-pole
    a = math.exp(-2 * math.pi * cutoff / sr)
    y = np.empty_like(x); acc = 0.0
    for i in range(len(x)):
        acc = (1 - a) * x[i] + a * acc
        y[i] = acc
    return y


def lowpass_fast(x, cutoff, sr=SR):
    """FFT brickwall-ish (soft) lowpass — fast for long buffers."""
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / sr)
    H = 1 / (1 + (f / cutoff) ** 4)
    return np.fft.irfft(X * H, len(x))


def highpass_fast(x, cutoff, sr=SR):
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / sr)
    H = 1 / (1 + (cutoff / np.maximum(f, 1e-9)) ** 4)
    return np.fft.irfft(X * H, len(x))


def make_bgm(total, bpm=94, key=0, seed=3, energy=1.0):
    """Am7 - Fmaj7 - Cmaj7 - G6 진행의 미니멀 일렉트로닉. key: 반음 전조."""
    rng = np.random.default_rng(seed)
    n = int((total + 1.5) * SR)
    beat = 60.0 / bpm
    bar = beat * 4
    # chord degrees (semitone offsets from A2)
    A2 = -24
    prog = [
        ([0, 3, 7, 10], 0),    # Am7
        ([-4, 0, 3, 7], 1),    # Fmaj7
        ([3, 7, 10, 14], 2),   # Cmaj7
        ([-2, 2, 5, 9], 3),    # G6
    ]
    pad = np.zeros(n)
    arp = np.zeros(n)
    bass = np.zeros(n)
    for ci, (chord, idx) in enumerate(prog):
        for rep in range(int(np.ceil((total + 1.5) / (bar * 2)))):
            t0 = (ci + rep * 4) * bar
            if t0 >= total + 1.5:
                continue
            dur = bar
            s0 = int(t0 * SR); s1 = min(n, int((t0 + dur) * SR))
            if s1 - s0 < 100:
                continue
            ln = s1 - s0
            e = env_adsr(ln, 0.35, 0.25, 0.75, 0.5)
            for j, semi in enumerate(chord):
                f = note_hz(A2 + semi + key)
                pad[s0:s1] += tone(f, ln, 0.055 * e, detune=0.0012 * (1 if j % 2 else -1))
                pad[s0:s1] += tone(f * 1.003, ln, 0.035 * e)
            # bass
            b = note_hz(A2 + chord[0] - 12 + key)
            bl = int(beat * 1.6 * SR)
            be = np.exp(-np.arange(bl) / (SR * 0.35))
            seg = (tone(b, bl, .30) + tone(b * 2, bl, .06)) * be
            for k in (0, 2):
                p = s0 + int(k * beat * SR)
                if p + bl < n:
                    bass[p:p + bl] += seg
            # arpeggio 16ths
            seq = [chord[0] + 12, chord[2] + 12, chord[1] + 12, chord[3] + 12,
                   chord[2] + 24, chord[1] + 12, chord[3] + 12, chord[2] + 12]
            step = beat / 2
            k = 0
            tt = 0.0
            while tt < dur - .02:
                f = note_hz(A2 + seq[k % len(seq)] + key)
                ln2 = int(step * SR * 1.4)
                p = s0 + int(tt * SR)
                if p + ln2 < n:
                    ae = np.exp(-np.arange(ln2) / (SR * 0.09))
                    arp[p:p + ln2] += tone(f, ln2, 0.075 * (0.75 + 0.25 * rng.random()), timbre=(1, .18, .06)) * ae
                tt += step; k += 1

    # drums
    kick = np.zeros(n); snare = np.zeros(n); hats = np.zeros(n)
    total_beats = int((total + 1.5) / beat)
    for bi in range(total_beats):
        p0 = int(bi * beat * SR)
        # kick on 1,3 ; also 8th pickup occasionally
        if bi % 4 in (0, 2):
            ln = int(.34 * SR)
            if p0 + ln < n:
                t = np.arange(ln) / SR
                f = 118 * np.exp(-t * 22) + 46
                ph = 2 * np.pi * np.cumsum(f) / SR
                k = np.sin(ph) * np.exp(-t * 9.5)
                kick[p0:p0 + ln] += k * 0.85
        if bi % 4 in (1, 3):
            ln = int(.22 * SR)
            if p0 + ln < n:
                nz = rng.standard_normal(ln)
                nz = highpass_fast(nz, 1400)
                e = np.exp(-np.arange(ln) / (SR * .05))
                snare[p0:p0 + ln] += nz * e * 0.20
        for sub in (0, 0.5):
            p = p0 + int(sub * beat * SR)
            ln = int(.06 * SR)
            if p + ln < n:
                nz = rng.standard_normal(ln)
                nz = highpass_fast(nz, 6000)
                e = np.exp(-np.arange(ln) / (SR * .012))
                hats[p:p + ln] += nz * e * (0.10 if sub else 0.07)

    # sidechain duck on pad
    duck = np.ones(n)
    for bi in range(total_beats):
        if bi % 4 in (0, 2):
            p0 = int(bi * beat * SR)
            ln = int(.42 * SR)
            if p0 + ln < n:
                duck[p0:p0 + ln] = np.minimum(duck[p0:p0 + ln], 1 - 0.55 * np.exp(-np.arange(ln) / (SR * .12)))

    pad = pad * duck
    bass = bass * np.minimum(1, duck + .15)

    # stereo
    left = pad * 1.0 + arp * 0.45 + bass * 0.9 + kick * 0.9 + snare * 0.7 + hats * 0.55
    right = pad * 0.92 + arp * 0.75 + bass * 0.9 + kick * 0.9 + snare * 0.75 + hats * 0.4
    mix = np.stack([left, right], axis=1)

    mix = np.stack([lowpass_fast(mix[:, 0], 11000), lowpass_fast(mix[:, 1], 11000)], axis=1)
    mix = np.stack([highpass_fast(mix[:, 0], 38), highpass_fast(mix[:, 1], 38)], axis=1)
    # fade in/out
    fi = int(0.6 * SR); fo = int(2.0 * SR)
    mix[:fi] *= np.linspace(0, 1, fi)[:, None]
    mix[-fo:] *= np.linspace(1, 0, fo)[:, None]
    mix *= energy / (np.max(np.abs(mix)) + 1e-9) * 0.55
    return mix


def sfx_impact(sr=SR):
    n = int(.7 * sr); t = np.arange(n) / sr
    f = 70 * np.exp(-t * 6) + 42
    ph = 2 * np.pi * np.cumsum(f) / sr
    body = np.sin(ph) * np.exp(-t * 5.2) * .9
    nz = lowpass_fast(np.random.default_rng(1).standard_normal(n), 900) * np.exp(-t * 26) * .35
    return body + nz


def sfx_pop(sr=SR):
    n = int(.16 * sr); t = np.arange(n) / sr
    f = 380 + 900 * (t / t[-1]) ** .6
    ph = 2 * np.pi * np.cumsum(f) / sr
    return np.sin(ph) * np.exp(-t * 26) * .75


def sfx_whoosh(sr=SR):
    n = int(.55 * sr); t = np.arange(n) / sr
    rng = np.random.default_rng(5)
    nz = rng.standard_normal(n)
    shape = np.sin(np.pi * (t / t[-1]) ** .8) ** 1.6
    body = lowpass_fast(nz, 2600) * shape
    body = highpass_fast(body, 400)
    sweep = np.sin(2 * np.pi * np.cumsum(260 + 1500 * (t / t[-1]) ** 2) / sr) * shape * .18
    return (body * .8 + sweep) * .55


def sfx_tick(sr=SR):
    n = int(.045 * sr); t = np.arange(n) / sr
    return np.sin(2 * np.pi * 2400 * t) * np.exp(-t * 120) * .4


def sfx_riser(dur=1.6, sr=SR):
    n = int(dur * sr); t = np.arange(n) / sr
    rng = np.random.default_rng(9)
    nz = rng.standard_normal(n)
    body = highpass_fast(nz, 1200) * (t / t[-1]) ** 2.2
    tone_ = np.sin(2 * np.pi * np.cumsum(220 * (2 ** (t / t[-1] * 2.2))) / sr) * (t / t[-1]) ** 3 * .12
    return (body * .5 + tone_) * .55


def place(buf, sig, at, gain=1.0, pan=0.0):
    """Place mono sig into stereo buffer at time `at` (sec)."""
    s0 = int(at * SR)
    if s0 >= len(buf):
        return
    n = min(len(sig), len(buf) - s0)
    if n <= 0:
        return
    l = sig[:n] * gain * (1 - max(0, pan) * .35)
    r = sig[:n] * gain * (1 + min(0, pan) * .35)
    buf[s0:s0 + n, 0] += l
    buf[s0:s0 + n, 1] += r


def build_audio(show, beats, total, out_wav, voice_dir):
    n = int((total + 1.2) * SR)
    voice_buf = np.zeros((n, 2))
    voice_ref = np.zeros(n)
    sfx = np.zeros((n, 2))

    # narration
    for i, b in enumerate(beats):
        p = os.path.join(voice_dir, f"v{i:02d}.wav")
        sig = read_wav(p)
        peak = np.max(np.abs(sig)) + 1e-9
        sig = sig / peak * 0.92
        place(voice_buf, sig, b["t0"] + 0.18, 0.95)
        # keep a reference copy for ducking sidechain
        s0 = int((b["t0"] + 0.18) * SR)
        m = min(len(sig), n - s0)
        voice_ref[s0:s0 + m] += sig[:m]

    bgm = make_bgm(total, bpm=show.get("bpm", 94), key=show.get("key", 0), seed=show.get("seed", 3))
    bgm = bgm[:n]

    # sidechain duck bgm under narration
    env = np.abs(voice_ref)
    # smooth envelope
    k = int(.12 * SR)
    kern = np.ones(k) / k
    env = np.convolve(env, kern, mode='same')
    duck = 1 - 0.55 * np.clip(env / (np.max(env) + 1e-9) * 1.6, 0, 1)

    # SFX cues
    place(sfx, sfx_impact(), beats[0]["t0"] + 0.02, 0.55)
    last_t = 0
    for i, b in enumerate(beats[1:], start=1):
        place(sfx, sfx_whoosh(), b["t0"] - 0.12, 0.35, pan=(-.4 if i % 2 else .4))
    # sticker pop on each hook
    for b in beats:
        if b["type"] == "hook":
            place(sfx, sfx_pop(), b["t0"] + 1.30, 0.5)
    # counter ticks on stat
    for b in beats:
        if b["type"] == "stat":
            for k in range(7):
                place(sfx, sfx_tick(), b["t0"] + 0.15 + k * 0.095, 0.18, pan=-.2)
            place(sfx, sfx_pop(), b["t0"] + 0.95, 0.35)
    # riser into closing
    for b in beats:
        if b["type"] == "closing":
            place(sfx, sfx_riser(1.5), b["t0"] - 1.55, 0.33)
            place(sfx, sfx_impact(), b["t0"] + 0.18, 0.4)

    mix = np.zeros((n, 2))
    mix += voice_buf
    mix += bgm * 0.30 * duck[:, None]
    mix += sfx
    # gentle bus comp + limiter
    mix = np.tanh(mix * 1.15) * 0.92
    write_wav(out_wav, mix)
    return out_wav


def master(in_wav, out_wav, i=-14.0, tp=-1.5):
    run([ffmpeg_bin(), '-y', '-i', in_wav,
         '-af', f'loudnorm=I={i}:TP={tp}:LRA=9',
         '-ar', '48000', '-c:a', 'pcm_s16le', out_wav])
    return out_wav


def measure_lufs(path):
    p = subprocess.run([ffmpeg_bin(), '-i', path, '-af', 'ebur128=peak=true', '-f', 'null', '-'],
                       capture_output=True)
    txt = p.stderr.decode()
    import re
    m = re.findall(r'I:\s+(-?\d+\.\d+) LUFS', txt)
    return float(m[-1]) if m else None
