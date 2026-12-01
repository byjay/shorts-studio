"""리뷰 기반 4단 대본 엔진 — 프롬프트·파싱·기계 교정·화면 재료.

`product_intel` 이 만든 리뷰 분석(유형·강점·변화·타깃·아쉬움)을 **그대로** 4단
대본의 재료로 쓴다. 이 모듈이 정하는 것:

1) `prompt_for()`  — Claude(studio.ultra) 에 보낼 4단 대본 프롬프트
2) `parse()`       — 모델 JSON 을 4단 비트로
3) `repair()`      — 룰 위반만 기계적으로 고친다(문장을 새로 쓰지 않고, 분석 재료만 붙인다)
4) `template()`    — 엔진이 없을 때의 결정적 4단 뼈대
5) `headline_for`·`emphasis_for`·`popup_for` — 상단 헤드라인 / 자막 강조어 / 수치 팝업

정직 규칙: 리뷰 원문을 받지 않았으면(`review_basis != "reviews"`) "리뷰에서 난리"라고
말하지 않는다. 대신 상품 정보에서 확인되는 사실(용도·가격·할인)만 말한다.
"""
from __future__ import annotations

import re

from . import korean_text as K
from . import script_rules as R

DEFAULT_SECONDS = {b["id"]: float(b["seconds"]) for b in R.BEATS}
SECONDS_RANGE = {  # 단계별 허용 초
    "hook": (3.5, 5.5), "pros": (6.5, 10.0), "pick": (6.0, 9.0), "cta": (4.0, 7.0),
}


def _clean(text: str) -> str:
    return K.normalize(str(text or ""))


def _cut(text: str, limit: int) -> str:
    """길이 제한 컷 — **단어 중간에서 끊지 않는다**(2026-12-01 검수).

    실측: 상품명이 `OYEAH 다용도 핸디형 4…` 처럼 잘려 화면·자막에 그대로 나가고,
    말줄임표 뒤에 마침표가 붙어 `….` 가 되는 문장도 있었다. 상품명·제목은 쉼표로
    항목이 나뉘는 경우가 많아 쉼표·가운데점 경계를 먼저 쓰고, 그런 경계가 없을
    때만 어절 경계 + 말줄임표로 내려간다.
    """
    s = _clean(text)
    if len(s) <= limit:
        return s
    window = s[:limit]
    for sep in (",", "·", "/"):
        i = window.rfind(sep)
        if i >= max(6, limit // 3):
            head = window[:i].rstrip(" ,·/-\u2026")
            if head:
                return head
    if " " in window:
        window = window[: window.rfind(" ")]
    return window.rstrip(" ,·-/\u2026") + "…"


# ---------------------------------------------------------------- 프롬프트
def prompt_for(product: dict, intel: dict) -> str:
    """Claude Opus 5.5 용 4단 대본 프롬프트(리뷰 분석을 재료로 그대로 넣는다)."""
    types = "\n".join(
        f"- {r.get('label', '')}({r.get('axis', '')})" + (f": {r.get('evidence', '')}" if r.get("evidence") else "")
        for r in (intel.get("review_types") or [])[:8])
    pros = "\n".join(f"- {p}" for p in (intel.get("reviews_pros") or []))
    basis = str(intel.get("review_basis") or "info")
    review_rule = (
        "리뷰 원문을 받았으므로 '리뷰에서/써 본 사람들이'라고 말해도 된다. 단 인용문·개수는 주어진 것만."
        if basis == "reviews" else
        "리뷰 원문을 받지 않았다. **'리뷰에서 난리'·'리뷰 N개'·'별점' 같은 말을 쓰지 마라.** "
        "아래 분석 자료(상품 정보 기반)만 말한다.")
    name = str(product.get("name") or "")
    price = int(product.get("price_krw") or 0)
    discount = int(product.get("discount_pct") or 0)
    return f"""너는 한국 쿠팡 쇼핑 쇼츠 대본 작가다. 아래 상품을 **리뷰 기반 4단 전환 구조**로 28초 대본으로 쓴다.
말은 사람이 말하듯 자연스러운 구어체(해요체로 통일 — '~이에요/줄어요/좋아요'), 맞춤법·띄어쓰기·단위 표기(11,700원·30ml)를 지킨다.

[상품]
이름: {name}
카테고리: {product.get('category_name') or product.get('category') or ''} / 가격: {price:,}원 / 할인: {discount or '기록 없음'}%
핵심 용도: {intel.get('core_use') or ''}
검색 의도: {intel.get('search_intent') or ''}
첫 문장 후보: {intel.get('hook_line') or ''}

[리뷰 분석 — 유형]
{types or '- 없음'}

[리뷰 분석 — 강점]
{pros or '- 없음'}
쓰고 나서: {intel.get('before_after_effect') or ''}
추천 대상: {intel.get('target_who') or ''}
솔직한 아쉬움: {intel.get('drawback') or ''}
자막 강조어: {', '.join(intel.get('review_keywords') or [])}

[{review_rule}]

[4단 구조 — 반드시 이 순서와 초]
1) hook 0~5초: "요즘 리뷰에서 난리 난 이런 제품이 있다" 식으로 시작한다. **첫 1초 안에 상품명·핵심 용도·검색 의도**가
   한 번에 보이게. (예: "매일 바르는 선크림, 2개에 11,700원입니다") 1~2문장, 60자 이내.
2) pros 5~14초: 위 리뷰 강점 중 2개 이상을 **분석에 있는 체감 언어 그대로** 넣고, "쓰고 나서" 달라진 점을 1문장.
   숫자를 새로 만들지 않는다. 2~3문장, 120자 이내.
3) pick 14~22초: 솔직한 아쉬움 1가지를 말한 뒤 **"그러니 OO한 분은 무조건 하세요"** 형태로 타깃을 콕 집는다.
   아쉬움은 치명적이지 않은 것. 같은 아쉬움 문장을 두 번 말하지 않는다. 2문장, 100자 이내.
4) cta 22~28초: "가격표와 품번은 프로필 링크 1번"처럼 클릭 명분 + 착지점. 마지막에
   "{R.DISCLOSURE}" 를 **그대로** 넣는다. '구매하세요/사세요/클릭하세요' 금지.

[출력 — JSON만]
{{"stages":[
 {{"id":"hook","seconds":5,"text":"...","headline":"14자 이내 화면 헤드라인","emphasis":["강조어1","강조어2"]}},
 {{"id":"pros","seconds":9,"text":"...","headline":"12자 이내","emphasis":["..."]}},
 {{"id":"pick","seconds":8,"text":"...","headline":"12자 이내","emphasis":["..."]}},
 {{"id":"cta","seconds":6,"text":"...","headline":"12자 이내","emphasis":[]}}
]}}"""


# ---------------------------------------------------------------- 파싱
def parse(text: str) -> list[dict]:
    """모델 JSON → 4단 비트. 형식이 다르면 빈 목록(호출자가 템플릿으로 내려간다)."""
    from . import pool as P

    data = P.parse_json_block(text) or {}
    raw = data.get("stages") or data.get("beats") or []
    out: list[dict] = []
    for i, row in enumerate(raw):
        if not isinstance(row, dict):
            continue
        sid = R.canonical(row.get("id") or (R.STAGE_IDS[i] if i < len(R.STAGE_IDS) else ""))
        if sid not in R.STAGE_IDS:
            continue
        out.append(dict(id=sid, seconds=float(row.get("seconds") or DEFAULT_SECONDS[sid]),
                        text=str(row.get("text") or ""), headline=str(row.get("headline") or ""),
                        emphasis=[str(x) for x in (row.get("emphasis") or [])][:3],
                        claim=str(row.get("claim") or "")))
    return out


# ---------------------------------------------------------------- 교정
def _ensure_stages(beats: list[dict], template: list[dict]) -> list[dict]:
    by_id = {b["id"]: b for b in beats if b.get("id") in R.STAGE_IDS}
    out = []
    for stage in R.STAGE_IDS:
        b = by_id.get(stage) or dict(template[[t["id"] for t in template].index(stage)])
        if not str(b.get("text") or "").strip():
            b = dict(template[[t["id"] for t in template].index(stage)])
        lo, hi = SECONDS_RANGE[stage]
        sec = float(b.get("seconds") or DEFAULT_SECONDS[stage])
        b["seconds"] = round(min(hi, max(lo, sec)), 1)
        out.append(b)
    return out


def _fit_total(beats: list[dict]) -> list[dict]:
    """25~30초로 맞춘다 — 늘릴 때는 pros→pick, 줄일 때는 pros→hook 순."""
    total = sum(b["seconds"] for b in beats)
    if total < 27.0:
        need, i = 27.0 - total, 0
        while need > 0.05 and i < 40:
            for b in beats:
                lo, hi = SECONDS_RANGE[b["id"]]
                if b["seconds"] + 0.5 <= hi and need > 0.05:
                    b["seconds"] = round(b["seconds"] + 0.5, 1)
                    need -= 0.5
            i += 1
    elif total > 30.0:
        over = total - 30.0
        for sid in ("cta", "pros", "hook", "pick"):
            b = next(x for x in beats if x["id"] == sid)
            lo, _hi = SECONDS_RANGE[sid]
            take = min(over, max(0.0, b["seconds"] - lo))
            b["seconds"] = round(b["seconds"] - take, 1)
            over -= take
            if over <= 0.05:
                break
    return beats


def _add_sentence(text: str, sentence: str) -> str:
    """문장을 덧붙이되, 이미 같은 말이 있으면 붙이지 않는다(중복 방지)."""
    s = str(text or "").strip()
    add = str(sentence or "").strip()
    if not add:
        return s
    if not s:
        return add
    words = [w for w in re.findall(r"[0-9A-Za-z가-힣+]{2,}", add)]
    if words and sum(1 for w in words if w in s) / len(words) >= 0.7:
        return s
    if s[-1] in ".!?…":
        return f"{s} {add}"
    return f"{s}. {add}"


def repair(beats: list[dict], product: dict, intel: dict | None = None) -> list[dict]:
    """룰 위반만 기계적으로 고친다 — 문장을 새로 쓰지 않고 분석 재료를 붙인다."""
    intel = intel or {}
    tmpl = template(product, intel)
    beats = _ensure_stages([dict(b) for b in beats], tmpl)
    by_id = {b["id"]: b for b in beats}
    cues = list(intel.get("review_cues") or [])

    # 1단계 — 상품명·용도가 아예 빠졌으면 그 자리만 분석의 첫 문장으로 바꾼다
    hook = by_id["hook"]
    name = str(product.get("name") or "")
    name_words = [w for w in re.split(r"[\s,]+", name) if len(w) >= 2][:4]
    core = str(intel.get("core_use") or "")
    has_id = any(w in _clean(hook.get("text", "")) for w in name_words) or (
        core and any(w in _clean(hook.get("text", "")) for w in re.split(r"[\s,·]+", core) if len(w) >= 2))
    if not has_id and tmpl[0]["text"]:
        hook["text"] = tmpl[0]["text"]

    # 2단계 — 리뷰 강점 2개·변화 문장 보강
    pros = by_id["pros"]
    hits = R._cue_hits(_clean(pros.get("text", "")), cues) if cues else []
    extra = [p for p in (intel.get("reviews_pros") or [])]
    if len(hits) < 2 and extra:
        pros["text"] = _add_sentence(pros.get("text", ""), extra[0])
        if len(extra) > 1:
            pros["text"] = _add_sentence(pros.get("text", ""), extra[1])
    if not R._has_any(_clean(pros.get("text", "")), R.CHANGE_CUES) and intel.get("before_after_effect"):
        pros["text"] = _add_sentence(pros.get("text", ""), intel["before_after_effect"])

    # 3단계 — 아쉬움·타깃 보강
    pick = by_id["pick"]
    ptext = _clean(pick.get("text", ""))
    if not R._has_any(ptext, R.DRAWBACK_CUES) and intel.get("drawback"):
        bad = str(intel["drawback"]).strip().rstrip(".")
        body = re.sub(r"^(아쉬운 점은|솔직히)\s*", "", bad)
        if body and body[:12] in ptext:          # 이미 같은 말이 있으면 표지만 붙인다(중복 금지)
            if "솔직히" in ptext:
                ptext = re.sub(r"솔직히\s*", "아쉬운 점은 ", ptext, count=1)
            else:
                ptext = ptext.replace(body[:12], "아쉬운 점은 " + body[:12], 1)
        else:
            ptext = _add_sentence("아쉬운 점은 " + body, ptext)
    if not R._has_any(ptext, R.TARGET_CUES) and intel.get("target_who"):
        who = str(intel["target_who"]).rstrip(".")
        ptext = _add_sentence(ptext, f"그러니 {who}라면 무조건 하세요")
    pick["text"] = ptext

    # 4단계 — 클릭 명분·착지점·대가성
    cta = by_id["cta"]
    ctext = _clean(cta.get("text", ""))
    if not R._has_any(ctext, R.CLICK_REASON_CUES):
        ctext = _add_sentence(ctext, "가격표와 품번은 프로필 링크 1번에 있습니다")
    if not R._has_any(ctext, R.CLICKABLE_LANDING):
        ctext = _add_sentence(ctext, "프로필 링크 1번")
    if "파트너스" not in ctext:
        ctext = _add_sentence(ctext, R.DISCLOSURE)
    cta["text"] = ctext

    # 화살표·문장부호 교정 뒤 한 번 더 규칙을 본다(2차 교정 — 문장은 새로 쓰지 않는다)
    # 강조어는 자막에 실제로 보이는 말만 남긴다(보이지 않는 강조는 박스가 안 그려진다)
    for b in beats:
        body = re.sub(r"\s+", "", _clean(b.get("text", "")))
        kept: list[str] = []
        for w in (b.get("emphasis") or []):
            k = re.sub(r"[^0-9A-Za-z가-힣]", "", str(w))
            if len(k) >= 2 and (k in body or (len(k) >= 3 and k[:2] in body)):
                kept.append(str(w))
        b["emphasis"] = kept[:2]
    out = K.normalize_beats([by_id[s] for s in R.STAGE_IDS])
    for _ in range(2):
        again = {b["id"]: b for b in out}
        pro = again["pros"]
        if not R._has_any(pro["text"], R.CHANGE_CUES):
            pro["text"] = _add_sentence(pro["text"], "쓰고 나서 손이 먼저 가게 됩니다")
        pk = again["pick"]
        if not R._has_any(pk["text"], R.TARGET_CUES):
            pk["text"] = _add_sentence(pk["text"], "이런 사람은 무조건입니다")
        out = K.normalize_beats(list(again.values()))
    for b in out:                       # 헤드라인·강조어도 같은 교정 규칙
        if not b.get("headline"):
            b["headline"] = headline_for(b["id"], intel)
        if not b.get("emphasis"):
            b["emphasis"] = emphasis_for(b["id"], intel, b.get("text", ""))
    return _fit_total(out)


# ---------------------------------------------------------------- 템플릿
def template(product: dict, intel: dict | None = None) -> list[dict]:
    """분석 재료만으로 만드는 결정적 4단 뼈대(엔진 실패 시 폴백)."""
    intel = intel or {}
    name = str(product.get("name") or "")
    price = int(product.get("price_krw") or 0)
    head = _cut(intel.get("product_head") or name, 22)
    core = str(intel.get("core_use") or "").rstrip(".")
    pros = [str(x).rstrip(".") for x in (intel.get("reviews_pros") or [])]
    change = str(intel.get("before_after_effect") or "").rstrip(".")
    target = str(intel.get("target_who") or "").rstrip(".")
    bad = str(intel.get("drawback") or "").rstrip(".")
    hook = ((f"{head}{'' if head.endswith('…') else '.'} {price:,}원. {core} 하나로 끝납니다"
             if price and core
             else f"{head}{'' if head.endswith('…') else '.'} {core} 하나로 끝납니다" if core else head))
    pros_text = ". ".join([p for p in pros[:3] if p]) or "리뷰에서 강점으로 꼽힌 구성이 알찬 편"
    if change and change not in pros_text:
        pros_text = _add_sentence(pros_text, change)
    if not any(c in pros_text for c in R.CHANGE_CUES):
        pros_text = _add_sentence(pros_text, "쓰고 나서 손이 먼저 가게 되는 쪽")
    from .product_intel import with_이라면

    pick = (bad if bad.startswith("아쉬운") else f"아쉬운 점은 {bad}.") if bad else "아쉬운 점은 조건 확인이 필요하다는 것입니다."
    pick = _add_sentence(pick, f"그래도 {with_이라면(target or '매일 쓰는 사람')} 무조건입니다.")
    cta = f"가격표와 품번은 프로필 링크 1번에 올려뒀습니다. {R.DISCLOSURE}"
    return [
        dict(id="hook", seconds=DEFAULT_SECONDS["hook"], text=hook,
             headline=_cut(intel.get("headline", {}).get("hook") or head, 16), emphasis=[]),
        dict(id="pros", seconds=DEFAULT_SECONDS["pros"], text=pros_text,
             headline=_cut(intel.get("headline", {}).get("pros") or "리뷰 강점", 13), emphasis=[]),
        dict(id="pick", seconds=DEFAULT_SECONDS["pick"], text=pick,
             headline=_cut(intel.get("headline", {}).get("pick") or "이런 사람 추천", 13), emphasis=[]),
        dict(id="cta", seconds=DEFAULT_SECONDS["cta"], text=cta,
             headline=_cut(intel.get("headline", {}).get("cta") or "프로필 링크 1번", 13), emphasis=[]),
    ]


# ---------------------------------------------------------------- 화면 재료
def headline_for(stage: str, intel: dict) -> str:
    """상단 헤드라인 — 리뷰 유형의 체감 언어를 그대로 쓴다."""
    head = (intel.get("headline") or {}).get(stage) or ""
    if head:
        return _cut(head, 16)
    kws = list(intel.get("review_keywords") or [])
    if stage == "pros" and kws:
        return _cut(kws[0], 13)
    if stage == "pick":
        return _cut(intel.get("target_who") or "이런 사람 추천", 13)
    if stage == "cta":
        return "프로필 링크 1번"
    return _cut(intel.get("product_head") or intel.get("core_use") or "", 16)


def emphasis_for(stage: str, intel: dict, text: str = "") -> list[str]:
    """자막에서 강조 표시할 말 — 그 문장에 실제로 있는 리뷰 체감어만(없으면 비운다)."""
    body = str(text or "")
    if stage == "pick":
        return ["무조건"] if "무조건" in body else []
    if stage == "cta":
        return []
    words = [w for w in (intel.get("review_keywords") or []) if w and w in body]
    if not words:
        words = [w for w in review_words(intel) if w and w in body]
    return words[:2]


def review_words(intel: dict) -> list[str]:
    """유형 라벨 조각 — 강조어 후보(문장에 있을 때만 쓴다)."""
    out: list[str] = []
    for r in (intel.get("review_types") or []):
        base = str(r.get("label") or "").split("·")[0]
        if base and base not in out:
            out.append(base)
    return out


def popup_for(stage: str, product: dict, intel: dict) -> str:
    """수치 팝업 — 상품 DB 값만(개당·할인·가격). 2단계에만 하나."""
    if stage != "pros":
        return ""
    price = int(product.get("price_krw") or 0)
    disc = int(product.get("discount_pct") or 0)
    name = str(product.get("name") or "")
    m = re.search(r"(\d+)\s*(개|입|매|팩)", name)
    if price and m and int(m.group(1)) >= 2:
        unit = price // int(m.group(1))
        return f"개당 {unit:,}원"
    if disc:
        return f"{disc}% 할인"
    return f"{price:,}원" if price else ""


def timeline(beats: list[dict], product: dict, intel: dict) -> list[dict]:
    """4단 타임라인(초·단계·대사·헤드라인·강조어·팝업)."""
    rows, t = [], 0.0
    for b in beats:
        dur = float(b.get("seconds") or 0)
        rows.append(dict(at=round(t, 1), end=round(t + dur, 1), stage=b["id"],
                         label=R.STAGE_LABEL.get(b["id"], b["id"]),
                         text=b.get("text", ""),
                         headline=b.get("headline") or headline_for(b["id"], intel),
                         emphasis=list(b.get("emphasis") or []),
                         popup=popup_for(b["id"], product, intel)))
        t += dur
    return rows
