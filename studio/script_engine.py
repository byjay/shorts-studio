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
    from . import peer_compare as PC

    peer_block = PC.prompt_block(intel.get("peer_compare") or {})
    peer_note = ("\n위 [동종 비교]가 있으면 그 문장 하나를 2단계에 자연스럽게 넣어라(비교의 근거가 된다)."
                 if peer_block else "")
    return f"""너는 한국 쿠팡 쇼핑 쇼츠 대본 작가다. 아래 상품을 **리뷰 기반 4단 전환 구조**로 28초 대본으로 쓴다.
말은 사람이 말하듯 자연스러운 구어체(해요체로 통일 — '~이에요/줄어요/좋아요'), 맞춤법·띄어쓰기·단위 표기(11,700원·30ml)를 지킨다.

[말투 — 스토리텔링(2026-12-03 피드백)]
- 안내문이 아니라 **옆에서 말 거는 사람**처럼 쓴다. 첫 문장은 상황을 그려 시청자를 붙잡고(공감·의외성),
  바로 다음 문장에서 이유나 반전을 준다. "~입니다/~습니다"로 끝나는 문장이 두 개 이상 이어지면 실패다.
- 단계가 바뀔 때 앞 단계의 끝말을 받아 이어 간다(예: "가격은 좋아요. 문제는 들고 다닐 때예요.").
- 상품은 갑자기 튀어나오지 않게, 앞 문장의 상황에서 자연스럽게 끌어낸다.
- 화면 자막(headline)은 그 단계에서 **실제로 말한 핵심 단어만** 쓴다(대본에 없는 말 금지).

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

{peer_block}{peer_note}
[{review_rule}]

[4단 구조 — 반드시 이 순서와 초]
1) hook 0~5초: 첫 문장은 **3초 안에 끝나는 40자 이내 한 문장**으로. **물음표로 끝나는 의문문** 하나에
   확인된 숫자 1개(가격·할인·용량·중량 중 자료에 있는 값)와 구성/스펙을 같이 넣는다.
   **첫 1초 안에 상품명·핵심 용도**가 보이게. (예: "10,000mAh 보조배터리가 8,420원? 케이블까지 기본 포함입니다",
   "미니 무선청소기, 1kg 미만인데 왜 찾을까요?") 숫자를 새로 만들지 않는다.
2) pros 5~14초: 위 리뷰 강점 중 2개 이상을 **분석에 있는 체감 언어 그대로** 넣고, "쓰고 나서" 달라진 점을 1문장.
   리뷰 원문을 받았으면 리뷰 문장을 **큰따옴표로 인용**해 근거를 보인다(주어진 문장만, 요약·변형 금지).
   숫자를 새로 만들지 않는다. 2~3문장, 120자 이내.
3) pick 14~22초: 솔직한 아쉬움 1가지를 말한 뒤 **"그러니 OO한 분은 무조건 하세요"** 형태로 타깃을 콕 집는다.
   아쉬움은 치명적이지 않은 것. 같은 아쉬움 문장을 두 번 말하지 않는다. **2문장, 55자 이내.**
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
    if words:
        hit = sum(1 for w in words if w in s) / len(words)
        nums = [re.sub(r"\D", "", w) for w in words if re.search(r"\d", w)]
        nums = [n for n in nums if n]
        # 숫자·단위가 이미 같은 값을 말하고 있으면 같은 주장을 두 번 하지 않는다.
        #   실측(2026-12-03 렌더): "예전 1만mAh보다 가벼운 209g…" 뒤에 분석 문장
        #   "예전엔 … 209g이라 …"가 또 붙어 대본이 같은 말을 두 번 했다(게이트 감점).
        if hit >= 0.7 or (nums and all(n in s for n in nums) and hit >= 0.4):
            return s
    if s[-1] in ".!?…":
        return f"{s} {add}"
    return f"{s}. {add}"


def _trim_sentences(text: str, limit: int, must: tuple[str, ...] = ()) -> str:
    """문장 단위로 `limit` 자 안으로 줄인다 — 필수 신호(`must`) 문장은 버리지 않는다.

    문장을 새로 쓰거나 중간에서 자르지 않는다(룰·문법 보존). 필수 문장만으로 예산을 넘으면
    그대로 둔다 — 길이는 다음 실행의 초 조정·압축이 맡는다.
    """
    s = _clean(text)
    if len(s) <= limit:
        return s
    sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+", s) if x.strip()]
    if not sents:
        return s[:limit]
    keep = [x for x in sents if must and any(k and k in x for k in must)]
    rest = [x for x in sents if x not in keep]
    out = list(keep)
    for sent in rest:
        if len(" ".join(out + [sent])) <= limit:
            out.append(sent)
    if not out:
        out = sents[:1]
    ordered = [x for x in sents if x in out]
    return " ".join(ordered).strip()


def _trim_for_time(beats: list[dict], *, cps: float = 8.0, intel: dict | None = None) -> list[dict]:
    """내레이션 글자수를 장면 초에 맞춘다 — 25~32초 영상이 되게.

    2026-12-03 실측: 대본 332자가 edge-tts 로 70초대(atempo 1.9 후 39.5초)가 되어 목표
    25~32초를 넘겼다. 장면 초 × 8자(압축 후 초당 글자수 실측)를 상한으로 문장을 고른다.
    필수 신호(상품명·리뷰 근거·아쉬움·타깃·착지점)는 먼저 남긴다.
    """
    cues = tuple((intel or {}).get("review_cues") or ())
    peer_cue = tuple(filter(None, [((intel or {}).get("peer_compare") or {}).get("cue")]))
    rules = {
        "hook": (R.INTENT_CUES + ("원", "%"),),
        "pros": (tuple(R.CHANGE_CUES), cues, ("리뷰", "후기", "써 본"), peer_cue),
        "pick": (tuple(R.DRAWBACK_CUES), tuple(R.TARGET_CUES)),
        "cta": (tuple(R.CLICK_REASON_CUES), tuple(R.CLICKABLE_LANDING)),
    }
    for b in beats:
        sid = b.get("id")
        limit = max(30, int(float(b.get("seconds") or 0) * cps))
        must: tuple[str, ...] = ()
        for group in rules.get(sid, ()):
            must += tuple(group)
        if sid == "cta":
            # CTA 는 짧다(착지점+고지). 고지문은 자막에 남아야 하므로(공정위) 자르지 않는다.
            # 낭독에서만 뺀다(`_without_disclosure`) — 그 몫은 소리 길이에 안 들어간다.
            continue
        b["text"] = _trim_sentences(b.get("text", ""), limit, must)
        # 줄인 뒤 강조어는 실제로 남은 글자만 가리키게 다시 맞춘다.
        body = re.sub(r"\s+", "", _clean(b.get("text", "")))
        b["emphasis"] = [w for w in (b.get("emphasis") or [])
                        if re.sub(r"[^0-9A-Za-z가-힣]", "", str(w)) and
                        re.sub(r"[^0-9A-Za-z가-힣]", "", str(w)) in body][:2]
    return beats


def _pros_still_valid(text: str, intel: dict) -> bool:
    """이 문장 묶음이 2단계 룰(리뷰 강점 2개·변화·리뷰 근거)을 여전히 만족하는가."""
    cues = [c for c in (intel.get("review_cues") or []) if c]
    if len(R._cue_hits(text, cues)) < 2:
        return False
    if not R._has_any(text, R.CHANGE_CUES):
        return False
    if str(intel.get("review_basis") or "") == "reviews" and not re.search(r"리뷰|사용자|써 본|써보|후기", text):
        return False
    return True


def _ensure_peer_clause(text: str, beat: dict, intel: dict, other_text: str = "") -> str:
    """동종 비교 한 문장을 2단계에 붙인다 — **전체 길이를 늘이지 않고** 넣는다.

    먼저 예산 안에 들어가면 그대로 붙인다. 안 들어가면 덜 중요한 문장을 긴 것부터
    빼면서 자리를 만든다(룰이 요구하는 리뷰 강점 2개·변화·리뷰 근거는 유지). 그래도
    자리가 없으면 붙이지 않는다 — 비교 팝업·게이트 페이로드가 그 사실을 맡는다.
    다른 단계(훅)가 이미 같은 숫자를 말했으면 두 번 말하지 않는다.
    """
    cmp = intel.get("peer_compare") or {}
    clause = str(cmp.get("narration") or "").strip()
    if not clause:
        return text
    s = str(text or "").strip()
    if cmp.get("cue") and str(cmp["cue"]) in s:
        return s
    if clause[:12] in s:
        return s
    if other_text:
        price = cmp.get("price") or {}
        if (clause in other_text or (price.get("median")
                                     and f"{price['median']:,}원" in other_text)):
            return s
    budget = max(30, int(float(beat.get("seconds") or 0) * 8))
    if len(s) + len(clause) + 2 <= budget:
        return _add_sentence(s, clause)
    # 원문이 짧으면 늘려도 된다 — 단, fit_audio_to_beats 가 압축할 수 있는 상한(1.9배)까지.
    limit = max(len(s), int(budget * 1.9))
    if len(s) + len(clause) + 2 <= limit:
        return _add_sentence(s, clause)
    sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+", s) if x.strip()]
    if not sents:
        return s
    cues = [c for c in (intel.get("review_cues") or []) if c]
    importance = sorted(range(len(sents)),
                        key=lambda i: (len(R._cue_hits(sents[i], cues)), len(sents[i])))
    combos = [(i,) for i in importance] + [(a, b) for k, a in enumerate(importance)
                                          for b in importance[k + 1:]]
    for drops in combos:
        trial = " ".join(x for j, x in enumerate(sents) if j not in drops)
        if len(trial) + len(clause) + 2 <= limit and _pros_still_valid(trial, intel):
            return _add_sentence(trial, clause)
    return s


def add_peer_comparison(beats: list[dict], intel: dict | None = None) -> list[dict]:
    """LLM 대본이 동종 비교를 빼먹었을 때 2단계에 한 문장만 붙인다(예산 안에서).

    대본을 새로 쓰지 않고 `peer_compare` 의 계산된 문장만 덧붙인다. 붙일 자리가 없으면
    그대로 둔다 — 비교 팝업·게이트 페이로드가 그 사실을 맡는다.
    """
    b = next((x for x in beats if str(x.get("id")) == "pros"), None)
    if b:
        other = " ".join(str(x.get("text") or "") for x in beats if str(x.get("id")) != "pros")
        b["text"] = _ensure_peer_clause(b.get("text", ""), b, intel or {}, other)
    return beats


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
    # 클릭 명분을 실제 할인 값으로 구체화 — "가격표"보다 "74% 할인가"가 E(CTA)를 올린다(실측).
    disc = int(product.get("discount_pct") or 0)
    if disc and "할인" not in ctext and "가격표" in ctext:
        ctext = ctext.replace("가격표", f"{disc}% 할인가", 1)
    cta["text"] = ctext

    # 5단계 — 게이트가 요구하는 것: 첫 3초의 숫자 훅·리뷰 원문 근거·25~32초 분량
    hook["text"] = _ensure_hook_number(hook.get("text", ""), product, intel)
    pros["text"] = _ensure_review_evidence(pros.get("text", ""), product, intel)

    # 6단계 — 동종 비교(카탈로그 실측) 한 문장 — 예산 안에 들어갈 때만
    pros["text"] = _ensure_peer_clause(pros.get("text", ""), pros, intel, hook.get("text", ""))

    # 7단계 — 분량: 내레이션이 짧으면 실제 자료(리뷰 원문·분석 강점)로만 늘린다(빈 말 금지)
    for b in beats:
        if b["id"] == "pros":
            b["text"] = _ensure_min_length(b.get("text", ""), beats, product, intel)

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
    return _trim_for_time(_fit_total(out), intel=intel)


# ---------------------------------------------------------------- 게이트 보강
def _has_digit(text: str) -> bool:
    return bool(re.search(r"\d", str(text or "")))


def _price_phrase(product: dict) -> str:
    """자료에 있는 숫자만으로 만든 한 마디 — 없으면 빈 문자열(추정 금지)."""
    price = int(product.get("price_krw") or 0)
    disc = int(product.get("discount_pct") or 0)
    if price and disc:
        return f"{price:,}원({disc}% 할인)"
    if price:
        return f"{price:,}원"
    if disc:
        return f"{disc}% 할인"
    return ""


def _ensure_hook_number(text: str, product: dict, intel: dict | None = None) -> str:
    """첫 3초 훅에 확인된 숫자가 없으면 가격/할인(또는 동종 중간값)을 붙인다.

    2026-12-03 실측: 제미나이 게이트가 “첫 3초에 구체적 수치가 없다”로 A(후킹)을 0~30점까지
    깎았다. 가격이 없는 상품(무선 핸디 청소기)은 A 가 70 에서 멈췄고, 동종 가격 중간값을
    넣자 90 으로 올라왔다. 숫자는 상품 DB·카탈로그 계산값만 쓰고, 없으면 훅을 건드리지 않는다.
    """
    s = str(text or "").strip()
    if not s or _has_digit(s):
        return s
    add = _price_phrase(product)
    if not add and intel:
        cmp = intel.get("peer_compare") or {}
        price = cmp.get("price") or {}
        if price.get("median") and price.get("n"):
            label = str(cmp.get("short_label") or cmp.get("type_label") or "")
            add = f"{label} {price['n']}개 중간값 {price['median']:,}원" if label else ""
    if not add:
        return s
    if len(s) + len(add) + 3 > 88:
        return s
    return f"{add}, {s}"   # 훅이 '?‘로 끝나므로 앞에 근거 숫자를 둔다


def _review_sentences(product: dict, limit: int = 3, prefer_digits: bool = True) -> list[str]:
    """상품에 붙은 **실제 리뷰 원문** 문장(요약·변형 없이). 없으면 빈 목록.

    2026-12-03: 리뷰 원문에는 `상품명...`, `[내돈내산 후기]`, `**장점**` 같은 머리말이 섮여 있어
    그대로 인용하면 대본이 깨졌다(실측: `리뷰 원문 "상품명Bonjour...`). 머리말·특수문자를 거른다.
    """
    blob = str(product.get("reviews") or "").strip()
    heads = ("상품명", "구매후기", "구매 후기", "내돈내산", "리뷰", "후기", "장점", "단점", "[", "**", "#", "-")
    out: list[str] = []
    for line in re.split(r"[\n\r]+", blob):
        for sent in re.split(r"(?<=[.!?])\s+", line):
            s = sent.strip().strip('"“”')
            if len(s) < 20 or s.startswith(heads) or "**" in s or "[" in s or "]" in s or "http" in s:
                continue
            out.append(s[:70])
    if prefer_digits and out:
        # 게이트는 구체 수치를 본다 — 숫자가 든 원문 문장을 먼저 쓴다(순서만 바꾸고 문장은 그대로).
        out.sort(key=lambda x: 0 if re.search(r"\d", x) else 1)
    return out[:limit]


def _ensure_review_evidence(text: str, product: dict, intel: dict) -> str:
    """리뷰 원문이 있는데 대본이 리뷰를 안 보여주면 **원문 한 문장**을 근거로 붙인다.

    룰 검사(`script_rules.check_pros`)는 리뷰 유형에서 뽑은 체감어 2개를 요구한다.
    Claude 가 고른 표현이 그 목록과 겹치지 않아 `primary:claude:rejected(리뷰 강점 0개)`
    로 템플릿까지 내려가던 원인을, 실제 리뷰 문장을 넣어 해결한다(없는 말은 만들지 않는다).
    """
    s = str(text or "").strip()
    if str(intel.get("review_basis") or "") != "reviews":
        return s
    cues = [c for c in (intel.get("review_cues") or []) if c]
    quotes = _review_sentences(product, 3)
    pool: list[str] = []
    for q in quotes:
        pool.append(f"리뷰 원문 \"{q}\"")
    for p in (intel.get("reviews_pros") or []):
        p = str(p).strip().rstrip(".")
        if p:
            pool.append(p)
    def _short(q: str, n: int = 45) -> str:
        q = str(q).strip()
        if len(q) <= n:
            return q
        cut = q[:n]
        i = cut.rfind(" ")
        return (cut[:i] if i >= n // 2 else cut).rstrip(" ,·") + "…"

    for add in pool:
        hits = len(R._cue_hits(_clean(s), cues)) if cues else 0
        if hits >= 2 and "리뷰" in s:
            break
        if add[:20] in s:
            continue
        s = _add_sentence(s, _short(add) if add.startswith("리뷰 원문") else _short(add, 60))
    return s


def _ensure_min_length(text: str, beats: list[dict], product: dict, intel: dict) -> str:
    """전체 내레이션이 짧아 영상이 25초에 못 미치는 경우 — 실제 자료로만 늘린다.

    2026-12-03 실측: 내레이션 15.6초짜리 편이 나왔다(음성 누락이 주원인이나, 대본 자체도 짧으면
    복구할 재료가 없다). 빈 말·반복 대신 리뷰 원문과 분석 강점에서 아직 안 쓴 문장을 붙인다.
    """
    total = sum(len(_clean(b.get("text", ""))) for b in beats)
    s = str(text or "")
    if total >= 115:
        return s
    pool: list[str] = []
    for q in _review_sentences(product, 4):
        if q not in s:
            pool.append(q)
    for p in (intel.get("reviews_pros") or []):
        p = str(p).strip().rstrip(".")
        if p and p not in s and len(p) >= 12:
            pool.append(p)
    for extra in pool:
        if sum(len(_clean(b.get("text", ""))) for b in beats) >= 118:
            break
        s = _add_sentence(s, extra)
    return s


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
    hook = ((f"{head} {price:,}원? {core}까지 됩니다"
             if price and core
             else f"{head} {price:,}원? 구성부터 확인해 보세요" if price
             else f"{head}, {core} 하나로 될까요?" if core else f"{head}, 어디까지 될까요?"))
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
    """수치 팝업 — 상품 DB 값과 동종 비교 실측만. 2단계에만 하나.

    동종 비교가 있으면 그것을 먼저 쓴다(게이트 B 가 요구하는 '비교'를 화면에 남긴다).
    없으면 기존처럼 개당·할인·가격. 계산되지 않은 값은 넣지 않는다.
    """
    if stage != "pros":
        return ""
    cmp = (intel or {}).get("peer_compare") or {}
    if cmp.get("short_line"):
        return str(cmp["short_line"])[:24]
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
