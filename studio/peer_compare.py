"""동종 상품 비교 — 카탈로그에 **실제로 있는 값만**으로 비교 근거를 만든다.

왜 필요한가 (2026-12-03 실측)
  워커 제미나이 게이트의 B(정보 가치)는 "구체 수치·비교"를 본다. 그런데 대본은 상품
  한 개의 값(가격·할인·리뷰 인용)만 말해서, 심사자가 "타사 제품과의 비교가 없다"로
  B 를 깎았다. 카탈로그에는 같은 종류의 상품이 수십 개씩 가격·용량과 함께 있으므로,
  그 안에서 **실제로 계산되는** 비교(가격 순위·중간값·용량 분포)를 만들 수 있다.

정직 규칙
  - 새 수치를 만들지 않는다. 모든 숫자는 카탈로그 행(products_1000 / products_live)과
    상품 자신의 값에서만 나온다.
  - 표본이 모자라면(가격 있는 동종 3개 미만) 그 항목은 비운다. 있는 척하지 않는다.
  - 같은 상품으로 보이는 행(이름 토큰 60% 이상 겹침)은 비교에서 **뺀다** — 자기 자신과
    비교하는 가짜 비교를 막는다. 뺀 행은 `excluded_self` 에 남긴다.
  - "최저가·1위" 같은 시장 전체 주장을 하지 않는다. 항상 "카탈로그 N개 중"으로 범위를
    밝힌다.

사용
    from studio import peer_compare as PC
    cmp = PC.build(product)                 # product: 카탈로그 한 행(dict)
    python3 -m studio.peer_compare 7869821820
"""
from __future__ import annotations

import json
import os
import re
import statistics
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PATH_1000 = Path(os.environ.get("PEER_PRODUCTS_1000") or (REPO / "data" / "products_1000.json"))
PATH_LIVE = Path(os.environ.get("PEER_PRODUCTS_LIVE") or (REPO / "data" / "products_live.json"))

#: 동종 판정 순서 — **구체적인 유형이 먼저**다(핸디 청소기가 무선청소기보다 먼저).
#: all_of: 이름에 모두 있어야 한다 / any_of: 하나 이상 / none_of: 하나도 없어야 한다.
TYPES: tuple[dict, ...] = (
    dict(id="vacuum_handy", label="핸디·미니 무선청소기", short="무선청소기",
         all_of=("청소기",), any_of=("핸디", "미니", "휴대"), none_of=("마사지", "욕실", "창문로봇")),
    dict(id="vacuum", label="무선청소기",
         all_of=("청소기",), any_of=("무선",), none_of=("마사지", "차량용", "핸디", "미니", "휴대")),
    dict(id="powerbank", label="보조배터리",
         all_of=(), any_of=("보조배터리", "파워뱅크", "power bank"), none_of=()),
    dict(id="humidifier", label="가습기", all_of=("가습기",), any_of=(), none_of=("제습",)),
    dict(id="kettle", label="전기포트", all_of=(), any_of=("전기포트", "무선포트"), none_of=()),
    dict(id="speaker", label="블루투스 스피커",
         all_of=("스피커",), any_of=("블루투스", "무선"), none_of=("차량",)),
    dict(id="mouse", label="무선마우스",
         all_of=("마우스",), any_of=("무선", "블루투스"), none_of=("패드",)),
    dict(id="airfryer", label="에어프라이어", all_of=("에어프라이어",), any_of=(), none_of=()),
    dict(id="camping", label="캠핑용품", all_of=(), any_of=("캠핑",), none_of=()),
    dict(id="massage", label="마사지건", all_of=(), any_of=("마사지건",), none_of=()),
    dict(id="earbuds", label="블루투스 이어폰",
         all_of=(), any_of=("블루투스 이어폰", "무선 이어폰", "이어버드"), none_of=()),
    dict(id="ampoule", label="앰플", all_of=("앰플",), any_of=(), none_of=()),
    dict(id="pad", label="배변패드", all_of=(), any_of=("배변패드", "패드"), none_of=("마우스",)),
    dict(id="yogamat", label="요가매트", all_of=("요가매트",), any_of=(), none_of=()),
    dict(id="sunscreen", label="선크림", all_of=(), any_of=("선크림", "선스크린"), none_of=()),
    dict(id="wipes", label="물티슈", all_of=("물티슈",), any_of=(), none_of=()),
    dict(id="petfood", label="강아지 사료", all_of=(), any_of=("강아지 사료", "애견 사료"), none_of=()),
    dict(id="shoes", label="운동화", all_of=(), any_of=("운동화", "러닝화"), none_of=()),
    dict(id="padding", label="패딩", all_of=("패딩",), any_of=(), none_of=()),
    dict(id="nuts", label="견과류", all_of=(), any_of=("견과",), none_of=()),
    dict(id="chair", label="캠핑의자", all_of=("의자",), any_of=("캠핑",), none_of=()),
    dict(id="fabric", label="섬유유연제", all_of=("섬유유연제",), any_of=(), none_of=()),
    dict(id="detergent", label="세제", all_of=(), any_of=("세제",), none_of=("식기", "주방")),
    dict(id="dishsoap", label="주방세제", all_of=(), any_of=("주방세제", "식기세척기"), none_of=()),
    dict(id="protein", label="단백질쉐이크", all_of=(), any_of=("단백질쉐이크", "프로틴"), none_of=()),
)

#: 스펙 표기 — 이름에 적힌 것만 읽는다(리뷰 본문은 상품 자신의 스펙에만 쓴다).
SPEC_PATTERNS: tuple[dict, ...] = (
    dict(key="capacity_mah", label="배터리 용량", unit="mAh",
         pattern=re.compile(r"(?<![0-9A-Za-z])(\d[\d,]*)\s*mAh", re.I), scale=lambda v: v),
    dict(key="weight_g", label="무게", unit="g",
         pattern=re.compile(r"(?<![0-9A-Za-z])(\d+(?:\.\d+)?)\s*(kg|g)(?![A-Za-z0-9])", re.I),
         scale=lambda v, u: v * 1000 if u.lower() == "kg" else v),
    dict(key="power_w", label="소비전력", unit="W",
         pattern=re.compile(r"(?<![0-9A-Za-z])(\d+(?:\.\d+)?)\s*W(?![A-Za-z0-9])"), scale=lambda v: v),
    dict(key="volume_ml", label="용량", unit="ml",
         pattern=re.compile(r"(?<![0-9A-Za-z])(\d+(?:\.\d+)?)\s*(ml|L)(?![A-Za-z0-9])", re.I),
         scale=lambda v, u: v * 1000 if u.upper() == "L" else v),
)

#: 자기 자신·중복 판정에서 무시하는 흔한 판매 문구·색상
STOPWORDS = {
    "블랙", "화이트", "그레이", "네이비", "실버", "핑크", "베이지", "브라운", "레드", "블루",
    "1개", "2개", "3개", "정품", "무료배송", "당일발송", "특가", "할인", "세트", "구성",
    "새상품", "신상품", "최신형", "인기", "추천", "국내", "정식", "공식",
}
#: 같은 상품으로 볼 이름 겹침 비율 — 이 이상이면 비교에서 뺀다.
SELF_SIMILARITY = 0.75
#: 이름 맨 앞에 와도 브랜드가 아닌 수식어 — 브랜드 판정에서 건너뛴다.
GENERIC_HEADS = {
    "충전식", "무선", "휴대용", "다용도", "초경량", "강력", "미니", "대용량", "고속",
    "고속충전", "슬림", "듀얼", "멀티", "프리미엄", "가벼운", "신형", "신제품", "업그레이드",
    "국산", "수입", "정품", "새상품", "최신", "초강력", "저소음", "자동", "스마트",
}
#: 비교를 만들 최소 표본
MIN_PRICE_PEERS = 3
MIN_SPEC_PEERS = 3
MIN_REVIEW_PEERS = 3

_CACHE: dict[str, object] = {}


# ---------------------------------------------------------------- 카탈로그
def _load_json(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("products") if isinstance(data, dict) else data
    return [r for r in (rows or []) if isinstance(r, dict)]


def catalog() -> list[dict]:
    """두 카탈로그(1,059건 + 워커 400건)를 한 목록으로. 파일이 바뀌면 다시 읽는다."""
    key = "catalog"
    stamps = []
    for p in (PATH_1000, PATH_LIVE):
        try:
            stamps.append((str(p), p.stat().st_mtime))
        except OSError:
            stamps.append((str(p), 0))
    cached = _CACHE.get(key)
    if isinstance(cached, dict) and cached.get("stamps") == stamps:
        return cached["rows"]          # type: ignore[return-value]
    rows: list[dict] = []
    for path, source in ((PATH_1000, "products_1000"), (PATH_LIVE, "products_live")):
        for raw in _load_json(path):
            name = str(raw.get("name") or "").strip()
            if not name:
                continue
            rows.append(dict(
                id=str(raw.get("id") or raw.get("product_id") or ""),
                name=name,
                price=_int(raw.get("price_krw")),
                review_count=_int(raw.get("review_count")),
                rating=_float(raw.get("rating")),
                keyword=str(raw.get("keyword") or raw.get("source_query") or ""),
                category=str(raw.get("category_name") or raw.get("category") or ""),
                source=source,
            ))
    _CACHE[key] = dict(stamps=stamps, rows=rows)
    return rows


def _units(name: str) -> int:
    """이름에 적힌 묶음 수량 — 1+1·2개입·3팩 등. 없으면 1(낱개).

    가격 비교는 **낱개 기준**으로 해야 공정하다: 8,990원 1+1(개당 4,495원)을
    8,420원 낱개와 그대로 비교하면 "두 번째로 싸다"가 거짓이 된다(2026-12-03 실측).
    """
    n = str(name or "")
    if re.search(r"1\s*\+\s*1", n):
        return 2
    m = re.search(r"(\d{1,2})\s*(개입|개|입|매|팩)(?![가-힣])", n)
    if m:
        k = int(m.group(1))
        if 2 <= k <= 20:
            return k
    return 1


def _unit_price(row: dict) -> int:
    """낱개 환산 가격(원). 가격이 없으면 0."""
    price = _int(row.get("price"))
    if price <= 0:
        return 0
    return int(round(price / _units(str(row.get("name") or ""))))


def _int(value) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _float(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


# ---------------------------------------------------------------- 유형
def product_type(product: dict) -> dict | None:
    """상품명·키워드·카테고리로 동종 유형을 정한다. 모르면 None(비교하지 않는다)."""
    blob = " ".join(str(product.get(k) or "") for k in
                    ("name", "keyword", "source_query", "category_name", "category"))
    low = blob.lower()
    for t in TYPES:
        if any(x in low for x in t["none_of"]):
            continue
        if t["all_of"] and not all(x in low for x in t["all_of"]):
            continue
        if t["any_of"] and not any(x in low for x in t["any_of"]):
            continue
        return dict(id=t["id"], label=t["label"], short=t.get("short") or t["label"])
    return None


def _tokens(name: str) -> set[str]:
    text = re.sub(r"[\[\](){}<>/|,+·…\"'“”‘’]", " ", str(name or ""))
    return {w for w in re.findall(r"[0-9A-Za-z가-힣]{2,}", text) if w not in STOPWORDS}


def _similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def _brand(name: str) -> str:
    """이름 앞부분의 브랜드로 보이는 낱말 — 수식어뿐이면 빈 문자열(모름)."""
    head = re.split(r"[,，]", str(name or ""))[0]
    for w in re.findall(r"[0-9A-Za-z가-힣]{2,}", head):
        if w in STOPWORDS or w in GENERIC_HEADS or w.isdigit():
            continue
        return w
    return ""


def _same_product(a: str, b: str) -> bool:
    """자기 자신·같은 상품의 다른 등록인가 — 브랜드가 다르면 절대 같은 상품으로 보지 않는다.

    2026-12-03 실측: 토큰 겹침만 보면 `스마텍 슬림 보조배터리 10000mAh + 케이블`이
    `스피디 슬림 듀얼 10000 보조배터리 + C타입 케이블`과 0.67로 겹쳐 **다른 브랜드 경쟁자**
    (8,900원)가 비교에서 빠졌다. 브랜드가 다르면 남기고, 같은 브랜드이거나 한쪽 이름이
    다른 쪽에 거의 다 들어갈 때만 같은 상품으로 본다.
    """
    ta, tb = _tokens(a), _tokens(b)
    if min(len(ta), len(tb)) < 3:
        return _norm_name(a) == _norm_name(b)
    brand_a, brand_b = _brand(a), _brand(b)
    if brand_a and brand_b and brand_a != brand_b:
        return False
    sim = len(ta & tb) / min(len(ta), len(tb))
    if brand_a and brand_a == brand_b and sim >= SELF_SIMILARITY:
        return True
    # 한쪽 이름의 핵심 낱말이 다른 쪽에 거의 전부 들어가는 경우(브랜드 표기만 빠진 재등록)
    contain = max(len(ta & tb) / len(ta), len(ta & tb) / len(tb))
    return contain >= 0.8 and len(ta & tb) >= 4


def _norm_name(name: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", str(name or "").lower())


# ---------------------------------------------------------------- 스펙
def _specs_in(text: str) -> dict[str, list[float]]:
    """글 안에 적힌 스펙 표기를 종류별 기본 단위 숫자로 모은다(없으면 빈 목록)."""
    out: dict[str, list[float]] = {}
    for spec in SPEC_PATTERNS:
        vals: list[float] = []
        for m in spec["pattern"].finditer(str(text or "")):
            try:
                if m.lastindex and m.lastindex >= 2:
                    v = spec["scale"](float(m.group(1).replace(",", "")), m.group(2))
                else:
                    v = spec["scale"](float(m.group(1).replace(",", "")))
            except (TypeError, ValueError):
                continue
            if v > 0:
                vals.append(v)
        if vals:
            out[spec["key"]] = vals
    return out


def _fmt_spec(key: str, value: float) -> str:
    spec = next((s for s in SPEC_PATTERNS if s["key"] == key), None)
    unit = spec["unit"] if spec else ""
    if key == "weight_g":
        return f"{value / 1000:g}kg" if value >= 1000 else f"{value:g}g"
    if key == "volume_ml":
        return f"{value / 1000:g}L" if value >= 1000 else f"{value:g}ml"
    return f"{value:,.0f}{unit}" if unit == "mAh" else f"{value:g}{unit}"


def _most_common(values: list[float]) -> float:
    counts: dict[float, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


# ---------------------------------------------------------------- 비교 계산
def _price_block(target_price: int, prices: list[int], *, multi: int = 0) -> dict | None:
    if len(prices) < MIN_PRICE_PEERS:
        return None
    n = len(prices)
    block = dict(n=n, min=min(prices), max=max(prices),
                 median=int(statistics.median(prices)),
                 mean=int(round(statistics.fmean(prices))),
                 unit_basis=True, multi_pack_peers=multi)
    if target_price > 0:
        cheaper = sum(1 for p in prices if p < target_price)
        block.update(target=target_price, cheaper=cheaper, rank=cheaper + 1,
                     more_expensive=sum(1 for p in prices if p > target_price))
        block["position"] = "lowest" if cheaper == 0 else (
            "second" if cheaper == 1 else ("lower_half" if cheaper * 2 < n else
                                           ("upper_half" if cheaper < n else "highest")))
    return block


def _spec_block(target_text: str, peer_texts: list[str]) -> dict | None:
    """동종 이름들에서 가장 많이 표기된 스펙 하나를 고른다(3개 이상일 때만)."""
    found: dict[str, list[float]] = {}
    for text in peer_texts:
        for key, vals in _specs_in(text).items():
            found.setdefault(key, []).extend(vals)
    candidates = {k: v for k, v in found.items() if len(v) >= MIN_SPEC_PEERS}
    if not candidates:
        return None
    key = sorted(candidates.items(), key=lambda kv: (-len(kv[1]), kv[0]))[0][0]
    values = candidates[key]
    own = _specs_in(target_text).get(key) or []
    spec = next(s for s in SPEC_PATTERNS if s["key"] == key)
    mode = _most_common(values)
    return dict(key=key, label=spec["label"], unit=spec["unit"], n=len(values),
                min=min(values), max=max(values),
                median=int(statistics.median(values)), mode=mode,
                mode_count=sum(1 for v in values if v == mode),
                target=own[0] if own else None,
                min_text=_fmt_spec(key, min(values)), max_text=_fmt_spec(key, max(values)),
                median_text=_fmt_spec(key, statistics.median(values)),
                mode_text=_fmt_spec(key, mode),
                target_text=_fmt_spec(key, own[0]) if own else "")


def _review_block(target_rc: int, peer_rcs: list[int]) -> dict | None:
    """리뷰 수 비교 — 같은 출처(D1 카탈로그)의 값이 3개 이상일 때만."""
    rcs = [x for x in peer_rcs if x > 0]
    if len(rcs) < MIN_REVIEW_PEERS or target_rc <= 0:
        return None
    return dict(n=len(rcs), min=min(rcs), max=max(rcs),
                median=int(statistics.median(rcs)), target=target_rc)


def _table(peers: list[dict], target_price: int, spec_key: str = "", limit: int = 5) -> list[dict]:
    """비교표 — 가격이 확인된 동종 상품을 대상 가격에 가까운 순서로. 실제 값만."""
    priced = [r for r in peers if _int(r.get("price")) > 0]
    if target_price > 0:
        priced.sort(key=lambda r: (abs(_unit_price(r) - target_price), _unit_price(r)))
    else:
        priced.sort(key=lambda r: _unit_price(r))
    rows: list[dict] = []
    for r in priced[:limit]:
        name = re.split(r"[,，]", str(r.get("name") or ""))[0].strip()
        units = _units(str(r.get("name") or ""))
        row = dict(name=name[:34], price=_int(r.get("price")))
        if units > 1:
            row["units"] = units
            row["unit_price"] = _unit_price(r)
        if spec_key:
            vals = _specs_in(str(r.get("name") or "")).get(spec_key) or []
            if vals:
                row["spec"] = _fmt_spec(spec_key, vals[0])
        if _int(r.get("review_count")) > 0:
            row["reviews"] = _int(r.get("review_count"))
        rows.append(row)
    return rows


def _particle(word: str, with_batchim: str, without: str) -> str:
    """받침 유무에 맞는 조사(용량은/가격은 …). 한글 음절이 아니면 받침 없음으로 본다."""
    w = str(word or "").strip()
    if not w:
        return without
    ch = ord(w[-1])
    if 0xAC00 <= ch <= 0xD7A3:
        return with_batchim if (ch - 0xAC00) % 28 else without
    return without


def _lines(type_label: str, price: dict | None, spec: dict | None,
           reviews: dict | None) -> list[dict]:
    """대본·카드에 그대로 쓰는 문장 — 실제 계산값만 넣는다."""
    rows: list[dict] = []
    if price:
        n = price["n"]
        if price.get("target"):
            rank = price["rank"]
            if rank == 1:
                head = f"같은 {type_label} {n}개 중 {price['target']:,}원은 가장 낮은 가격입니다"
            elif rank == 2:
                head = f"같은 {type_label} {n}개 중 {price['target']:,}원은 두 번째로 낮은 가격입니다"
            else:
                head = f"같은 {type_label} {n}개 중 {price['target']:,}원은 낮은 편에서 {rank}번째입니다"
            if price.get("multi_pack_peers") and "낱개" not in head:
                head = head.replace("중 ", "중 낱개 기준으로 ", 1)
            rows.append(dict(kind="price_rank", text=head,
                             evidence=f"{type_label} {n}개 가격 중 {price['cheaper']}개가 더 비쌈"))
            rows.append(dict(kind="price_median",
                             text=f"같은 {type_label} 가격 중간값은 {price['median']:,}원입니다",
                             evidence=f"{n}개 가격의 중앙값"))
        else:
            basis = "낱개 기준 " if price.get("multi_pack_peers") else ""
            rows.append(dict(kind="price_range",
                             text=(f"가격이 확인된 같은 {type_label} {n}개는 {basis}{price['min']:,}원부터 "
                                   f"{price['max']:,}원까지, 중간값은 {price['median']:,}원입니다"),
                             evidence=f"{type_label} {n}개 가격의 최소·최대·중앙값"))
    if spec:
        label = f"{spec['label']}{_particle(spec['label'], '은', '는')}"
        if spec.get("target"):
            rows.append(dict(kind="spec",
                             text=(f"같은 {type_label} {spec['n']}개 중 {label} "
                                   f"{spec['mode_text']}가 {spec['mode_count']}개로 가장 많고 "
                                   f"범위는 {spec['min_text']}~{spec['max_text']}, 이 상품은 "
                                   f"{spec['target_text']}입니다"),
                             evidence=f"{spec['key']} 를 이름에 적은 동종 {spec['n']}개"))
        else:
            rows.append(dict(kind="spec",
                             text=(f"같은 {type_label} {spec['n']}개 중 {label} "
                                   f"{spec['mode_text']}가 {spec['mode_count']}개로 가장 많고 "
                                   f"범위는 {spec['min_text']}~{spec['max_text']}입니다"),
                             evidence=f"{spec['key']} 를 이름에 적은 동종 {spec['n']}개"))
    if reviews:
        rows.append(dict(kind="reviews",
                         text=(f"같은 {type_label} {reviews['n']}개의 리뷰 수는 "
                               f"{reviews['min']:,}~{reviews['max']:,}건, 중간값 "
                               f"{reviews['median']:,}건입니다"),
                         evidence="D1 리뷰 수가 있는 동종 상품"))
    return rows


def _short_line(type_label: str, price: dict | None) -> str:
    """화면 팝업 한 줄 — 22자 안쪽, 숫자 하나 이상."""
    if not price:
        return ""
    if price.get("target"):
        rank, n = price["rank"], price["n"]
        if rank == 1:
            return f"동종 {n}개 중 최저가"
        if rank == 2:
            return f"동종 {n}개 중 2번째"
        return f"동종 중간값 {price['median']:,}원"
    return f"동종 중간값 {price['median']:,}원"


def _unit_particle(text: str) -> str:
    """단위 뒤 주격 조사 — 읽는 소리 기준(mAh→가, L·kg·g→이, W·ml→가)."""
    t = str(text or "").rstrip()
    if t.endswith("mAh"):
        return "가"
    if t.endswith(("kg", "g", "L")):
        return "이"
    return "가"


# 스펙 비교 서술어 (더 클 때, 더 작을 때) × (이어 말할 때, 끝낼 때)
SPEC_COMPARE_WORDS: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
    "": (("넉넉하고", "넉넉해요"), ("작고", "작아요")),
    "weight_g": (("무겁고", "무거워요"), ("가볍고", "가벼워요")),
    "power_w": (("세고", "세요"), ("낮고", "낮아요")),
    "capacity_mah": (("넉넉하고", "넉넉해요"), ("적고", "적어요")),
}
NARRATION_MAX = 52


def _narration(type_label: str, price: dict | None, spec: dict | None) -> str:
    """내레이션에 넣는 짧은 비교 한 문장 — 52자 안쪽, 해요체.

    게이트 B 는 '가격 비교'뿐 아니라 '스펙 비교'도 본다(2026-12-03 실측: 가격만 넣은
    대본은 B 95 에서 멈추고, 용량 분포까지 넣은 대본이 B 95·총점 95~96). 그래서 가격과
    스펙을 **한 문장**으로 묶어 길이를 줄인다. 값은 `_lines` 와 같은 계산에서 나온다.
    """
    if not price and not spec:
        return ""
    prefix = f"같은 {type_label}"
    # (이어 말할 때, 문장을 끝낼 때) 쌍 — 마지막 구절만 끝맺음형을 쓴다.
    # 2026-12-03: 예전 끝맺음은 꼬리 '고'를 '요'로만 바꿔 "작요·넉넉하요·500ml요" 가 나왔다.
    parts: list[tuple[str, str]] = []
    if price and price.get("target"):
        n, rank = price["n"], price["rank"]
        if rank == 1:
            parts.append((f"{n}개 중 가장 싸고", f"{n}개 중 가장 싸요"))
        elif rank == 2:
            parts.append((f"{n}개 중 두 번째로 싸고", f"{n}개 중 두 번째로 싸요"))
        elif rank == 3:
            parts.append((f"{n}개 중 세 번째로 싸고", f"{n}개 중 세 번째로 싸요"))
        elif rank * 2 <= n:
            parts.append((f"{n}개 중 낮은 편이고", f"{n}개 중 낮은 편이에요"))
        else:
            med = f"{price['median']:,}원"
            parts.append((f"{n}개 중 중간값은 {med}이고", f"{n}개 중 중간값은 {med}이에요"))
    elif price:
        med = f"{price['median']:,}원"
        parts.append((f"가격 중간값은 {med}이고", f"가격 중간값은 {med}이에요"))
    # 2026-12-03: 대상 상품에 그 스펙이 없으면 분포만 읽는 문장("2.5L이 13개예요")이 됐다 —
    # 캡슐세제 150개입 영상에서 시청자에게 아무 뜻이 없었다(렌더 실측). 대상 값이 있을 때만,
    # 가장 흔한 값과 **비교**해서 말한다.
    if spec and spec.get("target") is not None and spec.get("target_text"):
        tgt, mode = float(spec["target"]), float(spec["mode"])
        own = str(spec["target_text"])
        vowel = _unit_particle(own) == "가"          # 읽는 소리가 모음으로 끝남
        label = str(spec.get("label") or "용량")
        topic = "는" if label.endswith("게") else "은"   # 무게는 / 용량은·소비전력은
        if abs(tgt - mode) <= 1e-9:
            mid, end = ("고", "예요") if vowel else ("이고", "이에요")
            head = f"{label}{topic} 가장 흔한 {own}"
            parts.append((f"{head}{mid}", f"{head}{end}"))
        else:
            ro = "으로" if own.endswith(("kg", "g")) else "로"   # 그램(ㅁ) 뒤만 '으로'
            head = f"{own}{ro} 흔한 {spec['mode_text']}보다"
            up, down = SPEC_COMPARE_WORDS.get(str(spec.get("key")), SPEC_COMPARE_WORDS[""])
            pair = up if tgt > mode else down
            parts.append((f"{head} {pair[0]}", f"{head} {pair[1]}"))
    if not parts:
        return ""
    joined = ", ".join([m for m, _ in parts[:-1]] + [parts[-1][1]])
    if not price:                                  # "같은 세탁세제 용량은…" → "…세탁세제 중 용량은…"
        prefix += " 중"
    out = f"{prefix} {joined}"
    if len(out) > NARRATION_MAX:                   # 10,000mAh → 10000mAh (읽는 소리는 같다)
        out = re.sub(r"(?<=\d),(?=\d{3})", "", out)
    return out


def build(product: dict, *, catalog_rows: list[dict] | None = None) -> dict:
    """상품 하나의 동종 비교. 만들 수 없으면 빈 dict(대본·카드에 아무것도 넣지 않는다)."""
    type_ = product_type(product)
    if not type_:
        return {}
    rows = catalog_rows if catalog_rows is not None else catalog()
    target_name = str(product.get("name") or "")
    target_id = str(product.get("id") or product.get("product_id") or "")
    target_price = _unit_price(dict(price=product.get("price_krw") or product.get("price"),
                                   name=target_name))
    target_text = f"{target_name} {product.get('reviews') or ''}"

    peers: list[dict] = []
    excluded: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        name = str(row.get("name") or "")
        if not name:
            continue
        if not _matches_type(name, row.get("keyword") or "", type_["id"]):
            continue
        rid = str(row.get("id") or "")
        if rid and rid == target_id:
            excluded.append(dict(id=rid, name=name[:60], reason="same_id"))
            continue
        if _same_product(target_name, name):
            excluded.append(dict(id=rid, name=name[:60], reason="same_name"))
            continue
        key = _norm_name(name)
        if key in seen:
            continue
        seen.add(key)
        peers.append(row)

    if len(peers) < MIN_PRICE_PEERS:
        return dict(type_id=type_["id"], type_label=type_["label"], peer_count=len(peers),
                    insufficient=[f"동종 상품이 {len(peers)}개뿐(최소 {MIN_PRICE_PEERS}개)"],
                    excluded_self=excluded[:8], lines=[], price=None, spec=None,
                    reviews=None, short_line="",
                    basis="카탈로그에서 같은 유형으로 확인된 상품만 사용")

    peer_prices = [_unit_price(r) for r in peers if _unit_price(r) > 0]
    price = _price_block(target_price, peer_prices,
                         multi=sum(1 for r in peers if _units(str(r.get("name") or "")) > 1))
    spec = _spec_block(target_text, [str(r.get("name") or "") for r in peers])
    reviews = _review_block(_int(product.get("review_count")), [_int(r.get("review_count")) for r in peers])
    lines = _lines(type_["label"], price, spec, reviews)
    insufficient = []
    if price is None:
        insufficient.append(f"가격이 확인된 동종 상품 {len(peer_prices)}개(최소 {MIN_PRICE_PEERS}개)")
    if spec is None:
        insufficient.append("스펙을 이름에 적은 동종 상품 부족")
    return dict(
        type_id=type_["id"], type_label=type_["label"],
        short_label=type_.get("short") or type_["label"],
        peer_count=len(peers), priced_count=len(peer_prices),
        price=price, spec=spec, reviews=reviews,
        table=_table(peers, target_price, (spec or {}).get("key", "")),
        lines=lines, short_line=_short_line(type_["label"], price),
        narration=_narration(type_["label"], price, spec), cue=f"같은 {type_['label']}",
        insufficient=insufficient, excluded_self=excluded[:8],
        basis=("카탈로그(products_1000·D1 media_products)에서 이름·키워드가 같은 상품만. "
               "수집값 그대로, 추정 없음"),
    )


def _matches_type(name: str, keyword: str, type_id: str) -> bool:
    """행 하나가 해당 유형인가 — 이름 우선, 보조로 수집 키워드(source_query)."""
    t = next((x for x in TYPES if x["id"] == type_id), None)
    if not t:
        return False
    blob = f"{name} {keyword}".lower()
    if any(x in blob for x in t["none_of"]):
        return False
    if t["all_of"] and not all(x in blob for x in t["all_of"]):
        return False
    if t["any_of"] and not any(x in blob for x in t["any_of"]):
        return False
    # 키워드만으로 걸린 행은 이름에도 유형 신호가 있어야 한다(예: 키워드 '세제'로 주방세제가 섞임).
    if keyword and not any(x in name.lower() for x in (t["all_of"] + t["any_of"])):
        return False
    return True


def prompt_block(cmp: dict) -> str:
    """대본 LLM 프롬프트에 넣을 동종 비교 블록(없으면 빈 문자열)."""
    lines = [str(x.get("text") or "") for x in (cmp.get("lines") or []) if x.get("text")]
    if not lines:
        return ""
    body = "\n".join(f"- {x}" for x in lines[:3])
    return ("[동종 비교 — 카탈로그 실측]\n" + body +
            "\n위 수치만 쓸 수 있다. 새 숫자를 만들지 말고, 2단계(pros)에 비교 문장을 "
            "**한 문장만** 자연스럽게 넣어라. 길이 예산을 넘기면 넣지 마라.\n")


def main(argv=None) -> int:
    ap_ids = list(argv if argv is not None else sys.argv[1:])
    if not ap_ids:
        print("사용: python3 -m studio.peer_compare <상품ID> [상품ID...]")
        return 2
    rows = catalog()
    code = 0
    for pid in ap_ids:
        row = next((r for r in rows if str(r.get("id")) == str(pid)), None)
        if not row:
            print(f"{pid}: 카탈로그에 없음")
            code = 1
            continue
        # 카탈로그 행에는 리뷰 원문이 없어 상품 자신의 값을 보강한다.
        extra = {}
        try:
            from . import product_intel  # noqa: F401 — 순환 참조 방지용 지연 import

            from tools import factory_auto  # type: ignore
            extra = next((p for p in factory_auto.load_products()
                          if str(p.get("id")) == str(pid)), {})
        except Exception:  # noqa: BLE001 — 단독 실행에서는 카탈로그 값만으로 충분
            pass
        product = dict(row, **{k: v for k, v in extra.items() if v not in (None, "")})
        cmp = build(product)
        print(json.dumps(dict(product_id=pid, name=row.get("name"), **cmp),
                         ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
