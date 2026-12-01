"""손그림 타이밍 문법 — 2·3프레임 타법, 홀드, 스미어, 겹침 팔로스루.

왜 필요한가
-----------
`motion.py` 의 리빌은 지금 연속 보간(프레임마다 부드럽게)이다. 그런데 30fps 쇼츠에서
"값싼 템플릿"으로 읽히는 가장 큰 이유가 이 매끄러움이다. 셀 애니메이션은 그림을
1프레임에 한 장(1s), 2프레임에 한 장(2s), 3프레임에 한 장(3s)으로 찍고, 핵심 포즈는
2~4프레임 그대로 세워 두고(정지의 미학), 가장 빠른 구간은 한 장을 늘려 그린다(스미어).
부위마다 조금 늦게 따라오는 겹침(overlap)이 붙으면 손으로 그린 느낌이 완성된다.

이 모듈은 그 규칙을 **순수 함수**로만 제공한다(상태 없음 → 프레임 병렬 렌더에서 안전).
카메라·타이포 어디에나 같은 규칙을 적용할 수 있도록 값은 전부 "진행도 p(0..1)"로 다룬다.

    rate = 2                      # 2프레임 타법(15장/초 느낌)
    p_t  = quantize_p(p, n_frames, rate)
    p_t  = apply_holds(p_t, holds=[(0.42, 0.55)])     # 그 포즈로 세우기
    scale = smear_scale(speed_at(p_t), gain=1.6)      # 가장 빠른 1~2프레임만 늘리기
    p_b  = overlap(p_t, lag=2/30)                     # 액센트 바는 2프레임 늦게

숫자는 전부 "프레임"과 "초"로만 받는다. 픽셀·폰트에 대해 아무것도 가정하지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass

RATES = (1, 2, 3)          # on-ones / on-twos / on-threes


# ------------------------------------------------------------------ quantization
def quantize_frame(frame: int, rate: int = 2) -> int:
    """프레임 번호를 rate 칸 격자로 내린다(2 → 0,0,2,2,4,4…)."""
    if rate not in RATES:
        raise ValueError(f"rate must be one of {RATES}: {rate}")
    f = int(frame)
    return f - (f % rate)


def quantize_p(p: float, total_frames: int, rate: int = 2) -> float:
    """진행도 p(0..1)를 '그 프레임에 실제로 보이는 그림'으로 내린다.

    total_frames 는 장면 길이(프레임). p 는 프레임 번호로 환산한 뒤 격자에 맞춰지므로,
    결과적으로 같은 값이 rate 프레임 연속 유지된다(= 1장을 rate 프레임 동안 보여줌).
    """
    n = max(1, int(round(total_frames)))
    f = min(n, max(0, int(round(float(p) * n))))
    q = quantize_frame(f, rate)
    return min(1.0, max(0.0, q / n))


def is_drawing_frame(frame: int, rate: int = 2) -> bool:
    """이 프레임에 새 그림이 찍히는가(격자의 첫 칸인가) — QA·디버그용."""
    return int(frame) % rate == 0


# ------------------------------------------------------------------------- holds
def apply_holds(p: float, holds: list[tuple[float, float]]) -> float:
    """홀드 구간에서는 진행도를 구간 시작값에 고정한다(같은 포즈 = 정지).

    holds 는 겹치지 않는 (start, end) 목록. 구간 안이면 start 의 값으로 얼린다.
    """
    v = float(p)
    for lo, hi in holds:
        if lo <= v < hi:
            return float(lo)
    return v


# ---------------------------------------------------------------------- keypose
def _ease(t: float, kind: str = "smooth") -> float:
    t = min(1.0, max(0.0, t))
    if kind == "hold":        # 다음 키까지 그대로 (스텝)
        return 0.0 if t < 1.0 else 1.0
    if kind == "out":
        return 1 - (1 - t) ** 3
    if kind == "in":
        return t ** 3
    return 0.5 - 0.5 * (1 - t) * (1 - t) * (3 - 2 * (1 - t))  # smoothstep


def keypose(p: float, keys: list[tuple[float, float]], ease: str = "smooth") -> float:
    """키프레임 [(p, value)] 사이를 잇는다. ease='hold' 면 계단(정지)이 된다."""
    if not keys:
        raise ValueError("keys is empty")
    ks = sorted(keys)
    if p <= ks[0][0]:
        return float(ks[0][1])
    if p >= ks[-1][0]:
        return float(ks[-1][1])
    for (p0, v0), (p1, v1) in zip(ks, ks[1:]):
        if p0 <= p <= p1:
            span = max(1e-9, p1 - p0)
            return float(v0) + (float(v1) - float(v0)) * _ease((p - p0) / span, ease)
    return float(ks[-1][1])


# ------------------------------------------------------------------------ smear
def segment_speeds(keys: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    """[(p0, p1, |Δvalue|/Δp)] — 구간별 속도. 스미어 후보를 고르는 근거."""
    ks = sorted(keys)
    out = []
    for (p0, v0), (p1, v1) in zip(ks, ks[1:]):
        span = max(1e-9, p1 - p0)
        out.append((p0, p1, abs(float(v1) - float(v0)) / span))
    return out


def fastest_segment(keys: list[tuple[float, float]]) -> tuple[float, float]:
    segs = segment_speeds(keys)
    if not segs:
        return (0.0, 1.0)
    p0, p1, _ = max(segs, key=lambda s: s[2])
    return (p0, p1)


def smear_scale(keys: list[tuple[float, float]], p: float, gain: float = 1.6,
                cap: float = 2.4) -> float:
    """가장 빠른 구간에서만 늘림 배율을 준다(그 외 1.0).

    셀 애니메이션의 스미어는 "한 장을 늘려 그려 속도를 만드는" 기법이다. 여기서는
    이미지/타이포를 축 방향으로 늘리는 배율로 표현한다. gain 은 체감 세기, cap 은 상한.
    """
    p0, p1 = fastest_segment(keys)
    if not (p0 <= p <= p1) or p1 - p0 <= 1e-9:
        return 1.0
    # 그 구간 안에서 중앙(가장 빠른 순간)일수록 크게
    mid = 0.5 * (p0 + p1)
    half = 0.5 * (p1 - p0)
    k = 1.0 - min(1.0, abs(p - mid) / max(1e-9, half))
    return min(cap, 1.0 + (gain - 1.0) * k)


def smear_frames(p0: float, p1: float, total_frames: int, max_frames: int = 2) -> list[int]:
    """가장 빠른 구간에 해당하는 프레임 번호 목록(최대 max_frames개)."""
    n = max(1, int(round(total_frames)))
    f0, f1 = int(p0 * n), max(int(p0 * n) + 1, int(p1 * n))
    idx = list(range(f0, min(f1, f0 + max_frames)))
    return idx or [f0]


# --------------------------------------------------------------------- overlap
def overlap(t: float, lag: float) -> float:
    """겹침 팔로스루: 부위가 lag 초 늦게 출발한다(0 미만은 0으로 자름)."""
    return max(0.0, float(t) - float(lag))


def stagger(index: int, step: float) -> float:
    """여러 요소를 step 초 간격으로 늘어놓는다(카드 3장 = 0, step, 2·step)."""
    return max(0, int(index)) * float(step)


# --------------------------------------------------------------------- profiles
@dataclass(frozen=True)
class Profile:
    """장면 종류별 기본값. 파이프라인은 이 값만 참조한다."""
    rate: int = 2
    holds: tuple = ()
    smear_gain: float = 1.6
    overlap_s: float = 2 / 30

    def p(self, p: float, total_frames: int) -> float:
        return apply_holds(quantize_p(p, total_frames, self.rate), list(self.holds))


PROFILES = {
    # 타입 리빌: 2프레임 타법, 헤드라인이 다 올라온 뒤 3프레임 정지
    "type": Profile(rate=2, holds=((0.55, 0.65),), smear_gain=1.5, overlap_s=2 / 30),
    # 훅(첫 컷): 3프레임 타법 + 중간 정지 — "한 장을 세 프레임 보여준다"는 셀 리듬.
    # 30fps 에서 초당 10장으로 찍히므로 정지 이미지가 아니라 **그려진 카드**로 읽힌다.
    "hook": Profile(rate=3, holds=((0.42, 0.56),), smear_gain=1.8, overlap_s=3 / 30),
    # 카메라: 1프레임(부드럽게) — 카메라는 끊으면 어지럽다
    "camera": Profile(rate=1, holds=(), smear_gain=1.0, overlap_s=0.0),
    # 카드/아이콘: 3프레임 타법으로 더 '찍힌' 느낌
    "card": Profile(rate=3, holds=((0.4, 0.52),), smear_gain=1.8, overlap_s=3 / 30),
    # 캡션: 타법 없음(가독성 우선)
    "caption": Profile(rate=1, holds=(), smear_gain=1.0, overlap_s=0.0),
}


def profile(name: str) -> Profile:
    return PROFILES.get(name, PROFILES["type"])
