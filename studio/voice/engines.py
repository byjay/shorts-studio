"""합성 엔진.

세 갈래를 같은 인터페이스로 감싼다:

  LocalCrispASR  -- 로컬 CPU에서 CrispASR(ggml) 바이너리 + CosyVoice3 0.5B(Apache-2.0)
                    존 님 목소리 레퍼런스(음성+대본)로 제로샷 복제. 이 서버(4GB/2코어)에서도 돈다.
  HttpEngine     -- 같은 CrispASR 서버를 GPU(Colab T4 등)에 띄워 OpenAI 호환 API로 호출.
                    대역폭만 있으면 Qwen3-TTS 1.7B 등 더 큰 모델로 같은 프로필을 그대로 쓴다.
  EdgeEngine     -- 마지막 폴백(ko-KR 신경망 음성). 목소리 복제 아님.

엔진 선택 우선순위 (profile.engine == "auto"):
  1) SHORTS_TTS_URL 이 있으면 HttpEngine
  2) CrispASR 바이너리가 있으면 LocalCrispASR
  3) 그 외 EdgeEngine
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request

from . import preprocess

#: 음성 복제는 "본인 목소리"만 등록한다는 전제. CrispASR은 이 확인 없이는 복제를 거부한다.
CONSENT_FLAG = "--i-have-rights"

#: 로컬 CPU에서 한 프로세스가 감당할 수 있는 글자 수.
#: 실측(2026-12-04, 2.5 GB 박스): 22자(4초대)는 hift_decode `alloc_graph failed` 로 죽는다.
#: 9자(2.8초)는 정상. 안전하게 10자로 잡고 넘으면 어절/절 단위로 나눈다.
LOCAL_MAX_CHARS = int(os.environ.get("SHORTS_TTS_MAX_CHARS", "10"))


def split_text(text: str, max_chars: int = LOCAL_MAX_CHARS) -> list[str]:
    """문장 → 절 → 어절 순서로 잘게 나눠 max_chars 이하 조각으로 묶는다.

    숫자는 조각 경계가 되지 않는다. 2026-12-03 수리: 예전에는 `7,150원` 이 `7,` / `150원`,
    `2.5L` 이 `2.` / `5L` 로 갈려 따로 합성돼 "칠, 백오십원"·"이. 오엘"로 읽혔고, 글자 수
    강제 분할이 어절 한가운데(`중간값은 7,`)를 잘랐다. 이제 소수점·천 단위 쉼표 뒤가 숫자면
    자르지 않고, 길이 초과는 공백(어절) 단위로 나눈다. 한 어절이 한도보다 길 때만 글자로 자른다.
    """
    import re

    text = text.strip()
    if len(text) <= max_chars:
        return [text] if text else []
    # 1차: 문장 단위 — 뒤가 숫자인 점(2.5)은 소수점이다
    parts = re.split(r"(?<=[.!?。？！])(?!\d)\s*", text)
    # 2차: 아직 길면 쉼표 단위 — 뒤가 숫자인 쉼표(7,150)는 천 단위 구분이다
    out: list[str] = []
    for p in parts:
        if len(p) <= max_chars:
            out.append(p)
            continue
        for q in re.split(r"(?<=[,،、])(?!\d)\s*", p):
            out.append(q)
    # 3차: 그래도 길면 어절(공백) 단위로, 어절 하나가 한도보다 길 때만 글자 수로
    chunks: list[str] = []
    for p in out:
        p = p.strip()
        if not p:
            continue
        if len(p) <= max_chars:
            chunks.append(p)
            continue
        piece = ""
        for w in p.split():
            while len(w) > max_chars:
                if piece:
                    chunks.append(piece)
                    piece = ""
                chunks.append(w[:max_chars])
                w = w[max_chars:]
            if not w:
                continue
            if piece and len(piece) + 1 + len(w) > max_chars:
                chunks.append(piece)
                piece = w
            else:
                piece = f"{piece} {w}" if piece else w
        if piece:
            chunks.append(piece)
    # 짧은 조각은 앞뒤와 합쳐 호출 횟수를 줄인다
    merged: list[str] = []
    for c in chunks:
        if merged and len(merged[-1]) + len(c) + 1 <= max_chars:
            merged[-1] = merged[-1] + " " + c
        else:
            merged.append(c)
    return merged


class EngineError(RuntimeError):
    pass


def _env_path(*cands: str) -> str | None:
    for c in cands:
        if c and os.path.exists(c):
            return c
    return None


def find_crispasr() -> str | None:
    """CrispASR 실행 파일 탐색."""
    env = os.environ.get("CRISPASR_BIN")
    if env:
        return env if os.path.exists(env) else None
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return _env_path(
        os.path.join(here, "models", "crispasr", "crispasr"),
        os.path.expanduser("~/.crispasr/bin/crispasr"),
        os.path.expanduser("~/.local/bin/crispasr"),
        shutil.which("crispasr") or "",
    )


def find_models_dir() -> str | None:
    env = os.environ.get("CRISPASR_MODELS")
    if env:
        return env
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for c in (os.path.join(here, "models", "tts"), os.path.expanduser("~/.crispasr/models")):
        if os.path.isdir(c):
            return c
    return None


class Engine:
    name = "base"

    def synthesize(self, prof, text: str, tone: str = "explain", out_path: str = "out.wav") -> dict:
        raise NotImplementedError

    # 후처리: 숨소리·잡음 게이트 + 쇼츠 기준(-16 LUFS) 라우드니스.
    # 2026-12-03: 합성 음성에도 통화 유래 잡음이 남지 않도록 highpass/afftdn/agate를
    # 기본으로 건다(과하게 걸면 먹먹해지므로 nr=14, nf=-28로 제한).
    def _post(self, path: str, loudnorm: bool = True) -> float:
        tmp = path + ".tmp.wav"
        af = (preprocess.clean_speech_af(-16.0) if loudnorm
              else preprocess.clean_speech_af(None))
        preprocess.run([preprocess.ffmpeg_bin(), "-y", "-v", "error", "-i", path,
                        "-af", af, "-ac", "1", "-ar", "24000", tmp])
        os.replace(tmp, path)
        x, sr = preprocess.read_wav(path)
        return round(len(x) / sr, 2)


class LocalCrispASR(Engine):
    """로컬 CPU 추론. CosyVoice3 0.5B(Apache-2.0) 기본, Qwen3-TTS 0.6B 선택 가능."""
    name = "crispasr-local"

    def __init__(self, backend: str = "cosyvoice3-tts", threads: int = 1,
                 binary: str | None = None, models_dir: str | None = None,
                 timeout: int = 900):
        self.backend = backend
        self.threads = threads
        self.binary = binary or find_crispasr()
        self.models_dir = models_dir or find_models_dir()
        self.timeout = timeout

    def available(self) -> bool:
        return bool(self.binary and os.path.exists(self.binary))

    #: 모델 캐시 폴더. `CRISPASR_CACHE_DIR` 로 바꿀 수 있다.
    #: 2026-12-02 실측: 이 박스(2.5GB RAM)에서 s3tok f16(484MB)은 synth 단계에서
    #: `std::bad_alloc`(165MB 부족)으로 죽는다. s3tok-q4_k(145MB)로 바꾼 캐시를 쓰면
    #: 같은 대본이 정상 합성된다 — 그래서 캐시 폴더를 갈아 끼울 수 있게 열어 둔다.
    def cache_dir(self) -> str:
        return (os.environ.get("CRISPASR_CACHE_DIR") or "").strip()

    def build_cmd(self, ref_wav: str, ref_text: str, text: str, out_path: str,
                  language: str = "ko") -> list[str]:
        cmd = [self.binary, "--backend", self.backend, "-m", self._model_arg()]
        cache = self.cache_dir()
        if cache:
            cmd += ["--cache-dir", cache]
        codec = self._codec_arg()
        if codec:
            cmd += ["--codec-model", codec]
        cmd += [
            "-t", str(self.threads),
            "-tl", language,
            "--voice", ref_wav,
            "--ref-text", ref_text,
            CONSENT_FLAG,
            "--no-spoken-disclaimer",
            "--accept-marking-responsibility",
            "--tts", text,
            "--tts-output", out_path,
        ]
        return cmd

    def _model_arg(self) -> str:
        # 모델 파일이 있으면 그걸, 없으면 `auto`(해당 백엔드 기본 모델을 받아서 씀)
        if self.models_dir:
            for fn in ("cosyvoice3-llm-q4_k.gguf", "qwen3-tts-12hz-0.6b-base-q4_k.gguf"):
                p = os.path.join(self.models_dir, fn)
                if os.path.exists(p) and self.backend.split("-")[0] in fn:
                    return p
        return "auto"

    def _codec_arg(self) -> str | None:
        if self.models_dir:
            p = os.path.join(self.models_dir, "qwen3-tts-tokenizer-12hz.gguf")
            if os.path.exists(p) and "qwen3" in self.backend:
                return p
        return None

    def synthesize(self, prof, text: str, tone: str = "explain",
                   out_path: str = "out.wav", loudnorm: bool = True) -> dict:
        if not self.available():
            raise EngineError("CrispASR 바이너리를 찾지 못했습니다(CRISPASR_BIN).")
        chunks = split_text(text)
        if len(chunks) > 1:
            return self._synthesize_chunked(prof, chunks, tone, out_path, loudnorm)
        return self._synthesize_one(prof, text, tone, out_path, loudnorm)

    def _synthesize_chunked(self, prof, chunks, tone, out_path, loudnorm: bool) -> dict:
        """긴 대본을 조각내어 하나씩 합성하고 120ms 쉼으로 이어 붙임."""
        import tempfile

        import numpy as np

        t0 = time.time()
        # 조각 사이 쉼: 0.12초는 말이 뚝뚝 끊겨 들렸다(2026-12-03 피드백). 0.18초로 넓혀
        # 사람이 한 호흡에 이어 말하는 느낌을 낸다. SHORTS_TTS_GAP 으로 조절.
        # 2026-12-04: 10자 단위로 잘게 나누면서 조각 수가 늘어 0.12초로는 다시 뚝뚝 끊겼다.
        # 문장 안쪽 조각은 0.12초, 문장이 바뀌는 곳은 0.28초로 둔다(대본의 마침표를 존중).
        gap_s = float(os.environ.get("SHORTS_TTS_GAP", "0.12"))
        sent_gap_s = float(os.environ.get("SHORTS_TTS_SENT_GAP", "0.28"))
        pieces, metas = [], []
        with tempfile.TemporaryDirectory() as td:
            for i, c in enumerate(chunks):
                tmp = os.path.join(td, f"c{i:02d}.wav")
                res = self._synthesize_one(prof, c, tone, tmp, loudnorm=False)
                metas.append(res)
                x, sr = preprocess.read_wav(tmp)
                pieces.append(x.astype(np.float32))
                if i != len(chunks) - 1:
                    # 조각이 문장부호로 끝나면 숨을 쉬고, 아니면 단어 사이 정도로 짧게
                    tail = c.rstrip()[-1:] if c.strip() else ""
                    g = sent_gap_s if tail in ".!?。？！,，、" else gap_s
                    pieces.append(np.zeros(int(24000 * g), dtype=np.float32))
        merged = np.concatenate(pieces)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
        preprocess.write_wav(out_path, merged, 24000)
        dur = self._post(out_path, loudnorm=loudnorm)
        return {
            "ok": True, "provider": self.name, "backend": self.backend,
            "model": metas[0].get("model"), "tone": tone,
            "ref": metas[0].get("ref"), "out": out_path, "duration_s": dur,
            "elapsed_s": round(time.time() - t0, 1),
            "rtf": round((time.time() - t0) / max(dur, 0.01), 1),
            "chunks": [{"text": c, "duration_s": m["duration_s"]} for c, m in zip(chunks, metas)],
        }

    def _synthesize_one(self, prof, text: str, tone: str = "explain",
                        out_path: str = "out.wav", loudnorm: bool = True) -> dict:
        ref = prof.ref_for(tone)
        ref_wav = prof.abs(ref.wav)
        os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
        t0 = time.time()
        last_err = ""
        for attempt in range(2):  # 2코어 4GB 환경은 간헐적 OOM이 있어 1회 재시도
            if os.path.exists(out_path):
                os.remove(out_path)
            cmd = self.build_cmd(ref_wav, ref.text, text, out_path, prof.language)
            p = subprocess.run(cmd, capture_output=True, timeout=self.timeout)
            err = p.stderr.decode("utf-8", "ignore")
            if p.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 4096:
                dur = self._post(out_path, loudnorm=loudnorm)
                return {
                    "ok": True, "provider": self.name, "backend": self.backend,
                    "model": os.path.basename(self._model_arg()), "tone": tone,
                    "ref": ref.wav, "out": out_path, "duration_s": dur,
                    "elapsed_s": round(time.time() - t0, 1),
                    "rtf": round((time.time() - t0) / max(dur, 0.01), 1),
                    "attempts": attempt + 1, "log_tail": err[-600:],
                }
            last_err = err
            low = err.lower()
            if not any(k in low for k in ("bad_alloc", "insufficient memory", "alloc_graph failed",
                                          "resource temporarily unavailable")):
                break  # 메모리 문제가 아니면 재시도 무의미
            time.sleep(2)
        raise EngineError(
            "로컬 합성 실패(2회 시도). 마지막 로그 끝부분:\n" + last_err[-1200:]
        )


class HttpEngine(Engine):
    """원격 CrispASR 서버(OpenAI 호환 `/v1/audio/speech`)."""
    name = "crispasr-http"

    def __init__(self, base_url: str, backend: str = "cosyvoice3-tts",
                 api_key: str | None = None, timeout: int = 600):
        self.base_url = base_url.rstrip("/")
        self.backend = backend
        self.api_key = api_key or os.environ.get("SHORTS_TTS_KEY", "")
        self.timeout = timeout

    def synthesize(self, prof, text: str, tone: str = "explain",
                   out_path: str = "out.wav", loudnorm: bool = True) -> dict:
        ref = prof.ref_for(tone)
        # 서버 규약: --voice-dir 안의 <이름>.wav + <이름>.txt 를 그대로 쓴다.
        voice = os.path.splitext(ref.wav)[0]
        body = {
            "model": self.backend,
            "input": text,
            "voice": voice,
            "language": prof.language,
            "response_format": "wav",
            "consent_attestation": "본인(화자) 목소리, 화자 동의 확인함 — shorts-studio enroll",
        }
        data = json.dumps(body).encode()
        req = urllib.request.Request(
            self.base_url + "/v1/audio/speech", data=data,
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {self.api_key}"} if self.api_key else {})},
        )
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                payload = r.read()
        except urllib.error.HTTPError as e:
            raise EngineError(f"원격 TTS {e.code}: {e.read()[:400]!r}") from None
        except urllib.error.URLError as e:
            raise EngineError(f"원격 TTS 연결 실패({self.base_url}): {e.reason}") from None
        with open(out_path, "wb") as f:
            f.write(payload)
        dur = self._post(out_path, loudnorm=loudnorm)
        return {"ok": True, "provider": self.name, "backend": self.backend,
                "model": self.backend, "tone": tone, "ref": ref.wav, "out": out_path,
                "duration_s": dur, "elapsed_s": round(time.time() - t0, 1),
                "rtf": round((time.time() - t0) / max(dur, 0.01), 1)}


class ElevenLabsEngine(Engine):
    """상용 보이스 클론 — ElevenLabs. 존 님 목소리를 한 번 등록(voice_id)해 두고 그대로 합성한다.

    필요한 것(이 환경에는 아직 없음)
      ELEVENLABS_API_KEY   xi-api-key
      ELEVENLABS_VOICE_ID  등록된 존 님 목소리 id (clone 등록은 대시보드/API 로 1회)
    비용: 캐릭터(글자) 과금. 쇼츠 1편 대본 ≈ 700~1,200자.
    """
    name = "elevenlabs-clone"

    def __init__(self, api_key: str | None = None, voice_id: str | None = None,
                 model: str = "eleven_multilingual_v2", timeout: int = 300):
        self.api_key = api_key or os.environ.get("ELEVENLABS_API_KEY", "")
        self.voice_id = voice_id or os.environ.get("ELEVENLABS_VOICE_ID", "")
        self.model = model
        self.timeout = timeout

    def available(self) -> bool:
        return bool(self.api_key and self.voice_id)

    def synthesize(self, prof, text: str, tone: str = "explain",
                   out_path: str = "out.wav", loudnorm: bool = True) -> dict:
        if not self.available():
            raise EngineError("ElevenLabs 키/보이스 ID 없음(ELEVENLABS_API_KEY, ELEVENLABS_VOICE_ID).")
        style = {"hook": 0.45, "cta": 0.35}.get(tone, 0.25)
        body = json.dumps({
            "text": text,
            "model_id": self.model,
            "voice_settings": {"stability": 0.45, "similarity_boost": 0.85, "style": style,
                               "use_speaker_boost": True},
        }).encode()
        req = urllib.request.Request(
            f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}?output_format=mp3_44100_128",
            data=body, headers={"xi-api-key": self.api_key, "Content-Type": "application/json"})
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                payload = r.read()
        except urllib.error.HTTPError as e:
            raise EngineError(f"ElevenLabs {e.code}: {e.read()[:300]!r}") from None
        mp3 = out_path + ".mp3"
        with open(mp3, "wb") as f:
            f.write(payload)
        preprocess.run([preprocess.ffmpeg_bin(), "-y", "-v", "error", "-i", mp3,
                        "-ac", "1", "-ar", "24000", out_path])
        dur = self._post(out_path, loudnorm=loudnorm)
        return {"ok": True, "provider": self.name, "backend": self.model, "model": self.model,
                "tone": tone, "out": out_path, "duration_s": dur,
                "elapsed_s": round(time.time() - t0, 1)}


class FishAudioEngine(Engine):
    """상용 보이스 클론 — Fish Audio(reference_id 로 존 님 목소리 사용).

    필요한 것: FISH_AUDIO_API_KEY, FISH_AUDIO_REFERENCE_ID (또는 모델 id)
    """
    name = "fishaudio-clone"

    def __init__(self, api_key: str | None = None, reference_id: str | None = None, timeout: int = 300):
        self.api_key = api_key or os.environ.get("FISH_AUDIO_API_KEY", "")
        self.reference_id = reference_id or os.environ.get("FISH_AUDIO_REFERENCE_ID", "")
        self.timeout = timeout

    def available(self) -> bool:
        return bool(self.api_key and self.reference_id)

    def synthesize(self, prof, text: str, tone: str = "explain",
                   out_path: str = "out.wav", loudnorm: bool = True) -> dict:
        if not self.available():
            raise EngineError("Fish Audio 키/레퍼런스 없음(FISH_AUDIO_API_KEY, FISH_AUDIO_REFERENCE_ID).")
        body = json.dumps({"text": text, "reference_id": self.reference_id,
                           "format": "wav", "latency": "normal"}).encode()
        req = urllib.request.Request("https://api.fish.audio/v1/tts", data=body,
                                     headers={"Authorization": f"Bearer {self.api_key}",
                                              "Content-Type": "application/json"})
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                payload = r.read()
        except urllib.error.HTTPError as e:
            raise EngineError(f"Fish Audio {e.code}: {e.read()[:300]!r}") from None
        with open(out_path, "wb") as f:
            f.write(payload)
        dur = self._post(out_path, loudnorm=loudnorm)
        return {"ok": True, "provider": self.name, "backend": "fish-audio", "tone": tone,
                "out": out_path, "duration_s": dur, "elapsed_s": round(time.time() - t0, 1)}


class EdgeEngine(Engine):
    """폴백: edge-tts. 목소리 복제가 아니라 최후 수단.

    음성·속도·음높이는 `studio.voice.presets` 가 환경변수(SHORTS_TTS_VOICE/RATE/PITCH)로 넘긴다.
    """
    name = "edge-tts"

    def __init__(self, voice: str = "", rate: str = "", pitch: str = ""):
        self.voice = voice or os.environ.get("SHORTS_TTS_VOICE") or "ko-KR-InJoonNeural"
        self.rate = rate or os.environ.get("SHORTS_TTS_RATE") or "+8%"
        self.pitch = pitch or os.environ.get("SHORTS_TTS_PITCH") or "+0Hz"

    def synthesize(self, prof, text: str, tone: str = "explain",
                   out_path: str = "out.wav", loudnorm: bool = True) -> dict:
        import asyncio

        import edge_tts

        t0 = time.time()
        mp3 = out_path + ".mp3"

        async def _go():
            kwargs = dict(rate=self.rate)
            if self.pitch and self.pitch not in ("+0Hz", "0Hz"):
                kwargs["pitch"] = self.pitch
            await edge_tts.Communicate(text, self.voice, **kwargs).save(mp3)

        asyncio.run(_go())
        preprocess.run([preprocess.ffmpeg_bin(), "-y", "-v", "error", "-i", mp3,
                        "-ac", "1", "-ar", "24000", out_path])
        os.remove(mp3)
        dur = self._post(out_path, loudnorm=loudnorm)
        return {"ok": True, "provider": self.name, "backend": "edge",
                "model": self.voice, "tone": tone, "ref": None, "out": out_path,
                "duration_s": dur, "elapsed_s": round(time.time() - t0, 1),
                "rtf": 0.0, "cloned": False}


def pick_engine(prof) -> Engine:
    """프로필/환경설정에 따라 엔진 선택. `SHORTS_TTS_ENGINE` 이 프로필보다 우선한다(공장 배치 제어용)."""
    want = (os.environ.get("SHORTS_TTS_ENGINE") or getattr(prof, "engine", "auto") if prof is not None
            else os.environ.get("SHORTS_TTS_ENGINE") or "auto")
    want = (want or "auto").lower()
    url = os.environ.get("SHORTS_TTS_URL", "").strip()

    if want in ("http", "remote") and url:
        return HttpEngine(url, backend=os.environ.get("SHORTS_TTS_BACKEND", "cosyvoice3-tts"))
    if want in ("elevenlabs", "eleven"):
        return ElevenLabsEngine()
    if want in ("fish", "fishaudio"):
        return FishAudioEngine()
    if want == "edge":
        return _guard_edge(EdgeEngine())
    if want in ("local", "crispasr", "auto"):
        if want == "auto" and url:
            return HttpEngine(url, backend=os.environ.get("SHORTS_TTS_BACKEND", "cosyvoice3-tts"))
        if want == "auto":
            if ElevenLabsEngine().available():
                return ElevenLabsEngine()
            if FishAudioEngine().available():
                return FishAudioEngine()
        local = LocalCrispASR(
            backend=os.environ.get("SHORTS_TTS_BACKEND", "cosyvoice3-tts"),
            threads=int(os.environ.get("SHORTS_TTS_THREADS", "1")),
            timeout=int(os.environ.get("SHORTS_TTS_TIMEOUT", "600")),
        )
        if local.available():
            return local
        if url:
            return HttpEngine(url)
    return _guard_edge(EdgeEngine())


def _guard_edge(engine: Engine) -> Engine:
    """목소리 복제가 필수인 생산 라인에서 AI 음성으로 조용히 대체되는 것을 막는다.

    SHORTS_VOICE_REQUIRED=1 이면 edge-tts(복제 아님) 를 쓰지 않고 예외로 멈춘다.
    이렇게 해야 "존 님 목소리 적용"이라고 잘못 보고하는 일이 생기지 않는다.
    """
    if os.environ.get("SHORTS_VOICE_REQUIRED", "") in ("1", "true", "True", "yes"):
        raise EngineError(
            "목소리 복제가 필요한데 사용할 복제 엔진이 없다 — SHORTS_TTS_URL(복제 서버) 또는 "
            "ELEVENLABS_API_KEY/ELEVENLABS_VOICE_ID, FISH_AUDIO_API_KEY/FISH_AUDIO_REFERENCE_ID 중 하나를 설정해야 한다. "
            "edge-tts 로 대체하지 않는다.")
    return engine
