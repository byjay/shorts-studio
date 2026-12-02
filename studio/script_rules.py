"""쇼핑 쇼츠 대본·연출 룰 v5 — **리뷰 기반 4단 전환 구조**.

v4(2026-11-30 실측 딥리서치)의 안전 규칙(길이·CTA·대가성·착지점)은 그대로 두고,
대본의 뼈대를 리뷰 분석 중심의 4단으로 바꿨다(2026-12-01 존 님 지시).

  1단계 hook (0~5초)   "요즘 리뷰에서 난리 난 이런 제품이 있다"
                       상품명·핵심 용도·검색 의도를 1초 만에 직관적으로.
  2단계 pros (5~14초)  실제 리뷰 분석(reviews_pros·before_after_effect)을 녹여
                       "실사용자 기준으로 이게 좋다 / 쓰고 나서 이렇게 달라졌다".
  3단계 pick (14~22초) 솔직한 아쉬움 1가지 + "그러니 이런 사람은 무조건 해라".
  4단계 cta  (22~28초) 구매 링크 안내(클릭 명분·착지점·대가성 문구).

v4 와 달라진 점 하나: v4 는 첫 1.5초에 제품명을 **금지**했지만, v5 는 리뷰 검색
유입을 노려 첫 1초에 제품명·용도를 **보여 주라고** 요구한다(존 님 지시가 최신).
대신 리뷰 원문을 받지 않은 상품은 "리뷰에서 난리"라고 말하지 못하게 막는다.

이 모듈은 전부 오프라인·결정적이다(네트워크 없음, LLM 없음). 숫자·스펙은 호출자가
넘긴 값만 쓴다 — 여기서 값을 만들지 않는다.
"""
from __future__ import annotations

import re

# --------------------------------------------------------------- 길이
MIN_DURATION_S = 25.0
TARGET_DURATION_S = 28.0
MAX_DURATION_S = 32.0

# --------------------------------------------------------------- 4단 비트
#: (id, 시작, 끝, 기본 초, 반드시 있어야 하는 것). 초는 TARGET_DURATION_S 기준.
BEATS: tuple[dict, ...] = (
    dict(id="hook", start=0.0, end=5.0, seconds=5.0,
         label="1단계 훅",
         must=("상품명·핵심 용도", "검색 의도", "큰 자막 1줄")),
    dict(id="pros", start=5.0, end=14.0, seconds=9.0,
         label="2단계 리뷰 강점·변화",
         must=("리뷰 강점 2개 이상", "쓰고 나서 달라진 점", "체감 언어(수치 아닌 말)")),
    dict(id="pick", start=14.0, end=22.0, seconds=8.0,
         label="3단계 솔직 아쉬움 + 타깃",
         must=("아쉬운 점 1가지", "이런 사람은 무조건", "추천 대상 콕 집기")),
    dict(id="cta", start=22.0, end=28.0, seconds=6.0,
         label="4단계 CTA",
         must=("클릭 명분", "착지점 1곳(프로필 링크 N번)", "대가성 문구")),
)

STAGE_IDS: tuple[str, ...] = tuple(b["id"] for b in BEATS)
STAGE_LABEL = {b["id"]: b["label"] for b in BEATS}
#: v4 비트 이름 → v5 단계(옛 원고를 읽을 때만 쓴다)
LEGACY_IDS = {"value": "pros", "proof": "pros", "review": "pick", "benefit": "pros"}

#: 핵심 용도·검색 의도가 드러나는 말 — 1단계 문장 검사에 쓴다
INTENT_CUES: tuple[str, ...] = ("요즘", "리뷰", "찾는", "쓰는", "바르는", "먹는", "매일",
                                "이 가격", "이걸", "이 제품", "살 때", "필요한")
#: 2단계 '쓰고 나서 달라졌다' 신호
CHANGE_CUES: tuple[str, ...] = ("쓰고 나서", "쓰고나서", "바르고 나서", "바꾸고", "바꾸었",
                                "바뀌었", "바뀐", "갈아타", "이제", "전엔", "예전엔", "달라",
                                "달라졌", "좋아졌", "정착", "재구매", "다시 사", "한 번 쓰고",
                                "쟁여", "나눠")
#: 3단계 '이런 사람은 무조건' 신호
TARGET_CUES: tuple[str, ...] = ("이런 사람", "이런 분", "무조건", "추천", "라면", "필요한 사람",
                                "쓰는 사람", "사는 사람", "해라")
DRAWBACK_CUES: tuple[str, ...] = ("단점", "아쉬", "한계", "흠", "별로", "불편", "주의")

#: 리뷰 원문 없이 쓰면 안 되는 주장(수치·인용)
FAKE_REVIEW_CLAIMS = (
    re.compile(r"리뷰\s*\d[\d,]*\s*(개|건|명)"),
    re.compile(r"별점\s*\d"),
    re.compile(r"\d[\d,.]*\s*점\s*(대|이상|\/)"),
    re.compile(r"리뷰에서\s*난리"),
    re.compile(r"리뷰\s*\d+%\s*(가|는)"),
)

# --------------------------------------------------------------- CTA
BANNED_CTA_WORDS: tuple[str, ...] = (
    "구매하세요", "구매하십시오", "지금 구매", "바로 구매", "사세요", "사십시오",
    "링크 클릭하세요", "클릭해주세요",
)

CLICK_REASON_CUES: tuple[str, ...] = (
    "품번", "모델명", "최저가", "가격", "재고", "품절", "오늘까지", "내일", "기한",
    "비교표", "묶음", "장바구니", "로켓", "단종", "가격표", "할인",
)

CLICKABLE_LANDING = ("프로필 링크", "YouTube Shopping", "쇼핑 태그", "관련 동영상")
DEAD_LANDING = ("설명란 링크", "고정댓글 링크")

DISCLOSURE = "쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
DISCLOSURE_ALT = "이 영상은 쿠팡 파트너스 활동의 일환으로 수수료를 받습니다."
COOKIE_FACT = "링크 누르고 24시간 안에 사는 건 뭐든 수수료가 붙습니다"

#: 리뷰 원문이 없을 때도 쓸 수 있는 일반 체감어(상품 정보 기반 표현의 문법 검사용)
REVIEW_LEXICON: tuple[str, ...] = (
    "가성비", "가격", "할인", "개당", "용량", "재구매", "정착", "쓰고", "바꾸", "달라",
    "시간", "간편", "촉촉", "발림", "흡수", "자극", "순하", "냄새", "소음", "무게",
    "휴대", "수납", "세척", "관리", "마감", "내구", "디자인", "배송", "교환", "인증",
)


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


def _cue_hits(text: str, cues) -> list[str]:
    return [c for c in cues if c and c in text]


def canonical(stage_id: str) -> str:
    """v5 단계 id 로 정규화(모르는 id 는 그대로)."""
    sid = str(stage_id or "")
    return LEGACY_IDS.get(sid, sid)


# --------------------------------------------------------------- 1단계
def check_hook(text: str, product_name: str = "", intel: dict | None = None) -> list[str]:
    """1단계(0~5초) — 상품명·핵심 용도·검색 의도가 1초 안에 보이는가."""
    out: list[str] = []
    t = str(text or "")
    name = str(product_name or "").strip()
    head = str((intel or {}).get("product_head") or "").strip()
    core = str((intel or {}).get("core_use") or "").strip()
    name_words = [w for w in re.split(r"[\s,]+", name) if len(w) >= 2][:4]
    head_words = [w for w in re.split(r"[\s,·]+", head) if len(w) >= 2][:3]
    identity = any(w in t for w in name_words + head_words)
    use = bool(core) and any(w in t for w in re.split(r"[\s,·]+", core) if len(w) >= 2)
    if name and not identity and not use:
        out.append(f"1단계에 상품명·핵심 용도가 없다 — '{name[:18]}' 또는 용도를 1초 안에")
    if _has_any(t, BANNED_CTA_WORDS):
        out.append("1단계에 구매 명령형 표현 금지")
    if len(t) > 90:
        out.append(f"1단계 문장이 {len(t)}자 — 5초 안에 읽히지 않는다")
    return out


# --------------------------------------------------------------- 2단계
def check_pros(text: str, intel: dict | None = None) -> list[str]:
    """2단계(5~14초) — 리뷰 강점 2개 + 쓰고 나서의 변화."""
    out: list[str] = []
    t = str(text or "")
    lexicon = [c for c in ((intel or {}).get("review_cues") or [])] or list(REVIEW_LEXICON)
    hits = _cue_hits(t, lexicon)
    if len(hits) < 2:
        out.append(f"2단계 리뷰 강점이 {len(hits)}개 — 리뷰 유형에서 뽑은 말 2개 이상을 넣어라")
    if not _has_any(t, CHANGE_CUES):
        out.append("2단계에 '쓰고 나서 달라졌다'는 변화 문장이 없다")
    if not re.search(r"리뷰|사용자|써 본|써보|후기", t) and (intel or {}).get("review_basis") == "reviews":
        out.append("2단계에 리뷰 근거 표지('리뷰/써 본/후기')가 없다")
    out.extend(check_fake_review_claims(t, intel))
    return out


def check_fake_review_claims(text: str, intel: dict | None = None) -> list[str]:
    """리뷰 원문·통계 없이 리뷰 수치·인용을 말했는지 — 허위 방지."""
    stats = (intel or {}).get("review_stats") or {}
    basis = str((intel or {}).get("review_basis") or "")
    out: list[str] = []
    if basis == "reviews" and stats:
        return out
    for pat in FAKE_REVIEW_CLAIMS:
        if pat.search(str(text or "")):
            out.append("리뷰 원문·통계 없이 리뷰 수치·인용을 말했다 — 근거 없으면 지워라")
            break
    return out


# --------------------------------------------------------------- 3단계
def check_pick(text: str, intel: dict | None = None) -> list[str]:
    """3단계(14~22초) — 솔직한 아쉬움 1 + '이런 사람은 무조건'."""
    out: list[str] = []
    t = str(text or "")
    if not _has_any(t, DRAWBACK_CUES):
        out.append("3단계에 솔직한 아쉬운 점 1개가 없다 — '아쉬운/단점/불편' 중 하나로")
    if not _has_any(t, TARGET_CUES):
        out.append("3단계에 추천 타깃이 없다 — '이런 사람은 무조건' 형태로 콕 집어라")
    if not re.search(r"사람|분|집|가구|학생|직장인|초보|부모|반려인|집사|자취|운전자|차주|캠퍼|엄마|아빠", t):
        out.append("3단계 타깃이 사람으로 구체화되지 않았다")
    out.extend(check_fake_review_claims(t, intel))
    return out


# --------------------------------------------------------------- 4단계
def check_cta(text: str, disclosure_required: bool = True) -> list[str]:
    out: list[str] = []
    t = str(text or "")
    if _has_any(t, BANNED_CTA_WORDS):
        out.append("구매 명령형 CTA 금지 — 클릭 명분으로 바꿔라")
    if not _has_any(t, CLICK_REASON_CUES):
        out.append("클릭 명분 없음 — 최저가·품번·재고·기한 같은 '왜 지금'을 넣어라")
    if _has_any(t, DEAD_LANDING):
        out.append("설명란·고정댓글 링크는 쇼츠에서 클릭 불가 — 프로필 링크/YouTube Shopping 태그로")
    if not _has_any(t, CLICKABLE_LANDING):
        out.append("착지점 미지정 — '프로필 링크 N번' 또는 '쇼핑 태그'를 명시")
    if disclosure_required and not _has_any(t, ("쿠팡 파트너스", "수수료")):
        out.append("대가성 문구 누락 — 공정위 심사지침 문구를 설명란·고정댓글에 둔다")
    return out


# --------------------------------------------------------------- 타이밍
def check_beat_timing(scenes: list[dict]) -> list[str]:
    """4단 창(0~5 · 5~14 · 14~22 · 22~28초)에 단계가 실제로 놓였는지 — 누적 초로 본다."""
    problems: list[str] = []
    windows = {b["id"]: (b["start"], b["end"]) for b in BEATS}
    t = 0.0
    for scene in scenes:
        sid = canonical(scene.get("id", ""))
        try:
            dur = float(scene.get("seconds", scene.get("dur", 0)) or 0)
        except (TypeError, ValueError):
            dur = 0.0
        start, end = t, t + dur
        if sid in windows:
            lo, hi = windows[sid]
            if start < lo - 0.01:
                problems.append(f"{sid} 가 {start:.1f}초에 시작 — {lo:.0f}초 이후여야 한다")
            elif start > lo + 1.0:
                problems.append(f"{sid} 가 {start:.1f}초에 시작 — 창({lo:.0f}초)보다 늦다")
            if end > hi + 1.2:
                problems.append(f"{sid} 가 {end:.1f}초에 끝남 — 창({hi:.0f}초)을 넘는다")
        t = end
    return problems


# --------------------------------------------------------------- 종합
def validate_script(scenes: list[dict], product_name: str = "",
                    disclosure_required: bool = True,
                    intel: dict | None = None) -> dict:
    """장면 리스트를 v5 룰에 대조한다.

    각 장면: {"id": "hook|pros|pick|cta", "seconds": 5.0, "text": "나레이션"}
    반환: {"ok", "seconds", "violations", "warnings", "stages"}
    """
    violations: list[str] = []
    warnings: list[str] = []
    total = total_seconds(scenes)
    if total < MIN_DURATION_S:
        violations.append(f"길이 {total}초 < 최소 {MIN_DURATION_S}초 — 4단을 채워 25~30초로")
    if total > MAX_DURATION_S:
        warnings.append(f"길이 {total}초 > 권장 상한 {MAX_DURATION_S}초")

    by_id: dict[str, list[dict]] = {}
    for s in scenes:
        by_id.setdefault(canonical(s.get("id", "")), []).append(s)
    for stage in STAGE_IDS:
        if stage not in by_id:
            violations.append(f"단계 누락: {stage}({STAGE_LABEL[stage]})")
        elif len(by_id[stage]) > 1:
            violations.append(f"단계 중복: {stage} — 한 단계는 한 장면")
    legacy = [str(s.get("id")) for s in scenes if str(s.get("id")) in LEGACY_IDS]
    if legacy:
        warnings.append(f"v4 비트 이름({', '.join(sorted(set(legacy)))}) — v5 는 hook/pros/pick/cta")

    hook = " ".join(s.get("text", "") for s in by_id.get("hook", []))
    if hook:
        violations.extend(check_hook(hook, product_name, intel))
    pros = " ".join(s.get("text", "") for s in by_id.get("pros", []))
    if pros:
        violations.extend(check_pros(pros, intel))
    pick = " ".join(s.get("text", "") for s in by_id.get("pick", []))
    if pick:
        violations.extend(check_pick(pick, intel))
    cta = " ".join(s.get("text", "") for s in by_id.get("cta", []))
    if cta:
        violations.extend(check_cta(cta, disclosure_required))

    timing = check_beat_timing(scenes)
    violations.extend(timing)

    stages = []
    t = 0.0
    for s in scenes:
        sid = canonical(s.get("id", ""))
        try:
            dur = float(s.get("seconds", s.get("dur", 0)) or 0)
        except (TypeError, ValueError):
            dur = 0.0
        stages.append(dict(id=sid, start=round(t, 2), end=round(t + dur, 2),
                           label=STAGE_LABEL.get(sid, sid), claim=s.get("claim", "")))
        t += dur
    return dict(ok=not violations, seconds=total, violations=violations, warnings=warnings,
                stages=stages, rule="v5-four-stage-review")


def render_beat_sheet(product: str, hook: str, pros: str, pick: str, cta: str,
                      landing: str = "프로필 링크 1번") -> str:
    """검증된 입력만으로 28초 4단 대본 뼈대를 만든다. 빈 값은 넣지 않는다."""
    beats = [("hook", 5.0, hook), ("pros", 9.0, pros), ("pick", 8.0, pick),
             ("cta", 6.0, f"{cta} {landing}".strip() + " " + DISCLOSURE)]
    total = sum(b[1] for b in beats)
    assert MIN_DURATION_S <= total <= MAX_DURATION_S, total
    lines = [f"# {product} · {STAGE_LABEL['hook']} ~ {STAGE_LABEL['cta']} · {total:.1f}초"]
    t = 0.0
    for bid, sec, text in beats:
        lines.append(f"{t:05.1f}~{t + sec:05.1f} [{STAGE_LABEL[bid]}] {text}")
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
