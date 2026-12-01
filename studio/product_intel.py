"""상품 하나의 검색의도·리뷰 포인트·태그 — 대본 훅과 업로드 태그에 함께 쓴다.

무엇을 하는가
- 상품명·카테고리·가격·수집 키워드·판매 포인트(+리뷰 요약이 있으면)로
  **① 검색이 왜 되는지(검색의도) ② 소비자가 실제로 찾는 것 ③ 리뷰가 만족/불만하는 지점
  ④ 업로드 태그**를 만든다.
- 3층 엔진(Claude → 제미나이 → 플래시)에 JSON 으로 요청하고, 실패하면 규칙 기반으로 내려간다.
  어느 경로로 만들었는지 `source` 에 남긴다(지어내지 않는다).

    python3 -m studio.product_intel <상품ID>
"""
from __future__ import annotations

import json
import re

STOP = {"그리고", "무료", "정품", "특가", "할인", "세트", "개입", "1개", "2개", "3개"}

PROMPT = """너는 한국 쿠팡 쇼핑 쇼츠 기획자다. 아래 상품 하나로 **검색의도 분석**을 만든다.

상품: {name}
카테고리: {category} / 가격: {price}원 / 수집 키워드: {keyword}
판매 포인트: {selling}
리뷰 요약(있으면): {review}

규칙
- 상품 정보에 없는 수치·효능·후기를 만들지 않는다. 추측이면 '추정'이라 쓰지 말고 일반 소비자 관점으로만 쓴다.
- 태그는 실제 사람이 검색창에 칠 법한 한국어 8~10개(2~12자). 브랜드명·카테고리·사용상황·고민 키워드를 섞는다.
- 금지: '최고', '1위', '완벽', 의학적 효능 단정.

출력(JSON만):
{{"search_intent":"이 상품을 검색하는 사람의 상황 한 문장",
 "why_search":["검색 이유 2~3개"],
 "review_focus":["리뷰에서 만족하는 지점 2~3개","불만/아쉬움 1개"],
 "hook_angle":"첫 1.5초에 쓸 궁금증 각도(제품명 없이)",
 "tags":["태그8~10개"]}}"""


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


def rule_plan(product: dict) -> dict:
    name = str(product.get("name") or "")
    category = str(product.get("category_name") or product.get("category") or "")
    keyword = str(product.get("keyword") or "")
    price = int(product.get("price_krw") or product.get("price") or 0)
    head = re.split(r"[,，]", name)[0].strip()
    tags = _tokens(f"{keyword} {head} {category}", 6)
    for extra in ("가성비", "추천", "후기", f"{category}추천" if category else ""):
        if extra and extra not in tags:
            tags.append(extra)
    focus = [f"{head} 실사용 구성", f"{price:,}원대 가격" if price else "가격대"]
    return dict(source="rule", search_intent=f"{keyword or category} 살 때 {head} 구성을 비교하려는 사람",
                why_search=[f"{keyword or category} 비교", "가격 대비 구성 확인"],
                review_focus=focus, hook_angle="이 가격이면 실패 없을까?", tags=tags[:10])


def plan(product: dict, *, use_llm: bool = True) -> dict:
    if use_llm:
        try:
            from . import pool as P
            from . import tiers

            prompt = PROMPT.format(
                name=str(product.get("name") or "")[:120],
                category=product.get("category_name") or product.get("category") or "",
                price=int(product.get("price_krw") or product.get("price") or 0),
                keyword=product.get("keyword") or "", selling=str(product.get("selling_point") or "")[:200],
                review=str(product.get("review_summary") or product.get("reviews") or "없음")[:400])
            res = tiers.generate(prompt, max_tokens=1200, json_mode=True)
            if res.get("ok"):
                data = P.parse_json_block(res.get("text", "")) or {}
                if data.get("tags"):
                    base = rule_plan(product)
                    merged = []
                    for t in list(data.get("tags") or []) + base["tags"]:
                        t = re.sub(r"[^0-9A-Za-z가-힣+]", "", str(t))
                        if 1 < len(t) <= 14 and t not in merged:
                            merged.append(t)
                    return dict(source=f"{res.get('tier')}:{res.get('engine')}",
                                search_intent=str(data.get("search_intent") or base["search_intent"])[:200],
                                why_search=[str(x)[:80] for x in (data.get("why_search") or [])][:4] or base["why_search"],
                                review_focus=[str(x)[:80] for x in (data.get("review_focus") or [])][:4] or base["review_focus"],
                                hook_angle=str(data.get("hook_angle") or base["hook_angle"])[:120],
                                tags=merged[:12])
        except Exception:  # noqa: BLE001 — 실패하면 규칙 기반(사실대로 source 에 남긴다)
            pass
    return rule_plan(product)


def main(argv=None) -> int:
    import sys

    from tools.autopilot_pipeline import DEFAULT_PRODUCTS  # noqa: E402

    pid = (argv or sys.argv[1:] or [""])[0]
    db = json.loads(DEFAULT_PRODUCTS.read_text(encoding="utf-8"))
    products = db.get("products") or []
    target = next((p for p in products if str(p.get("id")) == pid or str(p.get("product_id")) == pid), None)
    if not target:
        print(f"상품을 찾지 못했습니다: {pid}")
        return 2
    print(json.dumps(plan(target), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
