"""한국어 대본·자막 문장 검수 — 맞춤법·띄어쓰기·단위 표기·구어체 호흡.

왜 필요한가
-----------
대본은 그대로 화면 자막이 된다. `몇일`·`되요` 같은 오탈자나 `2 개`처럼 단위가
떨어진 표기는 한 줄만 있어도 영상이 싸구려로 읽힌다. 이 모듈은 **규칙으로 확실히
고칠 수 있는 것만** 고치고, 판단이 필요한 것(조사 선택·문맥)은 `check()` 에 남겨
모델·사람이 보게 한다. 값을 만들지 않는다 — 숫자·단위는 원문 그대로 둔다.

세 가지 일
1) `normalize(text)`  : 오탈자·띄어쓰기·단위·문장부호를 결정적으로 교정한다.
2) `check(text)`      : 기계가 고치지 못한 위험 신호를 위반 목록으로 돌려준다.
3) `with_breath(text)`: TTS가 숨을 쉬도록 절 경계에 쉼표를 넣는다(뜻은 그대로).
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------- 1) 원문 교정
#: (정규식, 바꿀 말, 설명). **확실한 것만** 넣는다 — 문맥이 필요한 것은 넣지 않는다.
FIXES: tuple[tuple[str, str, str], ...] = (
    (r"몇일", "며칠", "며칠"),
    (r"오랫만", "오랜만", "오랜만"),
    (r"금새", "금세", "금세"),
    (r"웬지", "왠지", "왠지"),
    (r"역활", "역할", "역할"),
    (r"예기", "얘기", "얘기"),
    (r"설겆이", "설거지", "설거지"),
    (r"어의없", "어이없", "어이없"),
    (r"담궈", "담가", "담가"),
    (r"안되(?![는었겠])", "안 돼", "안 돼"),
    (r"되요", "돼요", "돼요"),
    (r"그데", "근데", "근데"),
    (r"않하고", "안 하고", "안 하고"),
    (r"할께", "할게", "할게"),
    (r"갈께", "갈게", "갈게"),
    (r"살껄", "살걸", "살걸"),
    (r"(\d)\s*(원|개|입|매|장|팩|병|봉|정|회|초|분|시간|명|위|ml|mL|g|kg|cm|mm|m|L|l|w|W|%|프로)",
     r"\1\2", "숫자·단위는 붙여 쓴다"),
    (r"([가-힣])수\s+(있|없)", r"\1 수 \2", "의존명사 '수'는 띄어 쓴다"),
    (r"([가-힣])거\s+(같)", r"\1 거 \2", "의존명사 '거'는 띄어 쓴다"),
    (r"([가-힣])줄\s+(알)", r"\1 줄 \2", "의존명사 '줄'은 띄어 쓴다"),
    (r"([가-힣])데\s+(비해|반해)", r"\1 데 \2", "의존명사 '데'는 띄어 쓴다"),
    (r"\s+([,.!?])", r"\1", "문장부호 앞 공백 제거"),
    (r"([,.!?])([가-힣A-Za-z])", r"\1 \2", "문장부호 뒤 한 칸"),
    (r"\.{3,}", "…", "말줄임표"),
    (r"[ \t]{2,}", " ", "중복 공백"),
)

#: 숫자+원 표기는 천 단위 쉼표를 넣는다(가격은 화면에서 바로 읽혀야 한다).
_PRICE = re.compile(r"(?<![\d,])(\d{4,})(?=\s*원)")
_QUOTE = re.compile(r"^[\"'“”‘’\s]+|[\"'“”‘’\s]+$")


def arrow_to_speech(text: str) -> str:
    """'A → B' 를 'A에서 B로 바뀌었습니다' 로 — 말로 읽히게."""
    def _sub(m):
        a = m.group(1).strip(" ,.")
        b = m.group(2).strip(" ,.")
        return f"예전엔 {a}, 이제는 {b}"
    out = re.sub(r"([^→.!?]+?)\s*→\s*([^→.!?]+)", _sub, str(text or ""))
    return out


def normalize(text: str) -> str:
    """오탈자·띄어쓰기·단위·문장부호 교정. 문장 내용은 바꾸지 않는다."""
    out = arrow_to_speech(str(text or ""))
    for pat, rep, _note in FIXES:
        out = re.sub(pat, rep, out)
    out = _PRICE.sub(lambda m: f"{int(m.group(1)):,}", out)
    out = re.sub(r"\s+", " ", out).strip()
    if out and out[0] in "\"'“”‘’":
        out = _QUOTE.sub("", out)
    return out


def normalize_beats(beats: list[dict], *keys: str) -> list[dict]:
    """비트 목록의 지정 필드(text/headline/emphasis…)를 교정해 돌려준다."""
    keys = keys or ("text", "headline", "popup")
    out = []
    for beat in beats:
        b = dict(beat)
        for k in keys:
            if isinstance(b.get(k), str):
                b[k] = normalize(arrow_to_speech(b[k]))
            elif isinstance(b.get(k), list):
                b[k] = [normalize(str(x)) for x in b[k] if str(x).strip()]
        out.append(b)
    return out


# ---------------------------------------------------------------- 2) 검수
_SUSPECT = (
    (re.compile(r"(?<![가-힣])(되|돼)요"), "되/돼 표기 확인"),
    (re.compile(r"\s[,.]"), "문장부호 앞 공백"),
    (re.compile(r"\s{2,}"), "중복 공백"),
    (re.compile(r"\d\s+(원|개|ml|g|kg|cm|mm|%)"), "숫자와 단위가 떨어짐"),
    (re.compile(r"(원|개|ml|g)\s+(원|개|ml|g)"), "단위 중복"),
    (re.compile(r"[가-힣]{2,}\s+[가-힣]{1,2}(은|는|이|가|을|를)\s+[가-힣]{1,2}(은|는|이|가|을|를)"),
     "조사 반복 — 문장이 끊겼는지 확인"),
    (re.compile(r"(정말|진짜|너무|완전)\s+\1"), "같은 부사 반복"),
    (re.compile(r"[\u3131-\u318E]"), "낱자(ㄱ~ㅎ)가 섞임"),
)


def check(text: str) -> list[str]:
    """기계가 고치지 못한 위험 신호 — 비었으면 통과."""
    out: list[str] = []
    s = str(text or "")
    if not s.strip():
        return ["빈 문장"]
    if s != s.strip():
        out.append("앞뒤 공백")
    for pat, note in _SUSPECT:
        if pat.search(s):
            out.append(note)
    if s and s[-1] not in ".!?…":
        out.append("문장 끝 부호 없음 — 자막에서 끊겨 보인다")
    if len(s) > 70:
        out.append(f"한 문장 {len(s)}자 — 자막 2줄을 넘는다")
    return out


# ---------------------------------------------------------------- 3) 호흡
_CLAUSE_END = ("고", "서", "면", "는데", "니까", "지만", "며", "려고", "다가",
               "면서", "어서", "아서", "든지", "거나")


def with_breath(text: str, *, min_chars: int = 22, max_commas: int = 3) -> str:
    """TTS가 자연스럽게 끊어 읽도록 절 경계에 쉼표를 넣는다(뜻·어순은 그대로).

    edge-tts 는 SSML 휴지를 받지 않는다. 그래서 '쉼'은 문장부호로만 만들 수 있다.
    너무 짧은 문장은 건드리지 않고, 한 문장에 쉼표를 최대 `max_commas` 개까지만 넣는다.
    """
    text = normalize(text)
    if len(text) < min_chars or "," in text:
        return text
    words = text.split()
    out: list[str] = []
    added, run = 0, 0
    for i, w in enumerate(words):
        out.append(w)
        run += len(w) + 1
        nxt = words[i + 1] if i + 1 < len(words) else ""
        bare = w.rstrip(",.!?…")
        glue = ("나서", "나면", "보니", "보면", "있", "없", "싶", "자", "야", "도", "서")
        if (added < max_commas and run >= 14 and nxt and len(nxt) > 1
                and bare.endswith(_CLAUSE_END) and not nxt.startswith(glue)
                and not nxt.startswith(("그", "이", "저"))):
            # 마지막 단어나 문장 끝에는 쉼표를 넣지 않는다
            if i + 1 < len(words) - 1:
                out[-1] = bare + ","
                added += 1
                run = 0
    return " ".join(out)


def spoken(text: str) -> str:
    """딱딱한 문어체를 말하듯 바꾼다 — 확실한 어미만(내용은 그대로)."""
    out = normalize(text)
    for pat, rep in ((r"하십시오", "하세요"), (r"하였습니다", "했어요"),
                     (r"되었습니다", "됐어요"), (r"것입니다", "거예요"),
                     (r"입니다\.$", "이에요.")):
        out = re.sub(pat, rep, out)
    return out
