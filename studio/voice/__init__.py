"""보이스 클로닝(Zero-shot) 나레이션 모듈.

존 님 목소리 같은 **실제 사람 목소리**로 쇼츠 내레이션을 뽑는 경로.
기존 `edge-tts` 경로는 그대로 폴백으로 남긴다.

구성:
  scripts    -- 레퍼런스 대본 프리셋(후킹/설명/CTA 3톤, 부산 아저씨 톤 기본)
  preprocess -- 녹음 등록용 전처리·품질 측정(노이즈/무음 트림/리샘플/라우드니스)
  profile    -- 목소리 프로필 저장소(톤별 레퍼런스 wav + 대본 텍스트)
  engines    -- 합성 엔진(로컬 crispasr / 원격 HTTP / edge-tts 폴백)
  asr        -- 합성 결과 역검증(ASR 왕복, CER)

엔진은 전부 **무료·오픈소스**만 쓴다.
  로컬: CrispASR(ggml) + CosyVoice3 0.5B (Apache-2.0)
  원격: 같은 CrispASR 서버를 Colab T4 등 GPU에서 띄워 Qwen3-TTS 1.7B (Apache-2.0)
  폴백: edge-tts (ko-KR)
"""
from __future__ import annotations

from . import asr, engines, preprocess, profile, scripts  # noqa: F401

__all__ = ["asr", "engines", "preprocess", "profile", "scripts", "for_pipeline"]


def for_pipeline():
    """`studio/pipeline.py`가 쓰는 진입점.

    환경변수 `SHORTS_VOICE_PROFILE`(프로필 디렉터리)이 있으면 그 프로필로 합성하는
    호출 가능 객체를 돌려주고, 없으면 None(→ 기존 edge-tts 경로 유지)을 돌려준다.
    """
    import os

    prof = os.environ.get("SHORTS_VOICE_PROFILE", "").strip()
    if not prof:
        return None
    if not os.path.isdir(prof):
        # 설정이 잘못됐으면 조용히 넘어가지 않고 알린다(무음 오디오 방지).
        raise RuntimeError(f"SHORTS_VOICE_PROFILE 경로가 없습니다: {prof}")

    prof_obj = profile.VoiceProfile.load(prof)
    engine = engines.pick_engine(prof_obj)

    def _synth(text: str, out_wav: str, tone: str = "explain") -> dict:
        return engine.synthesize(prof_obj, text=text, tone=tone, out_path=out_wav)

    return _synth
