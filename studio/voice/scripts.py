"""레퍼런스 대본 프리셋.

존 님이 **녹음할 때 읽는 대본**이자, 그 대본이 그대로 목소리 프로필의 대조 텍스트가 된다.
제로샷 복제(ICL)는 `(레퍼런스 음성, 그 음성의 정확한 대본)` 쌍으로 목소리·억양·말속도를
같이 가져오기 때문에, 대본과 녹음이 한 글자라도 어긋나면 말속도가 무너진다
(CosyVoice3 문서: 대본이 틀리면 "AR decode produced 0 tokens" 또는 빠르고 높은 목소리).

그래서 프리셋은 **3톤(후킹/설명/CTA)** 으로 나누고, 톤마다 따로 읽게 한다.
쇼츠 대본도 훅→본문→CTA 순서라 톤별 레퍼런스를 그대로 매칭해 쓸 수 있다.

기본 프리셋 `busan-ajossi` = "살림하고 쇼핑하는 부산 아저씨" 컨셉(존 님 확정 #6821).
아나운서체 광고 문구가 아니라, 실제로 사 보고 말하는 사람의 말투로 쓴다.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Line:
    tone: str          # hook | explain | cta
    text: str          # 녹음할 문장 = 대조 텍스트
    direction: str     # 읽는 방식 안내(녹음할 때만 참고, 모델에는 안 들어감)

    @property
    def chars(self) -> int:
        return len(self.text.replace(" ", ""))


@dataclass(frozen=True)
class ScriptSet:
    key: str
    label: str
    language: str
    lines: tuple[Line, ...]
    record_hint: str

    def tones(self) -> list[str]:
        return [ln.tone for ln in self.lines]

    def by_tone(self, tone: str) -> Line:
        for ln in self.lines:
            if ln.tone == tone:
                return ln
        raise KeyError(f"{self.key}에 '{tone}' 톤 대본이 없습니다. 사용 가능: {self.tones()}")

    @property
    def full_text(self) -> str:
        return " ".join(ln.text for ln in self.lines)


# ---------------------------------------------------------------- 프리셋 정의
BUSAN_AJOSSI = ScriptSet(
    key="busan-ajossi",
    label="부산 아저씨 · 살림/쇼핑 후기 톤",
    language="ko",
    record_hint=(
        "조용한 방에서 평소처럼 편하게, 문장 사이에 1초씩 쉬면서 읽어 주세요. "
        "일부러 사투리 흉내를 내지 말고 존 님이 원래 말하던 그대로 읽는 게 제일 좋습니다."
    ),
    lines=(
        Line(
            tone="hook",
            # 18자 → 약 3~4초
            text="이거 뭐꼬? 이거 진짜 써 보고 깜짝 놀랬다 아이가.",
            direction="살짝 놀란 듯, 첫 마디를 세게. '뭐꼬'는 올려서.",
        ),
        Line(
            tone="explain",
            # 34자 → 약 6~7초
            text="가격 보고 바로 질렀는데, 크기도 딱 맞고 손에 착 감기네예.",
            direction="차분하게, 실제로 만져 본 사람처럼 천천히.",
        ),
        Line(
            tone="cta",
            # 27자 → 약 5초
            text="자세한 건 프로필 링크 일 번, 거기서 확인하고 질러 버리이소.",
            direction="친근하게, 끝을 살짝 올려서 권하는 느낌으로.",
        ),
    ),
)

NEUTRAL = ScriptSet(
    key="neutral",
    label="표준어 · 정보 전달 톤",
    language="ko",
    record_hint=(
        "조용한 방에서 또렷하게, 문장 사이에 1초씩 쉬면서 읽어 주세요."
    ),
    lines=(
        Line(tone="hook", text="잠깐만요, 이거 아직도 비싸게 사세요?",
             direction="밝고 힘있게, 질문을 살려서."),
        Line(tone="explain", text="크기랑 무게부터 비교해 보면, 하루 종일 들고 다녀도 부담이 전혀 없어요.",
             direction="차분하고 또렷하게."),
        Line(tone="cta", text="자세한 스펙이랑 최저가 링크는 아래 프로필 링크 일 번에서 확인해 보세요.",
             direction="친근하게."),
    ),
)

PRESETS: dict[str, ScriptSet] = {s.key: s for s in (BUSAN_AJOSSI, NEUTRAL)}


def get(key: str = "busan-ajossi") -> ScriptSet:
    try:
        return PRESETS[key]
    except KeyError:
        raise KeyError(f"알 수 없는 대본 프리셋 '{key}'. 사용 가능: {sorted(PRESETS)}") from None


def format_for_recording(key: str = "busan-ajossi") -> str:
    """존 님께 그대로 보여줄 녹음용 대본(번호 + 톤 + 읽는 법)."""
    s = get(key)
    out = [f"[{s.label}] 녹음 대본 — {s.record_hint}", ""]
    for i, ln in enumerate(s.lines, 1):
        out.append(f"{i}. ({ln.tone}/{ln.direction})")
        out.append(f'   "{ln.text}"')
        out.append("")
    total = sum(len(ln.text.replace(" ", "")) for ln in s.lines)
    out.append(f"— 3문장 · 공백 제외 {total}자 · 약 {round(total / 6.0, 1)}초 분량")
    return "\n".join(out)
