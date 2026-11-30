"""합성 결과 역검증 — ASR 왕복(round-trip).

"실제로 대본대로 읽혔는가"를 숫자로 남기기 위한 모듈.
합성한 wav를 ASR에 넣고 기대 대본과 글자 단위 오류율(CER)을 비교한다.

주의(정직한 한계):
  · 쓰는 ASR(SenseVoice-small)은 표준어 위주라 **사투리 어미를 표준어로 정규화**한다.
    ("아입니까" → "아닙니다") 그래서 CER이 0이 아니어도 실제로는 맞게 읽힌 경우가 있다.
  · 이 지표는 "숫자·고유명사가 엉뚱하게 읽혔는지"를 잡는 용도이고,
    억양·감정의 자연스러움은 사람이 들어야 판단된다.
"""
from __future__ import annotations

import os
import re
import subprocess

from . import preprocess

_PUNCT = re.compile(r"[^0-9A-Za-z가-힣\s]")


def normalize(text: str) -> str:
    text = _PUNCT.sub("", text)
    return re.sub(r"\s+", "", text).lower()


def cer(expected: str, actual: str) -> float:
    """글자 오류율(Levenshtein / 기대 길이)."""
    a, b = normalize(expected), normalize(actual)
    if not a:
        return 0.0 if not b else 1.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return round(prev[-1] / len(a), 4)


def transcribe(path: str, binary: str | None = None, model: str | None = None,
               language: str = "ko", timeout: int = 300) -> str:
    from .engines import find_crispasr, find_models_dir

    binary = binary or find_crispasr()
    if not binary:
        raise RuntimeError("CrispASR 바이너리가 없어 ASR 검증을 못 합니다(CRISPASR_BIN).")
    model = model or os.environ.get("CRISPASR_ASR_MODEL") or _default_asr_model()
    cmd = [binary, "--backend", "sensevoice", "-m", model, "-t", "1", "-l", language, "-f", path]
    p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    out = p.stdout.decode("utf-8", "ignore").strip().splitlines()
    if p.returncode != 0 and not out:
        raise RuntimeError("ASR 실패: " + p.stderr.decode("utf-8", "ignore")[-600:])
    return out[-1].strip() if out else ""


def _default_asr_model() -> str:
    from .engines import find_models_dir

    md = find_models_dir()
    if md:
        for fn in ("sensevoice-small-f16.gguf", "sensevoice-small-q8_0.gguf"):
            p = os.path.join(md, fn)
            if os.path.exists(p):
                return p
    return "auto"


def check(expected: str, wav_path: str, warn_cer: float = 0.25) -> dict:
    actual = transcribe(wav_path)
    c = cer(expected, actual)
    return {
        "expected": expected,
        "actual": actual,
        "cer": c,
        "ok": c <= warn_cer,
        "note": "사투리 어미는 ASR이 표준어로 정규화하므로 CER>0이어도 정상일 수 있음",
    }
