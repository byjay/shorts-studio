"""목소리 프로필(등록된 목소리) 저장소.

레이아웃 — 한 폴더가 그대로 CrispASR 서버의 `--voice-dir` 규약이 된다:

    voices/john/
      profile.json          메타(대본 프리셋, 엔진, 톤별 품질)
      hook.wav   hook.txt   후킹 톤 레퍼런스 + 대조 텍스트
      explain.wav explain.txt
      cta.wav    cta.txt
      raw/                  원본 녹음 사본(추적용, 절대 지우지 않음)
      out/                  합성 결과

`<name>.wav` + `<name>.txt` 규약이라 `crispasr --server --voice-dir voices/john`으로
그대로 서빙할 수 있고, 로컬 CLI에서도 같은 파일을 `--voice hook.wav --ref-text ...`로 쓴다.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass, field

from . import preprocess, scripts

TONES = ("hook", "explain", "cta")
DEFAULT_TONE = "explain"


def default_profile_dir() -> str:
    """등록된 목소리 폴더 기본 탐색. 없으면 빈 문자열(→ edge-tts 폴백)."""
    env_path = os.environ.get("SHORTS_VOICE_PROFILE", "").strip()
    if env_path:
        return env_path
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    # 2026-12-04: 와이드밴드 재선별 프로필(bong_clean2)을 먼저 쓴다.
    # 기존 bong_clean 은 f99 2.2 kHz(대역 좁음) + 저역 과다로 합성이 먹먹했다.
    candidates = [
        os.path.join(base_dir, "voices", "bong_clean2"),
        os.path.join(base_dir, "voices", "bong_clean"),
        os.path.join(base_dir, "..", "work", "voice_profiles", "john"),
        os.path.join(base_dir, "voices", "john"),
    ]
    for c in candidates:
        norm_c = os.path.normpath(c)
        if os.path.isdir(norm_c) and os.path.isfile(os.path.join(norm_c, "profile.json")):
            return norm_c
    return ""


@dataclass
class Ref:
    tone: str
    wav: str          # 프로필 폴더 기준 상대경로
    text: str
    duration_s: float
    quality: dict = field(default_factory=dict)

    @property
    def path(self) -> str:
        return self.wav


@dataclass
class VoiceProfile:
    name: str
    root: str
    script_set: str
    language: str = "ko"
    engine: str = "auto"
    refs: dict[str, Ref] = field(default_factory=dict)
    created: str = ""
    source_audio: str = ""
    notes: str = ""

    # ------------------------------------------------------------------ load/save
    @classmethod
    def load(cls, root: str) -> "VoiceProfile":
        meta_path = os.path.join(root, "profile.json")
        if not os.path.exists(meta_path):
            raise FileNotFoundError(f"목소리 프로필이 없습니다: {meta_path}")
        with open(meta_path, encoding="utf-8") as f:
            d = json.load(f)
        refs = {
            k: Ref(tone=k, wav=v["wav"], text=v["text"],
                   duration_s=v.get("duration_s", 0.0), quality=v.get("quality", {}))
            for k, v in d.get("refs", {}).items()
        }
        return cls(
            name=d.get("name", os.path.basename(os.path.abspath(root))),
            root=os.path.abspath(root),
            script_set=d.get("script_set", "busan-ajossi"),
            language=d.get("language", "ko"),
            engine=d.get("engine", "auto"),
            refs=refs,
            created=d.get("created", ""),
            source_audio=d.get("source_audio", ""),
            notes=d.get("notes", ""),
        )

    def save(self) -> str:
        os.makedirs(self.root, exist_ok=True)
        d = {
            "name": self.name,
            "created": self.created or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "script_set": self.script_set,
            "language": self.language,
            "engine": self.engine,
            "source_audio": self.source_audio,
            "notes": self.notes,
            "refs": {
                k: {"wav": r.wav, "text": r.text, "duration_s": r.duration_s, "quality": r.quality}
                for k, r in self.refs.items()
            },
        }
        path = os.path.join(self.root, "profile.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        return path

    # ------------------------------------------------------------------- helpers
    def ref_for(self, tone: str | None = None) -> Ref:
        if tone and tone in self.refs:
            return self.refs[tone]
        if DEFAULT_TONE in self.refs:
            return self.refs[DEFAULT_TONE]
        if self.refs:
            return next(iter(self.refs.values()))
        raise ValueError(f"프로필 '{self.name}'에 레퍼런스가 없습니다. `enroll`을 먼저 실행하세요.")

    def abs(self, rel: str) -> str:
        return os.path.join(self.root, rel)

    def out_dir(self) -> str:
        p = os.path.join(self.root, "out")
        os.makedirs(p, exist_ok=True)
        return p


def _write_pair(root: str, tone: str, x, sr: int, text: str, quality: dict) -> Ref:
    wav_rel = f"{tone}.wav"
    preprocess.write_wav(os.path.join(root, wav_rel), x, sr)
    with open(os.path.join(root, f"{tone}.txt"), "w", encoding="utf-8") as f:
        f.write(text.strip() + "\n")
    return Ref(tone=tone, wav=wav_rel, text=text.strip(),
               duration_s=round(len(x) / sr, 2), quality=quality)


def enroll(
    audio: str,
    root: str,
    name: str | None = None,
    script_set: str = "busan-ajossi",
    keep_raw: bool = True,
) -> tuple[VoiceProfile, list[str]]:
    """녹음 1개를 등록한다.

    대본 순서대로 문장 사이에 0.45초 이상 쉬어 읽었다고 가정하고,
    에너지 기반으로 문장을 나눠 톤별 레퍼런스로 저장한다.
    문장 수가 대본과 다르면: 1문장이면 전체를 `default`로, 2문장 이상이면
    긴 순서대로 톤에 매핑하고 경고를 남긴다(조용히 넘어가지 않는다).
    """
    warnings: list[str] = []
    ss = scripts.get(script_set)
    os.makedirs(root, exist_ok=True)
    os.makedirs(os.path.join(root, "raw"), exist_ok=True)

    if keep_raw:
        dst = os.path.join(root, "raw", os.path.basename(audio))
        if os.path.abspath(dst) != os.path.abspath(audio):
            shutil.copy2(audio, dst)

    tmp_wav = os.path.join(root, "raw", "_normalized.wav")
    preprocess.to_wav(audio, tmp_wav)
    x, sr = preprocess.read_wav(tmp_wav)
    x = preprocess.trim_silence(x, sr)
    whole_metrics = preprocess.analyze(x, sr)

    segs = preprocess.split_utterances(x, sr)
    profile = VoiceProfile(
        name=name or os.path.basename(os.path.abspath(root)),
        root=os.path.abspath(root),
        script_set=script_set,
        language=ss.language,
        source_audio=os.path.basename(audio),
        created=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    )

    if len(segs) == len(ss.lines):
        for (a, b), line in zip(segs, ss.lines):
            piece = x[a:b]
            q = preprocess.analyze(piece, sr)
            rep = preprocess.gate(q, min_sec=1.5, max_sec=20)
            if not rep.ok:
                warnings.append(f"[{line.tone}] {rep.summary()}")
            profile.refs[line.tone] = _write_pair(root, line.tone, piece, sr, line.text, q)
    elif len(segs) <= 1:
        warnings.append(
            f"문장 분할 실패(검출 {len(segs)}개) — 전체 {whole_metrics['duration_s']}s를 "
            "`default` 레퍼런스로 등록했습니다. 대본과 녹음이 어긋나면 복제 말속도가 망가지므로, "
            "문장 사이를 1초씩 쉬고 다시 녹음하는 걸 권합니다."
        )
        profile.refs["default"] = _write_pair(root, "default", x, sr, ss.full_text, whole_metrics)
    else:
        warnings.append(
            f"문장 수 불일치(대본 {len(ss.lines)}개 / 검출 {len(segs)}개). "
            "읽은 순서대로 앞에서부터 톤에 매핑했습니다 — 문장 사이를 1초씩 쉬고 다시 녹음하면 정확히 맞습니다."
        )
        # 길이순이 아니라 '읽은 순서'가 대본 순서에 가깝다(사람은 1→2→3으로 읽는다).
        ordered = list(segs)
        for (a, b), line in zip(ordered, ss.lines):
            piece = x[a:b]
            q = preprocess.analyze(piece, sr)
            profile.refs[line.tone] = _write_pair(root, line.tone, piece, sr, line.text, q)

    rep = preprocess.gate(whole_metrics)
    profile.notes = rep.summary()
    profile.save()
    if not rep.ok:
        warnings.append(f"전체 품질: {rep.summary()}")
    return profile, warnings
