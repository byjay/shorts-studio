#!/usr/bin/env python3
"""쇼핑 쇼츠 내레이션 — 내 목소리 복제(오픈소스) CLI.

    python3 voice_clone.py doctor
    python3 voice_clone.py scripts
    python3 voice_clone.py enroll --audio ~/rec.m4a --profile voices/john
    python3 voice_clone.py say --profile voices/john --text "이거 진짜 물건이다 아이가" --tone hook

엔진: 로컬 CrispASR(ggml)+CosyVoice3 0.5B(Apache-2.0) / 원격 HTTP(같은 서버, GPU)
      / edge-tts 폴백. 자세한 건 docs/VOICE_CLONE.md.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from studio.voice.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
