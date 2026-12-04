"""녹음 등록용 전처리 + 품질 측정.

폰으로 녹음한 m4a/3gp는 대개
  · 48kHz 스테레오/모노 AAC
  · 앞뒤 무음이 길고, 핸들링 노이즈·저역 럼블이 큼
  · 말소리가 -25dBFS 근처로 작고, 클릭(터치음)만 풀스케일
그래서 복제 모델에 넣기 전에 정리한다:

  1) 모노 · 24kHz WAV 변환
  2) 하이패스(60Hz) + 스펙트럴 노이즈 제거(afftdn) + 라우드니스 정규화(-19 LUFS)
  3) 무음 트림(문장 단위 분할용): 에너지 기반, 앞뒤 60ms 패드
  4) 품질 측정: 피크/클리핑, 말소리 대역(300~3400Hz) 비중, SNR 추정, 길이

ffmpeg는 imageio-ffmpeg 번들 바이너리를 우선 쓰고, 없으면 PATH의 ffmpeg를 쓴다.
"""
from __future__ import annotations

import math
import os
import re
import subprocess
import wave
from dataclasses import dataclass, field

import numpy as np

SAMPLE_RATE = 24_000


def ffmpeg_bin() -> str:
    env = os.environ.get("FFMPEG_BIN")
    if env and os.path.exists(env):
        return env
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # pragma: no cover - 환경마다 다름
        return "ffmpeg"


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(
            "ffmpeg 실패: " + " ".join(cmd) + "\n" + p.stderr.decode("utf-8", "ignore")[-2000:]
        )
    return p


def probe(path: str) -> dict:
    """길이/샘플레이트/채널. ffprobe 없이 ffmpeg -i stderr 파싱."""
    p = subprocess.run([ffmpeg_bin(), "-hide_banner", "-i", path], capture_output=True)
    err = p.stderr.decode("utf-8", "ignore")
    dur = 0.0
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", err)
    if m:
        h, mi, s = m.groups()
        dur = int(h) * 3600 + int(mi) * 60 + float(s)
    m = re.search(r"Audio: .*?, (\d+) Hz, (mono|stereo|[\d.]+(?:\(.*?\))?)", err)
    sr = int(m.group(1)) if m else 0
    return {"duration": round(dur, 3), "sample_rate": sr}


def to_wav(src: str, dst: str, sr: int = SAMPLE_RATE, denoise: bool = True) -> str:
    af = [
        # 폰 녹음의 저역 럼블 + 60Hz(한국 전원) 험을 먼저 걷어낸다.
        # 이걸 안 하면 스펙트럼상 에너지의 90%가 150Hz 아래에 깔려
        # "말소리 대역이 2%" 같은 잘못된 품질 판정이 나온다(실측).
        "highpass=f=90", "highpass=f=90",
        "bandreject=f=60:width_type=q:w=30", "bandreject=f=120:width_type=q:w=30",
        "bandreject=f=180:width_type=q:w=30",
    ]
    if denoise:
        # nr=12dB: 말소리를 지우지 않을 만큼만. 과하면 숨소리가 사라져 복제가 나빠진다.
        af += ["afftdn=nr=12:nf=-30:tn=1"]
    af += ["loudnorm=I=-19:TP=-2:LRA=9"]
    run([ffmpeg_bin(), "-y", "-v", "error", "-i", src,
         "-af", ",".join(af), "-ac", "1", "-ar", str(sr), dst])
    return dst


#: 말소리 정리 체인 — 통화 녹음처럼 숨소리·잡음이 섞인 원천에서
#: "먹먹해지지 않을 만큼만" 잡음을 걷어내는 기본값 (2026-12-03 실측으로 정함).
#:   highpass=100  저역 럼블·전원 험 제거 (사람 목소리 기본음 100Hz 이상은 보존)
#:   afftdn nf=-28 스펙트럴 노이즈 게이트 — 통화 잡음/숨소리의 "쉬익"만 깎음
#:   agate         말소리 사이 숨소리·키보드 소리를 -26dB까지 내림(완전 컷 아님)
SPEECH_CLEAN_AF = [
    "highpass=f=100",
    "afftdn=nr=14:nf=-28:tn=1",
    "agate=threshold=0.018:ratio=2:range=0.05:attack=8:release=200",
]


def clean_speech_af(loudnorm_i: float = -16.0, tp: float = -1.5, lra: float = 11.0,
                    gate: bool = False, denoise: bool = False, presence: float = 1.5) -> str:
    """말소리 정리 필터 문자열. 쇼츠는 -16 LUFS가 기준이다.

    2026-12-04 실측으로 기본값을 바꿨다. 예전 기본값은
    `highpass 100 + afftdn(nr=14, nf=-28) + agate + loudnorm` 이었는데,
    합성음에 이 체인을 걸면 800 Hz 위 성분이 거의 사라져 "먹먹한·코맹맹이" 소리가 됐다
    (합성음 2-4 kHz 에너지 4.0% → 0.02%, f99 3.9 kHz → 1.3 kHz).
    잡음 게이트와 스펙트럴 게이트는 이제 **명시적으로 켜야** 걸린다.
    대신 저역 럼블(80 Hz 이하)만 highpass 로 걷고, 명료도 대역을 살짝 올린다.
    """
    af: list[str] = ["highpass=f=80:poles=2"]
    if denoise:
        # nf=-50(기본 잡음바닥). nf=-28 은 말소리 고역을 잡음으로 오인해 지운다.
        af.append("afftdn=nr=10:nf=-50:tn=1")
    if gate:
        af.append("agate=threshold=0.018:ratio=2:range=0.05:attack=8:release=200")
    if presence:
        af.append("equalizer=f=240:t=q:w=1.1:g=-1.5")
        af.append(f"equalizer=f=3000:t=q:w=1.3:g={presence}")
    if loudnorm_i is not None:
        af.append(f"loudnorm=I={loudnorm_i}:TP={tp}:LRA={lra}")
    return ",".join(af)


def clean_speech(src: str, dst: str, sr: int = SAMPLE_RATE, loudnorm_i: float = -16.0,
                 gate: bool = False, denoise: bool = False) -> str:
    """레퍼런스/합성 음성 공통 후처리: 저역 럼블 제거 + 명료도 보정 + -16 LUFS."""
    run([ffmpeg_bin(), "-y", "-v", "error", "-i", src,
         "-af", clean_speech_af(loudnorm_i, gate=gate, denoise=denoise),
         "-ac", "1", "-ar", str(sr), dst])
    return dst


def read_wav(path: str) -> tuple[np.ndarray, int]:
    with wave.open(path) as w:
        n, ch, sr, sw = w.getnframes(), w.getnchannels(), w.getframerate(), w.getsampwidth()
        raw = w.readframes(n)
    if sw != 2:
        raise ValueError(f"16-bit PCM WAV만 지원: {path} (sampwidth={sw})")
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch == 2:
        x = x.reshape(-1, 2).mean(axis=1)
    return x, sr


def write_wav(path: str, x: np.ndarray, sr: int = SAMPLE_RATE) -> str:
    x = np.clip(x, -1.0, 1.0)
    pcm = (x * 32767).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return path


def frame_rms(x: np.ndarray, sr: int, win_ms: int = 30) -> np.ndarray:
    win = max(1, int(sr * win_ms / 1000))
    n = len(x) // win
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    fr = x[: n * win].reshape(n, win)
    return np.sqrt((fr ** 2).mean(axis=1) + 1e-12)


def trim_silence(x: np.ndarray, sr: int, thresh_db: float = -40.0, pad_ms: int = 60) -> np.ndarray:
    rms = frame_rms(x, sr)
    if len(rms) == 0:
        return x
    db = 20 * np.log10(rms + 1e-12)
    voiced = np.where(db > thresh_db)[0]
    if len(voiced) == 0:
        return x
    win = int(sr * 30 / 1000)
    a = max(0, voiced[0] * win - int(sr * pad_ms / 1000))
    b = min(len(x), (voiced[-1] + 1) * win + int(sr * pad_ms / 1000))
    return x[a:b]


def split_utterances(
    x: np.ndarray, sr: int, min_gap_ms: int = 450, min_len_ms: int = 900, thresh_db: float = -38.0
) -> list[tuple[int, int]]:
    """에너지 기반 문장 분할. 반환: [(start_sample, end_sample), ...]"""
    rms = frame_rms(x, sr)
    if len(rms) == 0:
        return []
    db = 20 * np.log10(rms + 1e-12)
    voiced = db > thresh_db
    win = int(sr * 30 / 1000)
    min_gap = int(min_gap_ms / 30)  # 프레임 수
    segs: list[list[int]] = []
    i = 0
    while i < len(voiced):
        if not voiced[i]:
            i += 1
            continue
        j = i
        gap = 0
        while j < len(voiced):
            if voiced[j]:
                gap = 0
            else:
                gap += 1
                if gap >= min_gap:
                    break
            j += 1
        end = j - gap
        if (end - i) * 30 >= min_len_ms:
            segs.append([i * win, min(len(x), (end + 1) * win)])
        i = j + 1
    return [(a, b) for a, b in segs]


def analyze(x: np.ndarray, sr: int) -> dict:
    """복제 레퍼런스로 쓸 수 있는지 판단할 지표."""
    dur = len(x) / sr if sr else 0.0
    peak = float(np.abs(x).max()) if len(x) else 0.0
    rms = float(np.sqrt((x ** 2).mean())) if len(x) else 0.0
    clip_ratio = float((np.abs(x) > 0.985).mean()) if len(x) else 0.0

    spec = np.abs(np.fft.rfft(x)) ** 2 if len(x) else np.zeros(1)
    fr = np.fft.rfftfreq(len(x), 1 / sr) if len(x) else np.zeros(1)
    total = float(spec.sum()) + 1e-12
    voice_band = float(spec[(fr >= 300) & (fr <= 3400)].sum()) / total
    low_band = float(spec[(fr < 150)].sum()) / total

    rms_db = 20 * math.log10(rms + 1e-12)
    peak_db = 20 * math.log10(peak + 1e-12)
    # 노이즈 플로어 = 프레임 RMS 하위 10% 지점, SNR = 중앙값 - 하위10%
    fr_rms = frame_rms(x, sr)
    if len(fr_rms):
        d = 20 * np.log10(fr_rms + 1e-12)
        noise = float(np.percentile(d, 10))
        speech = float(np.percentile(d, 90))
    else:
        noise, speech = -90.0, -90.0

    speech_frac = float(np.mean(20 * np.log10(frame_rms(x, sr) + 1e-12) > -38)) if len(fr_rms) else 0.0

    return {
        "duration_s": round(dur, 2),
        "sample_rate": sr,
        "rms_db": round(rms_db, 1),
        "peak_db": round(peak_db, 1),
        "clip_ratio": round(clip_ratio, 5),
        "voice_band_ratio": round(voice_band, 3),
        "low_band_ratio": round(low_band, 3),
        "noise_floor_db": round(noise, 1),
        "snr_db": round(speech - noise, 1),
        "speech_fraction": round(speech_frac, 3),
    }


@dataclass
class QualityReport:
    ok: bool
    issues: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    def summary(self) -> str:
        m = self.metrics
        state = "통과" if self.ok else "주의"
        bits = [
            f"{state} · {m.get('duration_s')}s",
            f"SNR {m.get('snr_db')}dB",
            f"말소리대역 {round(m.get('voice_band_ratio', 0) * 100)}%",
            f"저역 {round(m.get('low_band_ratio', 0) * 100)}%",
            f"피크 {m.get('peak_db')}dBFS",
        ]
        if self.issues:
            bits.append("지적: " + "; ".join(self.issues))
        return " | ".join(bits)


def gate(metrics: dict, min_sec: float = 3.0, max_sec: float = 30.0) -> QualityReport:
    issues: list[str] = []
    if metrics["duration_s"] < min_sec:
        issues.append(f"너무 짧음({metrics['duration_s']}s < {min_sec}s)")
    if metrics["duration_s"] > max_sec:
        issues.append(f"너무 김({metrics['duration_s']}s > {max_sec}s) — 문장 단위로 나눠 등록")
    if metrics["snr_db"] < 15:
        issues.append(f"잡음 대비 말소리 낮음(SNR {metrics['snr_db']}dB)")
    if metrics["voice_band_ratio"] < 0.10:
        issues.append(
            "말소리 대역(300~3400Hz) 에너지가 너무 적음 — 마이크 막힘/저역 럼블 의심, "
            "입을 마이크 가까이 대고 다시 녹음 권장"
        )
    if metrics["clip_ratio"] > 0.01:
        issues.append("클리핑 구간 있음(터치음 등)")
    if metrics["speech_fraction"] < 0.4:
        issues.append(f"무음 비중 큼(발화 {round(metrics['speech_fraction'] * 100)}%)")
    return QualityReport(ok=len(issues) == 0, issues=issues, metrics=metrics)
