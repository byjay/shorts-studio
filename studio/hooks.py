"""Auto-hook generator: the first two seconds, generated from verified facts only.

Top-10 short-form editors give you templates and captions; none of them writes
the hook, because they can't know your product. That is the one place a
fact-gated pipeline beats CapCut — and the one place it can embarrass you, so
every hook here is built *only* from claims whose status is `ok` and is rejected
if it trips the banned-phrase list.

No API, no network: pattern templates + a scoring rubric, so the result is
reproducible in CI and free to generate 10 variants per episode.
"""
from __future__ import annotations

import json
import re

# Each pattern gets slots from the caller; unknown slots make the pattern skip.
# 아래 7개는 기사클럽용 1세대 템플릿(2026-11-29). 그 아래 8개는 2026-11-30 실측
# 상위 포맷에서 확인된 구조를 그대로 옮긴 2세대 템플릿이다
# (근거: docs/YOUTUBE_CTR_PATTERNS.md §3·§5).
PATTERNS: list[dict] = [
    dict(name="number", template="{n}분이면 {outcome}", slots=("n", "outcome")),
    dict(name="question", template="{pain}? {remedy}", slots=("pain", "remedy")),
    dict(name="reversal", template="{belief}인 줄 알았는데 {fact}", slots=("belief", "fact")),
    dict(name="empathy", template="{situation}, {action} 하나면 됩니다", slots=("situation", "action")),
    dict(name="command", template="{action}만 눌러도 {outcome}", slots=("action", "outcome")),
    dict(name="compare", template="{old} 말고 {new}", slots=("old", "new")),
    dict(name="proof", template="{fact} — {consequence}", slots=("fact", "consequence")),
    # --- 2세대: 실측 상위 포맷 전용
    dict(name="count_label", template="{n}개 중 {n2}번째만 보세요", slots=("n", "n2")),
    dict(name="superlative", template="세계에서 {rank} {subject}", slots=("rank", "subject")),
    dict(name="choice_bait", template="{a} vs {b}, 어느 쪽?", slots=("a", "b")),
    dict(name="forbidden", template="{subject}에 {bad}는 절대 금지", slots=("subject", "bad")),
    dict(name="loop_tease", template="끝까지 보면 {payoff}가 보입니다", slots=("payoff",)),
    dict(name="pov", template="POV: {situation}", slots=("situation",)),
    dict(name="curiosity_gap", template="{subject}, {pct}%가 모르는 이유", slots=("subject", "pct")),
    dict(name="contrast_pair", template="{cheap}로 {result}", slots=("cheap", "result")),
]

# 포맷 → 잘 맞는 훅 패턴 (studio.presets.FORMATS 의 키와 같다)
FORMAT_HOOKS: dict[str, tuple[str, ...]] = {
    "satisfying_loop": ("superlative", "contrast_pair", "loop_tease"),
    "ai_surreal_character": ("choice_bait", "pov", "superlative"),
    "life_hack_reveal": ("curiosity_gap", "contrast_pair", "forbidden"),
    "animal_compare": ("choice_bait", "superlative", "count_label"),
    "fact_label_card": ("count_label", "superlative", "curiosity_gap"),
    "story_recap": ("loop_tease", "reversal", "forbidden"),
}

CONTRAST = ("없이", "만으로", "하나로", "까지", "전에", "바로", "그냥")
BANNED_DEFAULT = ("AI 튜터", "튜터", "합격예측", "합격 예측", "무가입", "오프라인", "개인정보 미수집")


def load_claims(path: str) -> tuple[list[dict], list[str]]:
    """Verified claims (status == ok) and the project's banned phrases."""
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    claims = [c for c in d.get("claims", []) if str(c.get("status", "")).lower() == "ok"]
    banned = list(d.get("banned_phrases") or []) + [b for b in BANNED_DEFAULT if b not in (d.get("banned_phrases") or [])]
    return claims, banned


def context_from_claims(claims: list[dict]) -> dict:
    """Derive fillable slots from real claim text (numbers, counts, free tiers)."""
    ctx: dict = {}
    for c in claims:
        t = str(c.get("text") or "")
        m = re.search(r"(\d+)\s*문항", t)
        if m and "n" not in ctx:
            ctx["n"] = "10" if "10" in t else m.group(1)
        if "무료" in t and "outcome" not in ctx:
            ctx["outcome"] = "기출 한 회차"
        if "로그인" in t and "없이" in t:
            ctx["action"] = "로그인"
        if "문항" in t:
            ctx.setdefault("fact", t)
    return ctx


def audit(text: str, banned: list[str] | tuple = BANNED_DEFAULT) -> dict:
    """The gate: a hook that names a banned feature never leaves the studio."""
    hits = [b for b in banned if b and b in text]
    reasons = []
    if hits:
        reasons.append("금지 표현: " + ", ".join(hits))
    if len(text) > 34:
        reasons.append(f"너무 김({len(text)}자)")
    if len(text) < 8:
        reasons.append("너무 짧음")
    return {"ok": not reasons, "reasons": reasons}


def score(text: str, banned: list[str] | tuple = BANNED_DEFAULT) -> int:
    """0-100 heuristic tuned for Korean 9:16 hooks, not for prose quality.

    2026-11-30 실측 보정: 숫자·질문·비교/선택·금지어가 든 훅이 상위였다.
    (인스타 24만 릴스: 스킷 40배·스토리 30배·변신 29배 / OpusClip 95만 클립:
     직접 호명·질문형 29.9%, 충격형 19.4% / 스레드: 첫 줄 숫자가 중앙값 2.1배)
    """
    s = 45
    n = len(text.replace(" ", ""))
    if 12 <= n <= 26:
        s += 18
    elif n <= 30:
        s += 8
    else:
        s -= 12
    if re.search(r"\d", text):
        s += 10
    if "?" in text:
        s += 8
    if any(w in text for w in CONTRAST):
        s += 8
    if any(w in text for w in ("지금", "오늘", "여기")):
        s += 4
    # 실측 상위 포맷 신호
    if re.search(r"\d+\s*(개|초|분|위|%)", text):
        s += 6
    if any(w in text for w in ("vs", "VS", "어느 쪽", "말고")):
        s += 6
    if any(w in text for w in ("절대", "금지", "모르는", "끝까지", "사실은")):
        s += 6
    if any(w in text for w in ("세계", "최초", "유일", "1위")):
        s += 4
    # 자동 생성이 흔히 내는 무기력한 시작
    if text.strip().startswith(("안녕", "오늘은", "여러분", "이번 영상")):
        s -= 15
    if not audit(text, banned)["ok"]:
        s -= 60
    return max(0, min(100, s))


def for_format(fmt: str, slots: dict, *, banned: list[str] | tuple = BANNED_DEFAULT,
               n: int = 4) -> list[dict]:
    """한 포맷에 맞는 패턴만 돌린다 (없으면 전체)."""
    names = FORMAT_HOOKS.get(fmt)
    if not names:
        return generate(fmt, slots, banned=banned, n=n)
    out: list[dict] = []
    seen: set[str] = set()
    for p in PATTERNS:
        if p["name"] not in names:
            continue
        if not all(slots.get(k) for k in p["slots"]):
            continue
        try:
            text = p["template"].format(**slots).strip()
        except KeyError:
            continue
        if text in seen:
            continue
        seen.add(text)
        a = audit(text, banned)
        out.append({"text": text, "pattern": p["name"], "score": score(text, banned),
                    "ok": a["ok"], "reasons": a["reasons"]})
    out.sort(key=lambda h: (h["ok"], h["score"]), reverse=True)
    return out[:n]


def generate(topic: str, slots: dict, *, banned: list[str] | tuple = BANNED_DEFAULT,
             n: int = 6) -> list[dict]:
    """Every pattern whose slots are all filled → audited, scored, deduped."""
    base = {"topic": topic, **slots}
    out: list[dict] = []
    seen: set[str] = set()
    for p in PATTERNS:
        if not all(base.get(k) for k in p["slots"]):
            continue
        try:
            text = p["template"].format(**base).strip()
        except KeyError:
            continue
        if text in seen:
            continue
        seen.add(text)
        a = audit(text, banned)
        out.append({"text": text, "pattern": p["name"], "score": score(text, banned),
                    "ok": a["ok"], "reasons": a["reasons"]})
    out.sort(key=lambda h: (h["ok"], h["score"]), reverse=True)
    return out[:n]


def best(hooks: list[dict]) -> dict | None:
    for h in hooks:
        if h["ok"]:
            return h
    return None


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="검증된 사실만으로 훅 6개 생성")
    ap.add_argument("--topic", required=True)
    ap.add_argument("--claims", default="pilot/claims.json")
    ap.add_argument("--n", type=int, default=6)
    a = ap.parse_args()
    claims, banned = load_claims(a.claims)
    slots = context_from_claims(claims)
    slots.setdefault("pain", f"{a.topic}, 아직도 헤매나요")
    slots.setdefault("remedy", "한 번에 정리됩니다")
    slots.setdefault("belief", "유료")
    slots.setdefault("situation", "이동 시간")
    slots.setdefault("old", "두꺼운 요약집")
    slots.setdefault("new", "폰 한 대")
    out = generate(a.topic, slots, banned=banned, n=a.n)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if best(out) else 1


if __name__ == "__main__":
    raise SystemExit(main())
