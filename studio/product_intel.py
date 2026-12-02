"""상품 하나의 리뷰 분석 — 수십 가지 유형 택소노미 → 대본·헤드라인·자막 재료.

무엇을 하는가
-------------
상품명·카테고리·가격·수집 키워드·판매 포인트(+리뷰 원문이 있으면 그것)로

  ① 검색의도(왜 검색하는가)          ② 리뷰 유형 택소노미 태깅(34종)
  ③ 강점·변화·타깃·솔직한 아쉬움      ④ 업로드 태그
  ⑤ 단계별 헤드라인·자막 강조어·수치 팝업 문구

을 만든다. 3층 엔진(Claude → 제미나이 → 플래시)에 JSON 으로 요청하고, 실패하면
규칙 기반으로 내려간다. 어느 경로로 만들었는지 `source` 에 남긴다(지어내지 않는다).

정직 표기
---------
리뷰 원문을 실제로 받은 경우에만 `review_basis="reviews"` 이고, 그때만 대본이
"리뷰에서"라고 말할 수 있다. 원문이 없으면 `review_basis="info"` — 상품 정보에서
확인되는 사실만 쓰고, 리뷰 개수·별점·인용문은 만들지 않는다.

    python3 -m studio.product_intel <상품ID>
    python3 -m studio.product_intel --taxonomy          # 34종 유형표
"""
from __future__ import annotations

import json
import re
from pathlib import Path

TAXONOMY_VERSION = "review_taxonomy@1"

# ---------------------------------------------------------------- 리뷰 유형 34종
#: id · 한국어 유형명 · 축(pros=강점, change=쓰고 나서 변화, target=추천 대상,
#: drawback=솔직한 아쉬움) · 리뷰에서 이 유형을 알아보는 말(부분 문자열)
#: · 규칙 폴백에서 쓸 한 줄(수치·후기 인용 없이, 단정하지 않는 표현)
REVIEW_TYPES: tuple[dict, ...] = (
    dict(id="value", label="가성비·용량체감", axis="pros",
         cues=("가성비", "가격", "할인", "개당", "저렴", "싸게", "이 가격"),
         tip="가격 대비 구성이 알찬 편입니다"),
    dict(id="bulk", label="대용량·쟁여두기", axis="pros",
         cues=("대용량", "쟁여", "넉넉", "많이", "오래 쓸", "묶음"),
         tip="넉넉해서 오래 두고 쓰는 구성입니다"),
    dict(id="repurchase", label="재구매·정착", axis="pros",
         cues=("재구매", "또 샀", "다시 살", "정착", "단골", "계속 쓰"),
         tip="재구매로 이어지는 편입니다"),
    dict(id="switch", label="기존불만 갈아탐", axis="change",
         cues=("바꿨", "갈아탔", "기존", "원래 쓰던", "대체", "넘어와"),
         tip="전에 쓰던 것과 비교해 옮겨오는 쪽"),
    dict(id="time", label="시간·노동절약", axis="change",
         cues=("시간", "빨리", "한 번에", "간편", "손이 덜", "귀찮", "절약"),
         tip="손이 덜 가서 일이 빨라지는 편입니다"),
    dict(id="single", label="자취·1인가구", axis="target",
         cues=("자취", "1인", "혼자", "원룸", "싱글"),
         tip="혼자 살아서 양 조절이 필요한 사람"),
    dict(id="family", label="가족·육아", axis="target",
         cues=("가족", "육아", "아이", "애기", "아기", "신랑", "남편", "와이프"),
         tip="아이·가족과 함께 쓰는 집"),
    dict(id="pet", label="반려동물", axis="target",
         cues=("강아지", "고양이", "반려", "댕댕", "냥"),
         tip="반려동물과 사는 집"),
    dict(id="sensitive", label="민감성·자극없음", axis="pros",
         cues=("민감", "자극", "순하", "따갑", "트러블", "예민"),
         tip="자극이 적고 순한 편입니다"),
    dict(id="portable", label="휴대·여행", axis="target",
         cues=("휴대", "여행", "가방", "들고", "파우치", "출장"),
         tip="들고 다니며 쓰는 사람"),
    dict(id="storage", label="수납·공간절약", axis="pros",
         cues=("수납", "공간", "자리", "부피", "접어", "슬림"),
         tip="자리를 적게 차지하는 구성입니다"),
    dict(id="noise", label="소음·진동", axis="drawback",
         cues=("소음", "소리", "시끄", "진동", "울림"),
         tip="아쉬운 점은 소리가 조금 난다는 것입니다"),
    dict(id="residue", label="냄새·잔여물", axis="drawback",
         cues=("냄새", "잔여", "찌꺼기", "얼룩", "끈적", "미끌"),
         tip="아쉬운 점은 헹굼·잔여물을 한 번 확인해야 한다는 것입니다"),
    dict(id="build", label="마감·내구성", axis="pros",
         cues=("마감", "튼튼", "단단", "내구", "깔끔", "고급"),
         tip="마감이 단단한 편입니다"),
    dict(id="clean", label="세척·관리편의", axis="pros",
         cues=("세척", "씻", "관리", "분리", "닦", "설거지"),
         tip="씻고 관리하기 간단한 편입니다"),
    dict(id="gift", label="선물·포장", axis="target",
         cues=("선물", "포장", "답례", "생일", "집들이"),
         tip="선물로 들고 가기 좋은 구성"),
    dict(id="season", label="계절·날씨대응", axis="target",
         cues=("여름", "겨울", "환절기", "자외선", "건조", "장마", "더위", "추위"),
         tip="계절이 바뀔 때 필요한 사람"),
    dict(id="beginner", label="초보·입문자", axis="target",
         cues=("초보", "입문", "처음", "어려", "쉬운", "따라"),
         tip="처음 시작하는 사람"),
    dict(id="design", label="디자인·인테리어", axis="pros",
         cues=("디자인", "예쁘", "이쁘", "색감", "인테리어", "깔끔한 디자인"),
         tip="눈에 보이는 디자인이 무난한 편입니다"),
    dict(id="safety", label="안전·인증", axis="pros",
         cues=("인증", "안전", "kc", "KC", "무독", "식약처", "허가"),
         tip="안전 인증을 확인한 제품입니다"),
    dict(id="power", label="전력·발열", axis="drawback",
         cues=("발열", "전력", "와트", "충전 속도", "뜨거", "소모"),
         tip="아쉬운 점은 충전·발열 조건을 확인해야 한다는 것입니다"),
    dict(id="compat", label="호환성·범용", axis="pros",
         cues=("호환", "겸용", "범용", "모두", "어디든", "기종"),
         tip="여러 기기와 두루 맞는 편입니다"),
    dict(id="delivery", label="배송·신선도", axis="drawback",
         cues=("배송", "도착", "신선", "파손", "유통기한", "박스"),
         tip="아쉬운 점은 배송 상태를 한 번 확인해야 한다는 것입니다"),
    dict(id="as", label="AS·교환만족", axis="pros",
         cues=("as", "AS", "교환", "환불", "문의", "응대"),
         tip="문의·교환 대응은 무난한 편입니다"),
    dict(id="absorb", label="흡수·발림·사용감", axis="pros",
         cues=("발림", "발리", "흡수", "촉촉", "가볍", "밀착", "번들", "끈적"),
         tip="발림이 가볍게 느껴집니다"),
    dict(id="scent", label="향·호불호", axis="drawback",
         cues=("향", "냄새", "프래", "은은", "인공"),
         tip="아쉬운 점은 향의 호불호가 갈린다는 것입니다"),
    dict(id="size", label="크기·부피", axis="drawback",
         cues=("크기", "부피", "너무 커", "작아", "사이즈"),
         tip="아쉬운 점은 크기를 상세 실측으로 확인해야 한다는 것입니다"),
    dict(id="weight", label="무게·휴대부담", axis="drawback",
         cues=("무게", "무겁", "가볍", "휴대 부담"),
         tip="아쉬운 점은 무게를 미리 확인해야 한다는 것입니다"),
    dict(id="install", label="설치·첫사용 난이도", axis="drawback",
         cues=("설치", "조립", "처음", "어려", "설명서"),
         tip="아쉬운 점은 첫 설치에 설명서가 필요하다는 것입니다"),
    dict(id="durability", label="오래 씀·수명", axis="pros",
         cues=("오래", "수명", "몇 년", "아직", "그대로"),
         tip="오래 쓰는 편입니다"),
    dict(id="result", label="효과·결과 체감", axis="change",
         cues=("효과", "달라", "좋아졌", "개선", "결과", "차이"),
         tip="쓰고 나서 확인하는 게 달라집니다"),
    dict(id="hygiene", label="위생·청결", axis="pros",
         cues=("위생", "청결", "살균", "건조", "곰팡"),
         tip="위생 관리가 쉬운 편입니다"),
    dict(id="eco", label="환경·무첨가", axis="pros",
         cues=("무첨가", "친환경", "비건", "무향", "저자극", "재활용"),
         tip="성분·소재를 확인하고 고르는 제품입니다"),
    dict(id="complain", label="응대·불편 접수", axis="drawback",
         cues=("불편", "아쉬", "별로", "실망", "환불", "문제"),
         tip="아쉬운 점은 불편을 말한 쪽도 있다는 것입니다"),
)

TYPES_BY_ID = {t["id"]: t for t in REVIEW_TYPES}
AXES = ("pros", "change", "target", "drawback")

#: change 축 유형 → "쓰기 전 → 쓰고 나서" 한 문장(수치 없이)
CHANGE_PHRASE: dict[str, str] = {
    "switch": "전에 쓰던 것과 바꾸고 나서 손이 먼저 갑니다",
    "time": "쓰기 전엔 미뤘는데, 이제는 한 번에 끝냅니다",
    "result": "쓰고 나서 확인하는 게 달라집니다",
    "repurchase": "한 번 쓰고 나서 다시 찾게 됩니다",
}

#: target 축 유형 → 사람을 콕 집는 말(그대로 '이런 사람은 무조건' 문장에 들어간다)
TARGET_PHRASE: dict[str, str] = {
    "single": "혼자 사는 1인가구", "family": "아이와 함께 사는 집",
    "pet": "반려동물과 사는 집", "portable": "가방에 넣고 다니는 사람",
    "gift": "선물을 준비하는 사람", "season": "환절기마다 새로 사는 사람",
    "beginner": "처음 사는 사람", "eco": "성분을 확인하고 고르는 사람",
}

#: 카테고리 → 먼저 볼 유형(규칙 폴백의 출발점)
CATEGORY_HINTS: dict[str, tuple[str, ...]] = {
    "뷰티": ("absorb", "sensitive", "season", "value", "size"),
    "패션": ("design", "size", "build", "value", "portable"),
    "생활": ("value", "clean", "bulk", "residue", "time"),
    "주방": ("clean", "time", "storage", "value", "noise"),
    "가전": ("power", "noise", "install", "build", "as"),
    "디지털": ("compat", "power", "build", "portable", "as"),
    "식품": ("delivery", "value", "gift", "season", "hygiene"),
    "건강": ("result", "safety", "sensitive", "value", "eco"),
    "스포츠": ("build", "weight", "portable", "result"),
    "반려": ("pet", "hygiene", "eco", "value"),
    "출산": ("sensitive", "safety", "family", "eco"),
}

#: 이름·키워드에 이 말이 있으면 그 유형을 강하게 본다
NAME_HINTS: tuple[tuple[str, str], ...] = (
    ("선크림", "season"), ("선스틱", "portable"), ("세제", "clean"),
    ("섬유유연제", "scent"), ("청소기", "noise"), ("에어프라이어", "time"),
    ("보조배터리", "power"), ("캡슐", "bulk"), ("마스크", "sensitive"),
    ("샴푸", "scent"), ("치약", "hygiene"), ("수납", "storage"),
    ("정리", "storage"), ("텀블러", "portable"), ("도시락", "portable"),
    ("커튼", "design"), ("매트", "clean"), ("필터", "hygiene"),
)

STOP = {"그리고", "무료", "정품", "특가", "할인", "세트", "개입", "1개", "2개", "3개"}
BANNED_CLAIMS = ("최고", "1위", "완벽", "무조건 최고", "100%")

PROMPT = """너는 한국 쿠팡 쇼핑 쇼츠의 리뷰 분석가다. 아래 상품 하나를 **리뷰 유형 택소노미**로 분석한다.

상품: {name}
카테고리: {category} / 가격: {price}원 / 할인: {discount} / 수집 키워드: {keyword}
판매 포인트: {selling}
리뷰 원문/요약(없으면 '없음'): {review}

[리뷰 유형 택소노미 — id: 유형명(축)]
{taxonomy}

규칙
- 상품 정보에 없는 수치·효능·후기를 만들지 않는다. **리뷰 개수·별점·인용문은 절대 만들지 않는다.**
- 리뷰 원문이 주어지지 않았으면 "리뷰에서"라는 표현을 쓰지 말고, 상품 정보에서 확인되는 사실만 쓴다.
  그때 review_basis 는 "info" 다. 리뷰 원문을 실제로 받았을 때만 "reviews".
- review_types: 위 택소노미 id 중 이 상품에서 두드러지는 것 5~8개. 축(pros/change/target/drawback)을
  고르게 포함한다. evidence 에는 근거가 된 표현(리뷰 원문 또는 상품 정보의 말)을 30자 이내로 적는다.
- reviews_pros: 축이 pros 인 유형의 실제 체감 언어 2~3문장(각 40자 이내).
- before_after_effect: change 축 유형의 "쓰기 전 → 쓰고 나서" 한 문장(50자 이내).
- target_who: target 축 유형을 "이런 사람"으로 콕 집은 한 문장(40자 이내).
- drawback: drawback 축 유형의 솔직한 아쉬움 한 문장(40자 이내). 치명적이지 않은 것.
- review_keywords: 자막에서 강조할 체감어 5~8개(2~8자, 예: 발림성, 개당가격, 재구매).
- headline: 단계별 화면 헤드라인. hook(14자 이내, 상품명·핵심 용도) / pros(12자 이내, 리뷰 강점) /
  pick(12자 이내, 추천 대상) / cta(12자 이내, 링크 안내).
- hook_line: 첫 1초에 말할 문장(35자 이내). 상품명·핵심 용도·검색의도가 바로 보이게.
- 금지: '최고', '1위', '완벽', 의학적 효능 단정, 구매 명령.
- 맞춤법·띄어쓰기·단위 표기(11,700원·30ml)를 지킨다. 말하듯 자연스러운 구어체.

출력(JSON만):
{{"review_basis":"reviews|info",
 "search_intent":"이 상품을 검색하는 사람의 상황 한 문장",
 "why_search":["검색 이유 2~3개"],
 "review_types":[{{"id":"택소노미 id","axis":"pros|change|target|drawback","evidence":"근거 표현"}}],
 "reviews_pros":["...","..."],
 "before_after_effect":"...",
 "target_who":"...",
 "drawback":"...",
 "review_keywords":["..."],
 "headline":{{"hook":"...","pros":"...","pick":"...","cta":"..."}},
 "hook_line":"...",
 "tags":["검색 태그 8~10개"]}}"""


def taxonomy_table() -> str:
    return "\n".join(f"- {t['id']}: {t['label']}({t['axis']})" for t in REVIEW_TYPES)


# ---------------------------------------------------------------- 유틸
def _short(text: str, limit: int) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _tokens(text: str, limit: int = 8) -> list[str]:
    words = re.split(r"[\s,·/\(\)\[\]]+", str(text or ""))
    out: list[str] = []
    for w in words:
        w = re.sub(r"[^0-9A-Za-z가-힣+]", "", w)
        if len(w) < 2 or w in STOP or w.isdigit():
            continue
        if w not in out:
            out.append(w)
        if len(out) >= limit:
            break
    return out


def _fit(text: str, limit: int) -> str:
    """LLM 문장을 길이에 맞춘다(문장이 잘리면 마지막 어절을 버린다)."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    cut = s[:limit]
    if " " in cut:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,·-") + "…"


def with_이라면(word: str) -> str:
    """받침 유무에 맞춰 '이라면/라면'을 붙인다 — '1인가구라면', '사람이라면'."""
    w = str(word or "").strip()
    if not w:
        return w
    last = w[-1]
    if "가" <= last <= "힣":
        code = ord(last) - 0xAC00
        has_final = bool(code % 28)
        return w + ("이라면" if has_final else "라면")
    return w + "이라면"


def sanitize_claim(text: str) -> str:
    """금지 표현을 지운다 — 값을 새로 만들지 않고 지우기만 한다."""
    s = str(text or "")
    for bad in BANNED_CLAIMS:
        s = s.replace(bad, "")
    s = re.sub(r"\s{2,}", " ", s).strip(" ,.")
    return s


# ---------------------------------------------------------------- 분류
def classify(text: str) -> list[dict]:
    """글 안에서 드러난 리뷰 유형을 세어 가중치 순으로 돌려준다(결정적)."""
    blob = str(text or "")
    rows: list[dict] = []
    for t in REVIEW_TYPES:
        hits = [c for c in t["cues"] if c and c in blob]
        if not hits:
            continue
        rows.append(dict(id=t["id"], label=t["label"], axis=t["axis"],
                         hits=len(hits), weight=round(min(1.0, len(hits) / 3), 2),
                         evidence=hits[0]))
    rows.sort(key=lambda r: (-r["weight"], -r["hits"], r["id"]))
    return rows


def infer_types(product: dict) -> list[dict]:
    """상품 메타데이터만으로 유형 후보를 만든다(리뷰 원문이 없을 때의 근거)."""
    blob = " ".join(str(product.get(k) or "") for k in
                    ("name", "keyword", "selling_point", "category_name", "category", "model"))
    cat = str(product.get("category_name") or product.get("category") or "")
    rows = classify(blob)
    by_id = {r["id"]: r for r in rows}
    for c in CATEGORY_HINTS.get(cat, ()):
        by_id.setdefault(c, dict(id=c, label=TYPES_BY_ID[c]["label"], axis=TYPES_BY_ID[c]["axis"],
                                 hits=0, weight=0.3, evidence="카테고리"))
    for word, tid in NAME_HINTS:
        if word in blob and tid not in by_id:
            by_id[tid] = dict(id=tid, label=TYPES_BY_ID[tid]["label"], axis=TYPES_BY_ID[tid]["axis"],
                              hits=0, weight=0.45, evidence=word)
    # 축이 비지 않도록 기본값을 채운다
    for tid, w in (("value", 0.25), ("repurchase", 0.2), ("single", 0.2), ("delivery", 0.15)):
        by_id.setdefault(tid, dict(id=tid, label=TYPES_BY_ID[tid]["label"],
                                   axis=TYPES_BY_ID[tid]["axis"], hits=0, weight=w,
                                   evidence="기본"))
    rows = list(by_id.values())
    rows.sort(key=lambda r: (-r["weight"], r["id"]))
    return rows


def select_types(rows: list[dict], *, per_axis: dict[str, int] | None = None,
                 limit: int = 8) -> list[dict]:
    """축별로 고르게 뽑는다 — 대본 4단계가 모두 재료를 갖도록."""
    per_axis = per_axis or {"pros": 3, "change": 1, "target": 2, "drawback": 1}
    out: list[dict] = []
    # 축이 비면 대표 유형을 채운다 — 4단 대본이 재료 없이 비지 않게
    axis_default = {"pros": "repurchase", "change": "result", "target": "beginner", "drawback": "delivery"}
    for axis, n in per_axis.items():
        picked = [r for r in rows if r.get("axis") == axis][:n]
        if not picked and axis in axis_default:
            tid = axis_default[axis]
            picked = [dict(TYPES_BY_ID[tid], hits=0, weight=0.1, evidence="기본")]
        out.extend(picked)
    for r in rows:
        if len(out) >= limit:
            break
        if r["id"] not in {x["id"] for x in out}:
            out.append(r)
    return out[:limit]


# ---------------------------------------------------------------- 규칙 폴백
def _core_use(product: dict) -> str:
    """핵심 용도 한 마디 — 1초 안에 '무엇에 쓰는 물건'인지 보이게."""
    cat = str(product.get("category_name") or product.get("category") or "생활용품")
    keyword = str(product.get("keyword") or "").strip()
    selling = str(product.get("selling_point") or "")
    if selling and len(selling) <= 20 and not selling.endswith("% 할인"):
        return selling
    uses = {
        "뷰티": "매일 바르는 기본템", "생활": "집안일 하나 줄이는 템",
        "주방": "주방일을 줄이는 템", "가전": "집에서 매일 쓰는 가전",
        "디지털": "들고 다니는 디지털", "식품": "한 끼 채우는 먹거리",
        "패션": "매일 입는 기본템", "건강": "매일 챙기는 건강템",
    }
    base = uses.get(cat, f"{cat} 기본템" if cat else "생활 기본템")
    return base


def product_head(name: str, product: dict | None = None) -> str:
    """화면·입말에 쓰는 짧은 제품명 — 브랜드 첫 낱말 + 카테고리 낱말('AHC 선크림')."""
    product = product or {}
    keyword = str(product.get("keyword") or "").strip()
    first = re.split(r"[\s,]+", str(name or "").strip())[0]
    if keyword and keyword in str(name or ""):
        return _short(f"{first} {keyword}", 16)
    base = re.split(r"[,，]", str(name or ""))[0].strip()
    return _short(base, 16)


def rule_plan(product: dict) -> dict:
    """리뷰 원문도 LLM도 없을 때 — 상품 정보만으로 4단 재료를 만든다."""
    name = str(product.get("name") or "")
    category = str(product.get("category_name") or product.get("category") or "")
    keyword = str(product.get("keyword") or "")
    price = int(product.get("price_krw") or product.get("price") or 0)
    disc = int(product.get("discount_pct") or 0)
    head = re.split(r"[,，]", name)[0].strip() or name
    core = _core_use(product)
    rows = select_types(infer_types(product))

    def of(axis: str, n: int = 1) -> list[dict]:
        return [r for r in rows if r["axis"] == axis][:n]

    pros = of("pros", 3)
    change = of("change", 1) or [TYPES_BY_ID["repurchase"]]
    target = of("target", 2)
    bad = (of("drawback", 1) or [TYPES_BY_ID["delivery"]])[0]

    reviews_pros = [TYPES_BY_ID[r["id"]]["tip"] for r in pros][:3]
    unit = price // 2 if "2개" in name or "2입" in name else 0
    if disc >= 20:
        reviews_pros.insert(0, f"정가 대비 {disc}% 할인이라 {price:,}원에 들어오는 구성")
    before_after = CHANGE_PHRASE.get(change[0]["id"],
                                     f"쓰고 나서 {TYPES_BY_ID[change[0]['id']]['label'].split('·')[0]} 쪽으로 봅니다")
    target_who = (TARGET_PHRASE.get(target[0]["id"], f"{target[0]['label'].split('·')[0]}가 필요한 사람")
                  if target else f"{category} 매일 쓰는 사람")
    drawback = TYPES_BY_ID[bad["id"]]["tip"]
    tags = _tokens(f"{keyword} {head} {category}", 6)
    for extra in (f"{category}추천" if category else "", "가성비", "후기", "리뷰"):
        if extra and extra not in tags:
            tags.append(extra)
    keywords = [r["label"].split("·")[0] for r in rows[:6]]
    short_head = product_head(name, product)
    headline = dict(
        hook=_short(f"{short_head} {price:,}원" if price else short_head, 16),
        pros=_short(TYPES_BY_ID[pros[0]["id"]]["label"].split("·")[0] if pros else "리뷰 강점", 12),
        pick="이런 사람은 무조건",
        cta="프로필 링크 1번",
    )
    hook_line = ((f"{short_head} {price:,}원. {core} 하나로 끝납니다" if price and core
                  else f"{short_head}. {core} 하나로 끝납니다" if core else short_head))
    out = dict(
        source="rule", review_basis="info", taxonomy=TAXONOMY_VERSION,
        search_intent=f"{keyword or category} 살 때 {_short(head, 20)} 구성을 비교하려는 사람",
        why_search=[f"{keyword or category} 비교", "가격 대비 구성 확인"],
        review_types=rows, reviews_pros=reviews_pros[:3], before_after_effect=before_after,
        target_who=target_who, drawback=drawback, review_keywords=keywords,
        headline=headline, hook_line=_short(hook_line, 35),
        hook_angle="이 가격이면 실패 없을까?", tags=tags[:10],
        core_use=core, product_head=short_head,
        basis_note="리뷰 원문 미수집 — 상품 정보 기준",
    )
    # 리뷰 원문이 실제로 있으면 규칙 경로에서도 basis 를 reviews 로 올린다(없으면 info 그대로).
    blob = str(product.get("reviews") or product.get("review_summary") or "").strip()
    if len(blob) >= 40:
        hits = classify(blob)
        if hits:
            seen = {r["id"] for r in rows}
            extra = [h for h in hits if h["id"] not in seen][:2]
            out["review_types"] = select_types(infer_types(product) + extra) if extra else rows
            quotes = [q.strip() for q in re.split(r"[.\n]", blob) if len(q.strip()) >= 12][:3]
            out["reviews_pros"] = [sanitize_claim(_fit(q, 44)) for q in quotes] + out["reviews_pros"][:1]
            out["reviews_pros"] = out["reviews_pros"][:3]
            out["review_basis"] = "reviews"
            out["basis_note"] = "리뷰 원문 사용(수집분) — 지어낸 인용 없음"
    out["review_keywords"] = review_keywords(out)
    out = attach_peer_compare(out, product)
    return out


# ---------------------------------------------------------------- 동종 비교
def attach_peer_compare(intel: dict, product: dict) -> dict:
    """동종 상품 비교(카탈로그 실측)를 분석 결과에 붙인다.

    대본 프롬프트·비교 팝업·게이트 페이로드가 같은 값을 쓰도록 **한 곳**에서 만든다.
    카탈로그에 같은 유형이 없거나 계산이 실패하면 빈 dict — 비교를 지어내지 않는다.
    """
    if not isinstance(intel, dict):
        return intel
    try:
        from . import peer_compare as PC

        intel["peer_compare"] = PC.build(product)
    except Exception:  # noqa: BLE001 — 비교 자료는 보강재, 없으면 대본은 그대로 간다
        intel.setdefault("peer_compare", {})
    return intel


# ---------------------------------------------------------------- LLM 경로
def _merge_types(llm_rows: list[dict], base_rows: list[dict], extra_text: str) -> list[dict]:
    by_id: dict[str, dict] = {}
    for r in llm_rows:
        tid = str(r.get("id") or "").strip()
        if tid not in TYPES_BY_ID:
            # id 대신 한국어 유형명을 준 경우 이름으로 찾는다
            label = str(r.get("label") or r.get("name") or "")
            tid = next((t["id"] for t in REVIEW_TYPES if label and label[:4] in t["label"]), "")
        if tid not in TYPES_BY_ID:
            continue
        t = TYPES_BY_ID[tid]
        by_id[tid] = dict(id=tid, label=t["label"], axis=t["axis"],
                          hits=1, weight=1.0, evidence=_fit(sanitize_claim(str(r.get("evidence") or "")), 30))
    for r in classify(extra_text):
        prev = by_id.get(r["id"])
        if not prev or prev.get("weight", 0) < r["weight"]:
            by_id[r["id"]] = r
    for r in base_rows:
        by_id.setdefault(r["id"], r)
    rows = list(by_id.values())
    rows.sort(key=lambda r: (-r["weight"], r["id"]))
    return select_types(rows)


def plan(product: dict, *, use_llm: bool = True) -> dict:
    base = rule_plan(product)
    base["review_cues"] = cue_words(base)
    if not use_llm:
        return base
    try:
        from . import pool as P
        from . import tiers

        review_blob = str(product.get("reviews") or product.get("review_summary")
                          or product.get("review_texts") or "").strip()
        prompt = PROMPT.format(
            name=str(product.get("name") or "")[:120],
            category=product.get("category_name") or product.get("category") or "",
            price=int(product.get("price_krw") or product.get("price") or 0),
            discount=(f"{product.get('discount_pct')}%" if product.get("discount_pct") else "기록 없음"),
            keyword=product.get("keyword") or "",
            selling=_short(str(product.get("selling_point") or ""), 200),
            review=(review_blob[:1200] if review_blob else "없음"),
            taxonomy=taxonomy_table())
        res = tiers.generate(prompt, max_tokens=4000, json_mode=True)
        if not res.get("ok"):
            return dict(base, source=f"{res.get('tier')}:{res.get('code')}")
        data = P.parse_json_block(res.get("text", "")) or {}
        if not data:
            return dict(base, source=f"{res.get('tier')}:{res.get('engine')}:unparsed")
        has_reviews = bool(review_blob)
        basis = "reviews" if (has_reviews and str(data.get("review_basis")) == "reviews") else "info"
        pros = [sanitize_claim(_fit(x, 44)) for x in (data.get("reviews_pros") or []) if str(x).strip()][:3]
        change = sanitize_claim(_fit(data.get("before_after_effect") or "", 56))
        target = sanitize_claim(_fit(data.get("target_who") or "", 44))
        bad = sanitize_claim(_fit(data.get("drawback") or "", 44))
        types = _merge_types(list(data.get("review_types") or []), base["review_types"],
                             " ".join(pros + [change, bad]))
        head = data.get("headline") or {}
        headline = {
            "hook": _fit(sanitize_claim(head.get("hook") or base["headline"]["hook"]), 16),
            "pros": _fit(sanitize_claim(head.get("pros") or base["headline"]["pros"]), 13),
            "pick": _fit(sanitize_claim(head.get("pick") or base["headline"]["pick"]), 13),
            "cta": _fit(sanitize_claim(head.get("cta") or "프로필 링크 1번"), 13),
        }
        merged_tags: list[str] = []
        for t in list(data.get("tags") or []) + base["tags"]:
            t = re.sub(r"[^0-9A-Za-z가-힣+]", "", str(t))
            if 1 < len(t) <= 14 and t not in merged_tags:
                merged_tags.append(t)
        kw: list[str] = []
        for w in list(data.get("review_keywords") or []) + base["review_keywords"]:
            w = sanitize_claim(str(w)).strip()
            if 1 < len(w) <= 10 and w not in kw:
                kw.append(w)
        out = dict(
            base,
            source=f"{res.get('tier')}:{res.get('engine')}", review_basis=basis,
            search_intent=_fit(data.get("search_intent") or base["search_intent"], 200),
            why_search=[_fit(sanitize_claim(x), 80) for x in (data.get("why_search") or [])][:4]
            or base["why_search"],
            review_types=types,
            reviews_pros=pros or base["reviews_pros"],
            before_after_effect=change or base["before_after_effect"],
            target_who=target or base["target_who"],
            drawback=bad or base["drawback"],
            review_keywords=kw[:8] or base["review_keywords"],
            headline=headline,
            hook_line=_fit(sanitize_claim(data.get("hook_line") or ""), 35) or base["hook_line"],
            hook_angle=_fit(sanitize_claim(data.get("hook_angle") or ""), 120) or base["hook_angle"],
            tags=merged_tags[:12] or base["tags"],
            basis_note=("리뷰 원문 반영" if basis == "reviews" else "리뷰 원문 미수집 — 상품 정보 기준"),
        )
        out["review_cues"] = cue_words(out)
        return out
    except Exception:  # noqa: BLE001 — 실패하면 규칙 기반(사실대로 source 에 남긴다)
        return base


# ---------------------------------------------------------------- 대본 재료
def review_keywords(intel: dict, limit: int = 6) -> list[str]:
    """자막·헤드라인에서 강조할 체감어 — 분석 문장에 실제로 등장하는 말을 먼저."""
    blob = " ".join([str(x) for x in (intel.get("reviews_pros") or [])]
                    + [str(intel.get("before_after_effect") or ""), str(intel.get("drawback") or ""),
                       str(intel.get("target_who") or "")])
    out: list[str] = []
    for w in (intel.get("review_keywords") or []):
        w = str(w).strip()
        if 1 < len(w) <= 6 and w in blob and w not in out:
            out.append(w)
    for r in (intel.get("review_types") or [])[:8]:
        t = TYPES_BY_ID.get(str(r.get("id") or ""))
        if not t:
            continue
        for c in t["cues"]:
            if 2 <= len(c) <= 6 and c in blob and c not in out:
                out.append(c)
    for r in (intel.get("review_types") or [])[:4]:
        base = str(r.get("label") or "").split("·")[0]
        if 1 < len(base) <= 8 and base not in out:
            out.append(base)
    return out[:limit]


def cue_words(intel: dict) -> list[str]:
    """룰 검사용 — 이 상품의 리뷰 유형에서 나온 체감어(라벨 조각 + cue)."""
    words: list[str] = []
    for r in (intel.get("review_types") or []):
        t = TYPES_BY_ID.get(str(r.get("id") or ""))
        if not t:
            continue
        for w in [t["label"].split("·")[0]] + [c for c in t["cues"] if len(c) >= 2]:
            if w not in words:
                words.append(w)
    for w in (intel.get("review_keywords") or []):
        if w not in words:
            words.append(w)
    return words


def stage_brief(intel: dict) -> dict:
    """4단계가 각각 무엇을 말해야 하는지의 재료 요약(프롬프트·검사 공용)."""
    return dict(
        hook=dict(product=intel.get("product_head", ""), use=intel.get("core_use", ""),
                  intent=intel.get("search_intent", ""), line=intel.get("hook_line", "")),
        pros=dict(pros=intel.get("reviews_pros") or [],
                  change=intel.get("before_after_effect", ""),
                  keywords=review_keywords(intel)),
        pick=dict(drawback=intel.get("drawback", ""), target=intel.get("target_who", "")),
        cta=dict(link="프로필 링크 1번"),
    )


def main(argv=None) -> int:
    import sys

    argv = list(argv if argv is not None else sys.argv[1:])
    if argv and argv[0] == "--taxonomy":
        print(taxonomy_table())
        print(f"\n{len(REVIEW_TYPES)}종")
        return 0
    from tools.autopilot_pipeline import DEFAULT_PRODUCTS  # noqa: E402

    pid = argv[0] if argv else ""
    db = json.loads(Path(DEFAULT_PRODUCTS).read_text(encoding="utf-8"))
    products = db.get("products") or []
    target = next((p for p in products if str(p.get("id")) == pid or str(p.get("product_id")) == pid), None)
    if not target:
        print(f"상품을 찾지 못했습니다: {pid}")
        return 2
    print(json.dumps(plan(target), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
