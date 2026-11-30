"""Multi-track audio mixing with real sidechain ducking and beat snapping.

Why this exists: the pilot renderer mixes exactly two things (voice + one music
bed) and ducks with a single 120 ms moving average. Every Android editor in the
top 10 does better with less: music, voice, SFX on separate tracks, a ducking
curve with an attack and a release, and cuts that land on the beat. A hard-gated
duck sounds "cheap" on a phone speaker, which is exactly the gap the Gemini
review flagged as "멀티트랙 오디오 부재".

Pure numpy — no ffmpeg, no network, so it is unit-testable in selftest.
"""
from __future__ import annotations

import numpy as np

SR = 44100


# ------------------------------------------------------------------- beats
def beat_grid(bpm: float, total: float, sr: int = SR) -> np.ndarray:
    """Beat times in seconds from 0 to `total`."""
    if bpm <= 0:
        return np.zeros(0, dtype=np.float32)
    step = 60.0 / bpm
    n = int(np.floor(total / step)) + 1
    return (np.arange(n, dtype=np.float32) * step)


def nearest_beat(t: float, beats: np.ndarray, tolerance: float = 0.12) -> float:
    """Snap t to the nearest beat, or keep t when it is further than tolerance."""
    if beats is None or len(beats) == 0:
        return t
    i = int(np.argmin(np.abs(beats - t)))
    b = float(beats[i])
    return b if abs(b - t) <= tolerance else t


def snap_cuts(times: list[float], bpm: float, total: float,
              tolerance: float = 0.12) -> list[float]:
    """Beat-align scene boundaries while keeping them strictly increasing."""
    beats = beat_grid(bpm, total)
    out: list[float] = []
    prev = 0.0
    for t in times:
        s = nearest_beat(float(t), beats, tolerance)
        if s <= prev + 0.05:
            s = float(t)
        out.append(max(s, prev + 0.05))
        prev = out[-1]
    return out


# ---------------------------------------------------------------- ducking
def _blocks(x: np.ndarray, block: int) -> np.ndarray:
    n = len(x) // block
    if n == 0:
        return np.zeros(1, dtype=np.float32)
    return np.abs(x[: n * block]).reshape(n, block).max(axis=1).astype(np.float32)


def duck_gain(voice: np.ndarray, sr: int = SR, depth: float = 0.6,
              attack: float = 0.02, release: float = 0.28,
              block_s: float = 0.01) -> np.ndarray:
    """Sidechain gain curve (1.0 = no duck) with an attack and a release.

    Fast attack so the first syllable is never masked, slow release so the bed
    breathes back instead of pumping — the audible difference between a phone
    edit and a broadcast mix.
    """
    block = max(1, int(sr * block_s))
    env = _blocks(voice, block)
    peak = float(np.percentile(env[env > 1e-4], 85)) if np.any(env > 1e-4) else 1.0
    env = np.clip(env / (peak + 1e-9), 0, 1)
    # one-pole smoothing over blocks (cheap and monotone enough for audio gain)
    a_att = 1 - np.exp(-block_s / max(1e-3, attack))
    a_rel = 1 - np.exp(-block_s / max(1e-3, release))
    g = np.ones(len(env), dtype=np.float32)
    cur = 0.0
    for i, v in enumerate(env):
        a = a_att if v > cur else a_rel
        cur = cur + a * (float(v) - cur)
        g[i] = 1.0 - depth * cur
    out = np.repeat(g, block)
    if len(out) < len(voice):
        out = np.pad(out, (0, len(voice) - len(out)), mode="edge")
    return out[: len(voice)]


# --------------------------------------------------------------------- mix
def _pad_to(x: np.ndarray, n: int) -> np.ndarray:
    if len(x) >= n:
        return x[:n]
    return np.pad(x, (0, n - len(x)))


def add_track(buf: np.ndarray, sig: np.ndarray, at: float = 0.0, gain: float = 1.0,
              sr: int = SR) -> np.ndarray:
    i = int(max(0.0, at) * sr)
    if i >= len(buf):
        return buf
    n = min(len(sig), len(buf) - i)
    buf[i:i + n] += sig[:n] * gain
    return buf


def soft_limit(x: np.ndarray, ceiling: float = 0.98) -> np.ndarray:
    """tanh knee above ~0.7 so summed tracks never clip (ffmpeg stays linear)."""
    x = np.asarray(x, dtype=np.float32)
    ax = np.abs(x)
    over = ax > 0.7
    if np.any(over):
        x = x.copy()
        x[over] = np.sign(x[over]) * (0.7 + (ceiling - 0.7) * np.tanh((ax[over] - 0.7) / (ceiling - 0.7)))
    return np.clip(x, -1.0, 1.0)


def mix_tracks(voice: np.ndarray, total: float, music: np.ndarray | None = None,
               sfx: list[tuple[np.ndarray, float, float]] | None = None,
               music_gain: float = 0.85, voice_gain: float = 0.95,
               depth: float = 0.6, sr: int = SR) -> np.ndarray:
    """Voice + music(ducked by voice) + any number of SFX cues → one mono mix.

    `sfx` items are (signal, start_seconds, gain). Returns float32 in [-1, 1].
    """
    n = int(total * sr)
    v = _pad_to(np.asarray(voice, dtype=np.float32), n)
    buf = np.zeros(n, dtype=np.float32)
    if music is not None and len(music):
        m = _pad_to(np.asarray(music, dtype=np.float32), n)
        m = m * duck_gain(v, sr, depth=depth)[:n]
        buf += m * music_gain
    for sig, at, gain in (sfx or []):
        buf = add_track(buf, np.asarray(sig, dtype=np.float32), at, gain, sr)
    buf += v * voice_gain
    return soft_limit(buf)


def track_report(voice: np.ndarray, mix: np.ndarray, sr: int = SR) -> dict:
    """Numbers a QA gate can assert on (peak, ducked window, vocal headroom)."""
    v = np.asarray(voice, dtype=np.float32)
    m = np.asarray(mix, dtype=np.float32)
    g = duck_gain(v, sr)
    speaking = np.abs(v) > 0.02
    return {
        "peak": float(np.max(np.abs(m))) if len(m) else 0.0,
        "duck_min": float(np.min(g)) if len(g) else 1.0,
        "duck_silence": float(np.median(g[~speaking])) if np.any(~speaking) else 1.0,
        "seconds": round(len(m) / sr, 3),
    }
