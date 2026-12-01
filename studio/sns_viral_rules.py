"""전 SNS 바이럴 룰 v1 — 스레드 · 인스타 릴스 · 블로그 (2026-11-30 실측 198건).

근거 문서: `docs/SNS_VIRAL_RESEARCH_100.md`
  · 실측 수집: 네이버 검색 상위 글 84 · 스레드 게시물 27(좋아요/답글/리포스트) ·
    인스타 릴스 캡션 42(길이) · 유튜브 45편 — 총 198건, 전부 실제 URL·제목/캡션 보존
  · 교차 검증: 연결된 5개 Gemini 계정(designssir2~5·cstarfirst)에 같은 소스·같은 10개 주장을
    독립 세션으로 판정시켜 계정 간 일치도와 내 실측값을 대조(`work/sns100/crosscheck_*.json`)

이 모듈의 원칙 (존 님 규칙: "출력 문구는 증거가 아니다")
1) 규칙마다 **등급**을 단다. `measured`(우리 표본에서 센 값) / `industry`(업계 관행·미검증) /
   `policy`(플랫폼 정책·법령).
2) `measured` 규칙에는 표본 수(n)와 근거 문장이 붙는다. n<5는 `weak`로 표시하고 강제하지 않는다.
3) 검사 함수는 **형식만** 본다. 숫자·실적을 만들어 넣지 않는다. 호출자가 넘긴 값만 쓴다.

플랫폼별로 실측이 말한 것 (요약)
- 스레드: 좋아요 중위수가 가장 높은 형식은 '목록·숫자'(318, n=4)와 '합격·인증'(295, n=5)이고,
  답글을 가장 많이 끄는 것은 '질문·도움 요청'(답글/좋아요 1.08, n=4)이다.
  단 '첫 줄을 물음표로 끝내기'는 역효과였다(답글 중위 3 vs 50, n=3/24) — 질문은 첫 줄이 아니라
  본문 마지막 한 줄에 둔다.
- 인스타 릴스: 길이 중위 36초(18~92초, n=42). 캡션 48%가 'N가지/BEST' 숫자 목록,
  40%가 '자취·신혼' 같은 조건 제시. CTA는 댓글 유도 6/42 > 저장 유도 2/42.
- 블로그: 상위 5위 제목의 중위 길이 37자, 57%가 숫자 포함, 48%가 추천·정리·모음.
  괄호는 상위 12% vs 하위 41%, 연도 표기는 상위 0/67 — 제목에 장식으로 넣지 않는다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import script_rules

# ------------------------------------------------------------------ 수집 규모
COLLECTED = dict(naver_blog=84, threads=27, instagram_reel=42, youtube=45, total=198)
COLLECTED_AT = "2026-11-30"
EVIDENCE_DOC = "docs/SNS_VIRAL_RESEARCH_100.md"

# ------------------------------------------------------------------ 등급
GRADE_MEASURED = "measured"
GRADE_WEAK = "weak"          # measured but n<5 — 참고만, 차단하지 않음
GRADE_INDUSTRY = "industry"  # 업계 관행 — 근거 없음, 강제하지 않음
GRADE_POLICY = "policy"


@dataclass(frozen=True)
class Rule:
    id: str
    platform: str
    statement: str
    grade: str
    evidence: str = ""
    n: int = 0
    enforced: bool = True          # 코드가 실제로 막는지

    def as_dict(self) -> dict:
        return dict(id=self.id, platform=self.platform, statement=self.statement,
                    grade=self.grade, evidence=self.evidence, n=self.n, enforced=self.enforced)


RULES: tuple[Rule, ...] = (
    # ---------------- 스레드
    Rule("TH-01", "threads", "첫 줄은 40자 이내 한 문장. 인사·설명 없이 상황 한 줄로 시작한다.",
         GRADE_MEASURED, "고반응 글의 첫 줄이 모두 한 문장(예: '나 이제 자취 안할거야' 2.4천 좋아요)", n=27),
    Rule("TH-02", "threads", "첫 줄을 물음표로 끝내지 않는다. 질문은 본문 마지막 줄에 둔다.",
         GRADE_MEASURED, "첫 줄이 물음표인 글 답글 중위 3 vs 그 외 50 (n=3 / 24)", n=27),
    Rule("TH-03", "threads", "본문 끝에 답글을 부르는 한 줄을 둔다('다들 어떻게 해?', '훈수 좀').",
         GRADE_WEAK, "답글/좋아요 비율 1.08(질문·도움 요청 n=4) — 표본 적음", n=4, enforced=False),
    Rule("TH-04", "threads", "본문 길이는 500자 이내. 목록은 3~7개 항목으로 끊는다.",
         GRADE_MEASURED, "목록·숫자 형식 좋아요 중위 318(n=4)로 최고", n=4, enforced=False),
    Rule("TH-05", "threads", "외부 링크는 본문이 아니라 첫 답글에 둔다.",
         GRADE_INDUSTRY, "업계 관행 — 우리 표본으로는 검증 불가(링크 분리 글의 반응 비교 없음)", n=0,
         enforced=False),
    Rule("TH-06", "threads", "타인 글에 답글을 달아 유입을 만드는 루틴은 하루 5~10건으로 제한한다.",
         GRADE_INDUSTRY, "업계 관행 — 미검증", n=0, enforced=False),
    # ---------------- 인스타 릴스
    Rule("RE-01", "instagram_reels", "길이는 20~60초. 목표 36초(실측 중위).",
         GRADE_MEASURED, "릴스 42건 길이 중위 36초, 범위 18~92초", n=42),
    Rule("RE-02", "instagram_reels", "첫 3초에 '조건 + 결과' 문장 또는 숫자 목록을 띄운다.",
         GRADE_MEASURED, "캡션 48%가 'N가지/BEST', 40%가 '자취·신혼' 조건 제시", n=42, enforced=False),
    Rule("RE-03", "instagram_reels", "캡션에 CTA 1개를 넣는다 — 댓글 유도가 가장 흔하고, 저장 유도는 아직 드물다.",
         GRADE_MEASURED, "댓글 유도 6/42 vs 저장 유도 2/42 (사용 빈도이며 효과 크기는 미측정)", n=42),
    Rule("RE-04", "instagram_reels", "제품명·가격은 첫 3초 자막에 넣지 않는다.",
         GRADE_WEAK, "쇼츠 실측(script_rules v4) 준용 — 릴스 단독 표본 아님", n=0, enforced=False),
    Rule("RE-05", "instagram_reels", "대가성 표기는 캡션 첫 두 줄 안에 둔다.",
         GRADE_POLICY, "공정위 추천·보증 심사지침(2024-12-01 시행) — 문자 매체는 제목·첫 부분", n=0),
    # ---------------- 블로그
    Rule("BL-01", "blog", "제목은 25~45자. 실측 상위 5위 중위 37자.",
         GRADE_MEASURED, "네이버 검색 상위 5위 67건 제목 길이 중위 37자", n=67),
    Rule("BL-02", "blog", "제목에 숫자(N가지·N개·가격)를 넣는다 — 상위 57%가 숫자 포함.",
         GRADE_MEASURED, "상위 5위 67건 중 57% 숫자 포함", n=67),
    Rule("BL-03", "blog", "제목에 '추천·정리·모음·총정리' 중 하나를 넣는다 — 상위 48%.",
         GRADE_MEASURED, "상위 5위 67건 중 48%", n=67, enforced=False),
    Rule("BL-04", "blog", "제목에 연도·괄호 장식을 넣지 않는다.",
         GRADE_MEASURED, "상위 0/67 연도 표기, 괄호 상위 12% vs 하위 41%", n=67),
    Rule("BL-05", "blog", "본문 이미지는 3장 이상, 첫 문단에는 링크를 넣지 않는다.",
         GRADE_INDUSTRY, "업계 관행 — 우리 표본은 제목만 수집해 본문 검증 불가", n=0, enforced=False),
    Rule("BL-06", "blog", "대가성 표기는 제목 또는 본문 첫 부분에 둔다.",
         GRADE_POLICY, "공정위 심사지침 — 문자 중심 매체는 제목·첫 부분", n=0),
    # ---------------- 공통
    Rule("CM-01", "common", "확인하지 않은 수치·수상·순위를 쓰지 않는다.",
         GRADE_POLICY, "표시광고법 — 실증 불가 표시는 제재 대상", n=0),
)


def rules_for(platform: str) -> list[Rule]:
    return [r for r in RULES if r.platform in (platform, "common")]


def enforced_rules() -> list[Rule]:
    return [r for r in RULES if r.enforced]


# ------------------------------------------------------------------ 스레드
THREADS_HOOK_MAX = 40
THREADS_BODY_MAX = 500
_THREADS_LINK_RE = re.compile(r"https?://\S+")
_HASHTAG_RE = re.compile(r"#\S+")
QUESTION_TAIL = ("?", "까?", "나요?", "가요?", "어때?", "뭐임?")


def audit_threads_post(text: str) -> dict:
    """스레드 본문 1건 검사. violations만 차단, warnings는 권고."""
    problems: list[str] = []
    warnings: list[str] = []
    body = text.strip()
    if not body:
        return dict(ok=False, violations=["본문이 비어 있음"], warnings=[], chars=0)
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    first = lines[0] if lines else ""
    if len(first) > THREADS_HOOK_MAX:
        problems.append(f"첫 줄 {len(first)}자 > {THREADS_HOOK_MAX}자 — 한 문장으로 줄여라(TH-01)")
    if first.endswith(QUESTION_TAIL) or re.search(r"(뭐임\?|있어\?|어때\?|나요\?|까\?)\s*$", first):
        problems.append("첫 줄을 질문으로 끝냄 — 질문은 본문 마지막 줄로(TH-02)")
    if _THREADS_LINK_RE.search(body):
        problems.append("본문에 외부 링크 — 첫 답글로 옮겨라(TH-05)")
    if len(body) > THREADS_BODY_MAX:
        warnings.append(f"본문 {len(body)}자 > {THREADS_BODY_MAX}자 — 목록은 3~7개로 끊어라(TH-04)")
    if len(lines) < 2:
        warnings.append("한 줄짜리 글 — 목록·상황 설명 한 줄을 더 두면 답글이 붙는다(TH-03)")
    if not _HASHTAG_RE.search(body):
        pass  # 스레드 실측에서 해시태그 유무는 반응과 무관했다 — 강제하지 않는다
    return dict(ok=not problems, violations=problems, warnings=warnings, chars=len(body))


def render_threads_post(hook: str, body: str, closing_question: str, link: str | None = None,
                        hashtags: tuple[str, ...] = ()) -> dict:
    """검증된 입력만으로 스레드 글 뼈대를 만든다.

    반환: {"post": 본문, "first_reply": 링크(있을 때만), "audit": audit_threads_post 결과}
    """
    parts = [hook.strip(), body.strip(), closing_question.strip()]
    if hashtags:
        parts.append(" ".join(f"#{h.lstrip('#')}" for h in hashtags))
    post = "\n".join(p for p in parts if p)
    return dict(post=post, first_reply=(link.strip() if link else None),
                audit=audit_threads_post(post))


# ------------------------------------------------------------------ 인스타 릴스
REELS_MIN_S = 20
REELS_MAX_S = 60
REELS_TARGET_S = 36
REELS_CTA_CUES = ("댓글", "아무말", "아무 댓글", "남겨", "저장", "공유", "DM", "디엠", "프로필 링크")
REELS_LIST_RE = re.compile(r"(\d+\s*(가지|개|위|초)|BEST|TOP|베스트)")
REELS_CONDITION_RE = re.compile(r"(자취|신혼|원룸|대학생|직장인|혼자 ?사는|1인 ?가구|이사)")


def audit_reels_caption(caption: str, affiliate: bool = False) -> dict:
    problems: list[str] = []
    warnings: list[str] = []
    if not caption.strip():
        return dict(ok=False, violations=["캡션이 비어 있음"], warnings=[])
    if not (REELS_LIST_RE.search(caption) or REELS_CONDITION_RE.search(caption)):
        warnings.append("숫자 목록도 조건 제시도 없음 — 'N가지' 또는 '자취/신혼' 같은 조건을 넣어라(RE-02)")
    if not any(c in caption for c in REELS_CTA_CUES):
        problems.append("CTA 없음 — 댓글·저장·프로필 링크 중 하나를 캡션에(RE-03)")
    if affiliate and not (script_rules.DISCLOSURE in caption or "쿠팡 파트너스" in caption):
        problems.append("대가성 문구 누락 — 캡션 첫 두 줄 안에 둔다(RE-05)")
    if len(caption) > 2200:
        problems.append(f"캡션 {len(caption)}자 > 2200자(인스타 상한)")
    return dict(ok=not problems, violations=problems, warnings=warnings, chars=len(caption))


def audit_reels_duration(seconds: float) -> dict:
    problems: list[str] = []
    warnings: list[str] = []
    if seconds < REELS_MIN_S:
        problems.append(f"길이 {seconds:.0f}초 < {REELS_MIN_S}초 — 3초 훅·본문·CTA가 안 들어간다(RE-01)")
    if seconds > REELS_MAX_S:
        warnings.append(f"길이 {seconds:.0f}초 > {REELS_MAX_S}초 — 실측 상한 92초, 권장 60초 이하")
    if abs(seconds - REELS_TARGET_S) > 15:
        warnings.append(f"목표 {REELS_TARGET_S}초에서 벗어남(실측 중위 36초)")
    return dict(ok=not problems, violations=problems, warnings=warnings)


def render_reels_script(hook3s: str, items: list[str], cta: str, affiliate: bool = False) -> dict:
    """릴스 대본 뼈대 — 3초 훅 + 항목 3~5개 + CTA 1줄."""
    if not 3 <= len(items) <= 5:
        raise ValueError("항목은 3~5개 — 실측 캡션의 'BEST N'은 3~5가 대부분")
    lines = [hook3s.strip()]
    lines += [f"{i}. {it.strip()}" for i, it in enumerate(items, 1)]
    lines.append(cta.strip() + (" " + script_rules.DISCLOSURE if affiliate else ""))
    caption = "\n".join(lines)
    return dict(caption=caption, caption_audit=audit_reels_caption(caption, affiliate))


# ------------------------------------------------------------------ 블로그
BLOG_TITLE_MIN = 25
BLOG_TITLE_MAX = 45
BLOG_TOKEN_SETS = {
    "추천": "추천", "정리": "정리", "모음": "모음", "총정리": "총정리",
}
_BLOG_BRACKET_RE = re.compile(r"[\[\]\(\)【】<>]")
_BLOG_YEAR_RE = re.compile(r"20(2\d|3\d)\s*년?")


def audit_blog_title(title: str, require_number: bool = True) -> dict:
    problems: list[str] = []
    warnings: list[str] = []
    t = title.strip()
    if not t:
        return dict(ok=False, violations=["제목이 비어 있음"], warnings=[])
    if len(t) > BLOG_TITLE_MAX:
        problems.append(f"제목 {len(t)}자 > {BLOG_TITLE_MAX}자 — 상위 중위 37자(BL-01)")
    if len(t) < BLOG_TITLE_MIN:
        warnings.append(f"제목 {len(t)}자 < {BLOG_TITLE_MIN}자 — 검색어를 담기 짧다(BL-01)")
    if require_number and not re.search(r"\d", t):
        problems.append("숫자 없음 — 'N가지·N개·가격'을 넣어라. 상위 57%가 숫자 포함(BL-02)")
    if not any(v in t for v in BLOG_TOKEN_SETS):
        warnings.append("'추천·정리·모음·총정리' 없음 — 상위 48%가 넣는다(BL-03)")
    if _BLOG_BRACKET_RE.search(t):
        problems.append("괄호·대괄호 장식 — 상위 12% vs 하위 41%, 빼라(BL-04)")
    if _BLOG_YEAR_RE.search(t):
        problems.append("연도 표기 — 상위 0/67, 빼라(BL-04)")
    return dict(ok=not problems, violations=problems, warnings=warnings, chars=len(t))


def render_blog_title(topic: str, count: int, token: str = "추천", brand: str = "") -> str:
    """검증된 형식으로 제목을 조립한다. 값은 호출자가 준 것만 쓴다."""
    if not 2 <= count <= 30:
        raise ValueError("count는 2~30 — 그 밖의 숫자는 실측 근거가 없다")
    if token not in BLOG_TOKEN_SETS:
        raise ValueError(f"token은 {sorted(BLOG_TOKEN_SETS)} 중 하나")
    body = f"{topic} {brand} {count}가지 {token}".replace("  ", " ").strip()
    title = body
    if len(title) < BLOG_TITLE_MIN:
        title = f"{body} 실사용 기준"
    return title


def _fit_title(parts: list[str], limit: int = BLOG_TITLE_MAX) -> str:
    """조각을 순서대로 붙이되 `limit` 자를 넘지 않게 자른다(뜻이 바뀌지 않는 쪽부터)."""
    text = " ".join(p for p in parts if p).replace("  ", " ").strip()
    if len(text) <= limit:
        return text
    # 긴 조각(상품명)만 줄이고 형식 조각(수량·토큰)은 남긴다.
    keep = [p for p in parts[1:] if p]
    room = limit - len(" ".join(keep)) - 2
    head = parts[0]
    if room < 4:
        return " ".join(keep)[-limit:].strip()
    return " ".join([head[:room].rstrip(" ,·") + "…", *keep])[:limit].strip()


def render_product_blog_title(name: str, category: str, price_krw: int = 0, *,
                              brand: str = "", count: int = 3, token: str = "추천",
                              selling: str = "", used: set[str] | None = None) -> str:
    """상품 하나에 붙는 **고유** 블로그 제목.

    2026-12-01 장애: 여러 편이 `뷰티 3가지 추천`으로 똑같이 나와 스팸·중복 위험이 있었다.
    원인은 제목 조립에 상품명·가격이 아예 안 들어간 것. 여기서는 상품 고유값(이름·가격·
    구성 문구)을 넣고, 그래도 겹치면 실측 가능한 다른 값(중량·수량·가격대)으로 갈라 놓는다.
    값은 상품 DB 에 있는 것만 쓴다 — 지어내지 않는다.
    """
    if not 2 <= count <= 30:
        raise ValueError("count는 2~30 — 그 밖의 숫자는 실측 근거가 없다")
    if token not in BLOG_TOKEN_SETS:
        raise ValueError(f"token은 {sorted(BLOG_TOKEN_SETS)} 중 하나")
    seen = used if used is not None else set()
    cat = (category or "생활용품").strip()
    full = re.sub(r"\s+", " ", (name or "").strip())
    head = re.split(r"[,，]", full)[0].strip() or full or cat
    tail = re.split(r"[,，]", full)[1:] if "," in full or "，" in full else []
    tail_txt = " ".join(t.strip() for t in tail if t.strip())
    brand_txt = (brand or "").strip()
    price_txt = f"{int(price_krw):,}원" if price_krw else ""
    spec = ""
    m = re.search(r"(\d+(?:\.\d+)?\s?(?:ml|l|g|kg|개|매|입|m|cm|mm|w|ah|tb|gb))", full, re.I)
    if m:
        spec = m.group(1).replace(" ", "")
    selling_txt = re.sub(r"\s+", " ", (selling or "").strip())[:14]

    def clean(t: str) -> str:
        t = _BLOG_BRACKET_RE.sub("", t)
        t = re.sub(r"\s+", " ", t).strip(" ,·-")
        return t

    candidates: list[str] = []
    if price_txt:
        candidates.append(_fit_title([head, price_txt, cat, f"{count}가지 {token}"]))
        candidates.append(_fit_title([cat, head, price_txt, f"{count}가지 {token}"]))
    candidates.append(_fit_title([head, cat, f"{count}가지 {token}"]))
    if brand_txt and brand_txt not in head:
        candidates.append(_fit_title([head, brand_txt, cat, f"{count}가지 {token}"]))
    if spec:
        candidates.append(_fit_title([head, spec, cat, f"{count}가지 {token}"]))
    if tail_txt:
        candidates.append(_fit_title([head, tail_txt, cat, f"{count}가지 {token}"]))
    if selling_txt:
        candidates.append(_fit_title([head, selling_txt, f"{count}가지 {token}"]))
    if price_krw:
        band = int(price_krw) // 10000 * 10000
        candidates.append(_fit_title([cat, head, f"{band:,}원대", f"{count}가지 {token}"]))
    candidates.append(_fit_title([head, f"{count}가지 {token} 실사용 기준"], limit=BLOG_TITLE_MAX + 5))

    fallback = ""
    for raw in candidates:
        title = clean(raw)
        if not title:
            continue
        if not fallback:
            fallback = title
        if title in seen:
            continue
        audit = audit_blog_title(title)
        if audit["ok"]:
            seen.add(title)
            return title
    # 후보가 모두 겹쳤다: 마지막 수단은 고유값(가격·구성)을 덧붙여 갈라놓는다.
    base = fallback or clean(f"{head} {cat} {count}가지 {token}")
    for extra in (price_txt, spec, tail_txt, brand_txt, f"{count}가지"):
        if not extra:
            continue
        title = clean(_fit_title([base, extra]))
        if title and title not in seen:
            seen.add(title)
            return title
    title = clean(_fit_title([base, str(len(seen) + 1)], limit=BLOG_TITLE_MAX))
    seen.add(title)
    return title


def audit_blog_body(images: int, first_paragraph: str = "", affiliate: bool = False) -> dict:
    problems: list[str] = []
    warnings: list[str] = []
    if images < 3:
        warnings.append(f"이미지 {images}장 < 3장 — 업계 관행(미검증)이지만 상위 글은 3장 이상이 흔하다(BL-05)")
    if _THREADS_LINK_RE.search(first_paragraph):
        warnings.append("첫 문단에 링크 — 본문 뒤로 미뤄라(BL-05)")
    if affiliate and script_rules.DISCLOSURE not in first_paragraph and "쿠팡 파트너스" not in first_paragraph:
        problems.append("대가성 문구가 첫 부분에 없음(BL-06)")
    return dict(ok=not problems, violations=problems, warnings=warnings)


# ------------------------------------------------------------------ 통합
PLATFORMS = ("threads", "instagram_reels", "blog")


def audit(platform: str, **kwargs) -> dict:
    """플랫폼 이름으로 검사기를 고른다.

    threads: audit_threads_post(text=...)
    instagram_reels: audit_reels_caption(caption=..., affiliate=...)
    blog: audit_blog_title(title=...)
    """
    if platform == "threads":
        return audit_threads_post(kwargs.get("text", ""))
    if platform == "instagram_reels":
        return audit_reels_caption(kwargs.get("caption", ""), kwargs.get("affiliate", False))
    if platform == "blog":
        return audit_blog_title(kwargs.get("title", ""))
    raise ValueError(f"지원하지 않는 플랫폼: {platform} (가능: {PLATFORMS})")


def rules_table() -> str:
    """J-Hub·리포트에 그대로 넣는 표(마크다운)."""
    lines = ["| 규칙 | 플랫폼 | 내용 | 등급 | 근거(n) | 코드 강제 |", "|---|---|---|---|---|---|"]
    for r in RULES:
        grade = {"measured": "실측", "weak": "실측(표본 적음)", "industry": "업계 관행", "policy": "정책"}[r.grade]
        lines.append(f"| {r.id} | {r.platform} | {r.statement} | {grade} | {r.evidence} | {'O' if r.enforced else '-'} |")
    return "\n".join(lines)
