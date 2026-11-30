"""쇼핑 쇼츠 대본·연출 룰 v4 — 2026-11-30 실측 딥리서치 반영.

근거 문서: `docs/DEEP_RESEARCH_100.md`
  · 실측: 쇼핑 쇼츠 채널 60여 개(최근 30일 업로드·중위 조회수), 쇼츠 987편, 영상 327편
  · 교차분석: NotebookLM(노트북 `80e36949`) + Gemini Deep Research(심층 분석) — 실제 브라우저 로그인 사용
  · 레퍼런스: 머니랩스 「스레드로 쿠팡파트너스 하는 법」 (OSjDgYWSDWU) 자막 전문 역분석

이 모듈이 강제하는 것 (전부 오프라인·결정적 — 네트워크 없음, LLM 없음)
1) 길이: 25초 미만 쇼츠는 만들지 않는다. 목표 28초, 상한 32초.
2) 훅: 첫 1.5초에 제품 이름·실물을 노출하지 않는다. 의구심/상식파괴 문장으로 시작한다.
3) 리뷰: 15~24초 구간에 '치명적이지 않은 단점 1개'를 반드시 넣는다.
4) CTA: '구매하세요' 금지. **클릭 명분**(정보 결핍·비교 확인·기한)을 문장 안에 둔다.
5) 링크: 쇼츠 설명란·고정댓글 링크는 클릭되지 않는다 → 착지점은 프로필 링크/YouTube Shopping 태그.
6) 대가성 문구: 공정위 심사지침(2024-12-01 시행) 문구를 설명란·고정댓글에 그대로 둔다.

숫자·스펙은 호출자가 넘긴 값만 쓴다. 이 모듈은 값을 만들지 않는다.
"""
from __future__ import annotations

import re

# --------------------------------------------------------------- 길이
MIN_DURATION_S = 25.0
TARGET_DURATION_S = 28.0
MAX_DURATION_S = 32.0

# --------------------------------------------------------------- 4단 비트
# 각 비트는 (id, 시작, 끝, 필수 요소). 초 단위는 TARGET_DURATION_S 기준.
BEATS: tuple[dict, ...] = (
    dict(id="hook", start=0.0, end=4.0,
         must=("제품명·실물 노출 금지(첫 1.5초)", "의구심·상식파괴 문장", "큰 자막 1줄")),
    dict(id="value", start=4.0, end=9.0,
         must=("쓰는 장면 1컷", "핵심 효용 한 문장", "설치·사용 난이도 언급")),
    dict(id="proof", start=9.0, end=15.0,
         must=("실측 수치 또는 비교 1개", "리뷰 인용(개수·만족도)", "과장 반박 1문장")),
    dict(id="review", start=15.0, end=24.0,
         must=("단점 1개 솔직 고백", "그 단점이 감수할 만한 이유", "리뷰 원문 표현 인용")),
    dict(id="cta", start=24.0, end=30.0,
         must=("클릭 명분(정보 결핍·비교·기한)", "착지점 1곳(프로필 링크 N번)", "대가성 문구")),
)

# --------------------------------------------------------------- 훅
# 실측 상위 훅: 의구심 대변 / 상식 파괴 / 손실 회피. 실측 하위 훅: "~스트레스 받으셨죠? 만능 ~입니다"
PAIN_HOOK_PATTERNS: tuple[dict, ...] = (
    dict(id="doubt", template="{a}에 {b} 꽂으면 {risk}? 제가 직접 해봤습니다",
         note="의구심 대변 — 허니쵸이 140W 충전기 실측(조회 2.7만)"),
    dict(id="common_sense_break", template="{common}인 줄 알았는데 {fact}",
         note="상식 파괴 — '차에서 10분 만에 얼음이?!'"),
    dict(id="loss_avoid", template="{item} 그냥 사면 {loss} 손해입니다",
         note="손실 회피 — 쇼핑 쇼츠 제목 실측에서 중위 대비 2.3배"),
    dict(id="insider", template="{n}개 써보고 {pick}만 남겼습니다",
         note="비교 공언 — 알뜰파파 '3개 다 써봤는데 이걸로 골랐어요'"),
    dict(id="suspicion", template="이거 {claim}는데, 진짜 {check}?",
         note="검증 예고 — '저게 된다고?' 반론 선제 처리(레퍼런스 영상 훅 2단)"),
)

PRODUCT_NAME_IN_HOOK_LIMIT_S = 1.5

# --------------------------------------------------------------- CTA
BANNED_CTA_WORDS: tuple[str, ...] = (
    "구매하세요", "구매하십시오", "지금 구매", "바로 구매", "사세요", "사십시오",
    "링크 클릭하세요", "클릭해주세요",
)

# 클릭 명분 = '왜 지금 눌러야 하는가'. 하나 이상 있어야 한다.
CLICK_REASON_CUES: tuple[str, ...] = (
    "품번", "모델명", "최저가", "가격", "재고", "품절", "오늘까지", "내일", "기한",
    "비교표", "묶음", "장바구니", "로켓", "단종", "가격표",
)

# 실제로 눌리는 착지점. 설명란·고정댓글 링크는 쇼츠에서 클릭 불가(유튜브 정책).
CLICKABLE_LANDING = ("프로필 링크", "YouTube Shopping", "쇼핑 태그", "관련 동영상")
DEAD_LANDING = ("설명란 링크", "고정댓글 링크")

DISCLOSURE = "쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
DISCLOSURE_ALT = "이 영상은 쿠팡 파트너스 활동의 일환으로 수수료를 받습니다."

# 24시간 귀속 규칙(접속시간 기준 24시간 내 모든 구매액). 이 문장은 사실만 말한다.
COOKIE_FACT = "링크 누르고 24시간 안에 사는 건 뭐든 수수료가 붙습니다"

DRAWBACK_CUES: tuple[str, ...] = ("단점", "아쉬", "한계", "흠", "별로", "불편")


def total_seconds(scenes: list[dict]) -> float:
    """장면 길이 합(초). `seconds` 또는 `dur` 키를 받는다."""
    total = 0.0
    for s in scenes:
        v = s.get("seconds", s.get("dur", 0))
        try:
            total += float(v)
        except (TypeError, ValueError):
            continue
    return round(total, 3)


def _has_any(text: str, cues) -> bool:
    return any(c in text for c in cues)


def check_hook(text: str, product_name: str = "") -> list[str]:
    """첫 1.5초 훅 검사 — 위반 사유 목록(비었으면 통과)."""
    out: list[str] = []
    if product_name and len(product_name) >= 2 and product_name in text:
        out.append(f"훅에 제품명('{product_name}') 노출 — 첫 1.5초는 의구심·상식파괴로 시작")
    if not re.search(r"\?|까|나요|을까|는데|줄 알았|해봤", text):
        out.append("훅이 설명문이다 — 질문·반전·검증 예고 형태로 바꿔라")
    return out


def check_cta(text: str, disclosure_required: bool = True) -> list[str]:
    out: list[str] = []
    if _has_any(text, BANNED_CTA_WORDS):
        out.append("구매 명령형 CTA 금지 — 클릭 명분으로 바꿔라")
    if not _has_any(text, CLICK_REASON_CUES):
        out.append("클릭 명분 없음 — 최저가·품번·재고·기한 같은 '왜 지금'을 넣어라")
    if _has_any(text, DEAD_LANDING):
        out.append("설명란·고정댓글 링크는 쇼츠에서 클릭 불가 — 프로필 링크/YouTube Shopping 태그로")
    if not _has_any(text, CLICKABLE_LANDING):
        out.append("착지점 미지정 — '프로필 링크 N번' 또는 '쇼핑 태그'를 명시")
    if disclosure_required and not (_has_any(text, ("쿠팡 파트너스", "수수료"))):
        out.append("대가성 문구 누락 — 공정위 심사지침 문구를 설명란·고정댓글에 둔다")
    return out


def check_review(text: str) -> list[str]:
    out: list[str] = []
    if not _has_any(text, DRAWBACK_CUES):
        out.append("단점 1개 없음 — 15~24초 구간에 현실적 단점을 반드시")
    if not re.search(r"\d", text):
        out.append("리뷰 수치 없음 — 리뷰 개수·만족도·실측값 중 하나를 숫자로")
    return out


def check_beat_timing(scenes: list[dict]) -> list[str]:
    """비트 구간이 BEATS 의 초 창과 맞는지 — 시간 자체를 본다(존재만 보지 않는다).

    실측 룰 v4: 단점은 15~24초, CTA 는 24초 이후, 훅은 0~4초. 앞 비트가 길어지면
    뒤 비트가 창을 벗어나므로, 누적 초로 검사한다. 반환은 위반 사유 목록.
    """
    problems: list[str] = []
    t = 0.0
    windows = {b["id"]: (b["start"], b["end"]) for b in BEATS}
    for scene in scenes:
        sid = str(scene.get("id", ""))
        try:
            dur = float(scene.get("seconds", scene.get("dur", 0)) or 0)
        except (TypeError, ValueError):
            dur = 0.0
        start, end = t, t + dur
        if sid in windows:
            lo, hi = windows[sid]
            if end <= lo or start >= hi:
                problems.append(f"{sid} 비트가 {start:.1f}~{end:.1f}초 — 기준 창 {lo:.0f}~{hi:.0f}초 밖")
            elif sid == "review" and start < lo:
                problems.append(f"단점(review)이 {start:.1f}초에 시작 — 15초 이후여야 한다")
            elif sid == "cta" and start < lo:
                problems.append(f"CTA가 {start:.1f}초에 시작 — 24초 이후여야 한다")
        t = end
    return problems


def validate_script(scenes: list[dict], product_name: str = "",
                    disclosure_required: bool = True) -> dict:
    """장면 리스트를 룰에 대조한다.

    각 장면: {"id": "hook|value|proof|review|cta", "seconds": 3.5, "text": "나레이션"}
    반환: {"ok": bool, "seconds": float, "violations": [...], "warnings": [...]}
    """
    violations: list[str] = []
    warnings: list[str] = []
    total = total_seconds(scenes)
    if total < MIN_DURATION_S:
        violations.append(f"길이 {total}초 < 최소 {MIN_DURATION_S}초 — 25~30초로 늘려라")
    if total > MAX_DURATION_S:
        warnings.append(f"길이 {total}초 > 권장 상한 {MAX_DURATION_S}초")

    by_id: dict[str, list[dict]] = {}
    for s in scenes:
        by_id.setdefault(str(s.get("id", "")), []).append(s)
    for beat in BEATS:
        if beat["id"] not in by_id:
            violations.append(f"비트 누락: {beat['id']}")

    hook = " ".join(s.get("text", "") for s in by_id.get("hook", []))
    if hook:
        violations.extend(check_hook(hook, product_name))
    review = " ".join(s.get("text", "") for s in by_id.get("review", []))
    if review:
        violations.extend(check_review(review))
    cta = " ".join(s.get("text", "") for s in by_id.get("cta", []))
    if cta:
        violations.extend(check_cta(cta, disclosure_required))
    if not any(s.get("id") == "proof" for s in scenes):
        warnings.append("실측·비교 장면(proof) 없음 — 상위 채널은 계측값 1개를 반드시 넣는다")

    return dict(ok=not violations, seconds=total, violations=violations, warnings=warnings)


def render_beat_sheet(name: str, benefit: str, proof: str, drawback: str,
                      click_reason: str, landing: str = "프로필 링크 1번") -> str:
    """검증된 입력만으로 28초 대본 뼈대를 만든다. 빈 값은 넣지 않는다."""
    beats = [
        ("hook", 3.5, f"{benefit} — 진짜 {proof}일까? 직접 해봤습니다"),
        ("value", 5.0, f"{name}, 쓰는 법은 한 가지입니다. {benefit}."),
        ("proof", 6.0, f"실측 {proof}. 리뷰에서도 같은 말이 나옵니다."),
        ("review", 8.0, f"단점도 있습니다. {drawback}. 그래도 {click_reason}면 충분합니다."),
        ("cta", 5.5, f"{click_reason}는 {landing}에 올려뒀습니다. {DISCLOSURE}"),
    ]
    total = sum(b[1] for b in beats)
    assert MIN_DURATION_S <= total <= MAX_DURATION_S, total
    lines = [f"# {name} · {total:.1f}초 (목표 {TARGET_DURATION_S}초)"]
    t = 0.0
    for bid, sec, text in beats:
        lines.append(f"{t:05.1f}~{t + sec:05.1f} [{bid}] {text}")
        t += sec
    return "\n".join(lines)


def audit_caption(caption: str) -> dict:
    """업로드 직전 설명란 검사 — 대가성 문구·죽은 링크·금지어."""
    problems: list[str] = []
    if DISCLOSURE not in caption and DISCLOSURE_ALT not in caption and "쿠팡 파트너스" not in caption:
        problems.append("대가성 문구 없음")
    if re.search(r"https?://(link\.coupang|www\.coupang)", caption):
        problems.append("쿠팡 원링크 직접 노출 — 파트너스 링크(단축)로 바꿔라")
    if _has_any(caption, BANNED_CTA_WORDS):
        problems.append("구매 명령형 문구")
    return dict(ok=not problems, problems=problems)
