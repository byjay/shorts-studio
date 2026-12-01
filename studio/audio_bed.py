"""Audio bed: synthesized lo-fi/modern instrumental + transition SFX.

No third-party samples are used, so the bed is safe to publish. Levels are
built so the narration sits on top and the whole mix is normalized to -15 LUFS
at encode time.
"""
from __future__ import annotations

import math

import numpy as np

SR = 44100


def _env(n: int, attack: float, decay: float, sr: int = SR) -> np.ndarray:
    a = max(1, int(attack * sr))
    d = max(1, int(decay * sr))
    e = np.ones(n, dtype=np.float32)
    if a < n:
        e[:a] = np.linspace(0, 1, a) ** 1.5
    rel = np.exp(-np.linspace(0, 5, min(d, n)))
    e[n - len(rel):] *= rel
    return e


def _lowpass(x: np.ndarray, cutoff: float, sr: int = SR) -> np.ndarray:
    a = math.exp(-2 * math.pi * cutoff / sr)
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):
        acc = (1 - a) * x[i] + a * acc
        y[i] = acc
    return y


def _lowpass_fast(x: np.ndarray, cutoff: float, sr: int = SR, passes: int = 2):
    """Cheap one-pole cascade implemented with a recursive filter via scipy-free lfilter."""
    a = math.exp(-2 * math.pi * cutoff / sr)
    b = 1 - a
    y = x.astype(np.float32)
    for _ in range(passes):
        out = np.empty_like(y)
        acc = 0.0
        for i in range(len(y)):
            acc = b * y[i] + a * acc
            out[i] = acc
        y = out
    return y


NOTE = {n: 440.0 * 2 ** ((i - 9) / 12) for i, n in enumerate(
    ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"])}


def hz(name: str, octave: int) -> float:
    return NOTE[name] * 2 ** (octave - 4)


def chord(root: str, octave: int, kind: str) -> list[float]:
    iv = {"maj7": [0, 4, 7, 11], "m7": [0, 3, 7, 10], "maj9": [0, 4, 7, 11, 14],
          "m9": [0, 3, 7, 10, 14], "6": [0, 4, 7, 9], "sus2": [0, 2, 7, 12]}[kind]
    base = hz(root, octave)
    return [base * 2 ** (i / 12) for i in iv]


def _pluck(f: float, dur: float, amp: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    sig = (np.sin(2 * np.pi * f * t) * 0.62
           + np.sin(2 * np.pi * f * 2 * t) * 0.18
           + np.sin(2 * np.pi * f * 3 * t) * 0.07)
    sig *= np.exp(-t * 9.0)
    return (sig * amp).astype(np.float32)


def _pad(freqs: list[float], dur: float, amp: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    sig = np.zeros(n, dtype=np.float32)
    for f in freqs:
        for det in (-0.0015, 0.0, 0.0016):
            ph = np.random.RandomState(int(f * 10) % 99991).rand() * 6.28
            sig += np.sin(2 * np.pi * f * (1 + det) * t + ph).astype(np.float32)
    sig /= (len(freqs) * 3)
    sig = _lowpass_fast(sig, 1400, passes=1)
    e = np.ones(n, dtype=np.float32)
    a = int(0.35 * SR)
    r = int(0.55 * SR)
    e[:a] = np.linspace(0, 1, a) ** 1.4
    e[n - r:] *= np.linspace(1, 0, r) ** 1.2
    trem = 1 + 0.06 * np.sin(2 * np.pi * 0.28 * t)
    return (sig * e * trem * amp).astype(np.float32)


def _kick(amp: float) -> np.ndarray:
    n = int(0.30 * SR)
    t = np.arange(n) / SR
    f = 96 * np.exp(-t * 26) + 44
    sig = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 12)
    return (sig * amp).astype(np.float32)


def _hat(amp: float, dur: float = 0.05) -> np.ndarray:
    n = int(dur * SR)
    rng = np.random.RandomState(3)
    sig = rng.normal(0, 1, n).astype(np.float32)
    sig = sig - _lowpass_fast(sig, 6500, passes=1)
    sig *= np.exp(-np.linspace(0, 6, n))
    return (sig * amp).astype(np.float32)


def _shaker(amp: float) -> np.ndarray:
    n = int(0.09 * SR)
    rng = np.random.RandomState(11)
    sig = rng.normal(0, 1, n).astype(np.float32)
    sig = sig - _lowpass_fast(sig, 4200, passes=1)
    e = np.exp(-np.linspace(0, 8, n))
    return (sig * e * amp).astype(np.float32)


def _add(buf: np.ndarray, sig: np.ndarray, at: float, gain: float = 1.0):
    i = int(at * SR)
    if i >= len(buf):
        return
    n = min(len(sig), len(buf) - i)
    buf[i:i + n] += sig[:n] * gain


def make_bed(total: float, seed: int = 0, bpm: float = 96.0) -> np.ndarray:
    """A calm, modern instrumental bed of exactly `total` seconds."""
    rng = np.random.RandomState(seed)
    n = int(total * SR) + SR // 5
    buf = np.zeros(n, dtype=np.float32)

    beat = 60.0 / bpm
    bar = beat * 4
    prog = [("F", "maj9"), ("C", "maj7"), ("G", "6"), ("A", "m9")]
    roots = {"F": 2, "C": 3, "G": 2, "A": 2}

    t = 0.6
    idx = 0
    while t < total + 0.2:
        root, kind = prog[idx % len(prog)]
        notes = chord(root, roots[root] + 1, kind)
        pad = _pad(notes, bar + 0.7, 0.16)
        _add(buf, pad, t, 1.0)
        # bass: root on 1 and 3.5
        b = np.sin(2 * np.pi * hz(root, 1) * np.arange(int(beat * 0.9 * SR)) / SR)
        b *= np.exp(-np.linspace(0, 3, len(b)))
        _add(buf, (b * 0.20).astype(np.float32), t, 1.0)
        _add(buf, (b * 0.14).astype(np.float32), t + beat * 2.5, 1.0)
        # arpeggio: 8ths, skipping some for air
        pattern = [0, 2, 1, 3, 2, 3, 1, 2]
        for k in range(8):
            if k in (3, 6) and idx % 2 == 1:
                continue
            f = notes[pattern[k] % len(notes)] * 2
            _add(buf, _pluck(f, 0.42, 0.085 if k % 2 == 0 else 0.06), t + k * beat / 2)
        # drums
        for k in (0, 2):
            _add(buf, _kick(0.30 if k == 0 else 0.22), t + k * beat)
        for k in range(8):
            if k % 2 == 0:
                _add(buf, _hat(0.017), t + k * beat / 2)
            else:
                _add(buf, _hat(0.010, 0.035), t + k * beat / 2)
        for k in range(4):
            _add(buf, _shaker(0.007), t + k * beat + beat * 0.5)
        t += bar
        idx += 1

    # air / noise floor
    noise = rng.normal(0, 1, n).astype(np.float32)
    noise = _lowpass_fast(noise, 900, passes=2)
    buf += noise * 0.006

    # gentle bus compression so the bed sits still under the voice
    buf = np.tanh(buf * 1.6) * 0.55
    # top-and-tail fade
    fi, fo = int(0.6 * SR), int(1.0 * SR)
    buf[:fi] *= np.linspace(0, 1, fi)
    buf[-fo:] *= np.linspace(1, 0, fo)
    buf = buf[:int(total * SR)]
    # level the bed to a constant, voice-friendly RMS (-27 dBFS)
    rms = float(np.sqrt(np.mean(buf ** 2))) + 1e-9
    buf *= 0.045 / rms
    return buf


def whoosh(dur: float = 0.55, amp: float = 0.16, up: bool = True) -> np.ndarray:
    n = int(dur * SR)
    rng = np.random.RandomState(5)
    noise = rng.normal(0, 1, n).astype(np.float32)
    sig = _lowpass_fast(noise, 1800, passes=2)
    sig = sig - _lowpass_fast(sig, 320, passes=1)
    t = np.linspace(0, 1, n)
    e = np.sin(np.pi * (t ** (0.7 if up else 1.4))) ** 1.6
    return (sig * e * amp).astype(np.float32)


def tick(amp: float = 0.05) -> np.ndarray:
    n = int(0.045 * SR)
    t = np.arange(n) / SR
    sig = (np.sin(2 * np.pi * 1450 * t) * 0.6 + np.sin(2 * np.pi * 2300 * t) * 0.25)
    sig *= np.exp(-t * 90)
    return (sig * amp).astype(np.float32)


def _moving_average(x: np.ndarray, win: int) -> np.ndarray:
    """Box filter in O(n) — same result as np.convolve(x, ones/win, "same").

    np.convolve with a 5,292-tap kernel is O(n*m) (billions of ops for a 17 s
    clip); cumulative sums make it linear, which cut render time and peak memory.
    """
    c = np.concatenate(([0.0], np.cumsum(x, dtype=np.float64)))
    idx = np.arange(len(x))
    lo = np.clip(idx - win // 2, 0, len(x))
    hi = np.clip(idx - win // 2 + win, 0, len(x))
    return ((c[hi] - c[lo]) / win).astype(np.float32)


def duck(bed: np.ndarray, voice: np.ndarray, amount: float = 0.45) -> np.ndarray:
    """Simple envelope follower that pulls the bed down under the narration."""
    n = min(len(bed), len(voice))
    v = np.abs(voice[:n]).astype(np.float32)
    win = int(0.12 * SR)
    env = _moving_average(v, win)
    # 내레이션이 없는 편(무음 voice)에서 np.percentile 빈 배열은 IndexError 로 죽는다.
    # 2026-12-01 CI: 병렬 렌더가 음성 없이 mix 를 만들려다 여기서 죽고 순차로 되돌아갔다.
    loud = env[env > 1e-4]
    if loud.size == 0:
        return bed.copy()
    env = np.clip(env / (np.percentile(loud, 80) + 1e-6), 0, 1)
    gain = 1 - amount * env
    out = bed.copy()
    out[:n] *= gain
    return out
