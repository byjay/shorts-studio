"""장면 타이밍을 **합성된 음성 길이에서 역산**한다.

고정 초수(예: 장면마다 5.2초)에 음성을 구겨 넣으면 자막과 화면이 어긋난다.
음성 파일의 실제 길이를 먼저 재고, 그 길이에 맞춰 장면 경계를 정하는 것이 원칙이다.

    spans = fit_scene_spans([3.1, 6.4, 5.0, 4.2])
    # → [(0.0, 3.28), (3.28, 9.86), ...], total

`spans_from_audio([...wav])` 는 웨이브 헤더만 읽어 길이를 얻는다(ffprobe 불필요).
"""
from __future__ import annotations

import wave


def wav_duration(path: str) -> float:
    """PCM WAV 길이(초). 24k/16k 모노 모두 그대로 읽는다."""
    with wave.open(path) as w:
        sr = w.getframerate()
        return w.getnframes() / float(sr) if sr else 0.0


def spans_from_audio(paths: list[str]) -> list[float]:
    return [wav_duration(p) for p in paths]


def fit_scene_spans(durs: list[float], lead: float = 0.18, tail: float = 0.35,
                    gap: float = 0.12, min_span: float = 1.4) -> tuple[list[tuple[float, float]], float]:
    """장면별 음성 길이 → (장면 시작·끝 목록, 총 길이).

    lead  : 장면 시작 후 첫 음성까지 여유
    tail  : 마지막 장면 뒤 여유
    gap   : 장면 사이 숨(음성 끝 → 다음 장면)
    min_span: 아주 짧은 문장도 화면이 깜빡이지 않게 하는 하한
    """
    if not durs:
        return [], 0.0
    spans: list[tuple[float, float]] = []
    acc = 0.0
    for i, d in enumerate(durs):
        span = max(min_span, float(d) + lead)
        spans.append((round(acc, 3), round(acc + span, 3)))
        acc += span
        if i != len(durs) - 1:
            acc += gap
    total = acc + tail
    return spans, round(total, 3)


def normalized_spans(spans: list[tuple[float, float]], total: float) -> list[tuple[float, float]]:
    """0..1 진행도로 정규화(스펙이 t0/t1 비율을 쓰는 렌더러용)."""
    if not spans or total <= 0:
        return []
    return [(round(a / total, 5), round(b / total, 5)) for a, b in spans]


def scene_at(spans: list[tuple[float, float]], t: float) -> int:
    """시각 t 가 어느 장면인지(마지막 장면으로 클램프)."""
    for i, (a, b) in enumerate(spans):
        if a <= t < b:
            return i
    return max(0, len(spans) - 1)
