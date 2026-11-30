#!/usr/bin/env python3
"""8계정 중 연결된 5개 Gemini 키(designssir2~5, cstarfirst)로 같은 소스를 교차 검증.

각 계정에 (1) 수집 원문 다이제스트, (2) 판정할 주장 10개를 주고
TRUE/FALSE/INSUFFICIENT 로 답하게 한 뒤, 계정 간 일치도와 내 실측값 대조를 낸다.
계정마다 독립 세션(같은 프롬프트)이라 서로의 답을 보지 못한다.
"""
from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).parent
KEYS = Path("/workspace/work/gemini_keys.json")
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models"
MODEL = "gemini-flash-lite-latest"

CLAIMS = [
    ("T1", "스레드에서 첫 줄이 물음표로 끝나는 글의 답글 중위수가 그렇지 않은 글보다 높다."),
    ("T2", "스레드에서 '댓글/알려줘/공유' 같은 답글 유도 문구가 들어간 글의 답글 중위수가 그렇지 않은 글보다 높다."),
    ("T3", "스레드 좋아요 1,000 이상 글 3건 중 2건은 사진 중심 일상 글이다."),
    ("T4", "스레드에서 좋아요 중위수가 가장 높은 유형은 '목록·숫자' 또는 '합격·인증' 계열이다."),
    ("T5", "네이버 검색 상위 5위 안 글 중 제목에 숫자가 들어간 비율이 50% 이상이다."),
    ("T6", "네이버 상위 5위 글 제목의 중위 길이는 40자 이하이다."),
    ("T7", "인스타 릴스 캡션에서 '저장' 유도 문구가 '댓글' 유도 문구보다 많이 쓰였다."),
    ("T8", "인스타 릴스 캡션의 40% 이상이 'N가지/BEST' 숫자 목록을 쓴다."),
    ("T9", "인스타 릴스 길이 중위수는 30초를 넘는다."),
    ("T10", "유튜브 '손실회피' 제목이 전체 중위 조회의 3배 이상이라는 결론은 표본이 충분해 확정할 수 있다."),
]


def prompt(digest: str) -> str:
    claims = "\n".join(f"{cid}. {txt}" for cid, txt in CLAIMS)
    return f"""너는 SNS 바이럴 패턴 검증자다. 아래는 2026-11-30에 실제로 수집한 한국어 SNS 소스 원문이다
(블로그 검색 상위, 스레드 게시물과 좋아요/답글 수, 인스타 릴스 캡션과 길이, 유튜브 조회수).
다른 자료를 쓰지 말고, 오직 아래 원문만 근거로 판정하라. 원문에 없는 사실은 만들지 말고 INSUFFICIENT로 답하라.

[판정 규칙]
- TRUE: 원문을 세어 보면 주장이 성립한다.
- FALSE: 원문을 세어 보면 주장이 성립하지 않는다.
- INSUFFICIENT: 원문으로는 판정할 수 없거나, 표본이 너무 적어 확정할 수 없다.
- 각 항목에 근거가 된 소스 개수(n)와 짧은 이유를 적어라.

[판정할 주장]
{claims}

[출력 형식 — JSON만]
{{"verdicts":[{{"id":"T1","verdict":"TRUE|FALSE|INSUFFICIENT","n":숫자,"why":"한 문장"}}],
  "top_rules":[{{"rule":"작동 공식 한 문장","evidence":"근거 소스 1~2개 요약"}}],
  "rejected":[{{"claim":"원문으로 뒷받침되지 않는 흔한 주장","why":"왜 안 되는지"}}]}}

[수집 원문]
{digest}
"""


def call(key: str, text: str) -> dict:
    body = {
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 4096, "responseMimeType": "application/json"},
    }
    req = urllib.request.Request(
        f"{ENDPOINT}/{MODEL}:generateContent",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
        method="POST",
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            payload = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return dict(ok=False, code=e.code, msg=(e.read() or b"")[:300].decode("utf-8", "replace"), ms=int((time.time() - t0) * 1000))
    except (socket.timeout, TimeoutError):
        return dict(ok=False, code=None, msg="timeout", ms=int((time.time() - t0) * 1000))
    except Exception as e:  # noqa: BLE001
        return dict(ok=False, code=None, msg=str(e)[:300], ms=int((time.time() - t0) * 1000))
    try:
        txt = payload["candidates"][0]["content"]["parts"][0]["text"]
        data = json.loads(txt)
    except Exception as e:  # noqa: BLE001
        return dict(ok=False, code=200, msg=f"parse: {e}", raw=str(payload)[:300], ms=int((time.time() - t0) * 1000))
    return dict(ok=True, data=data, ms=int((time.time() - t0) * 1000),
                usage=payload.get("usageMetadata", {}))


def main() -> None:
    keys = json.loads(KEYS.read_text())
    digest = (ROOT / "digest.md").read_text(encoding="utf-8")
    text = prompt(digest)
    print(f"prompt chars={len(text)}")
    results = {}
    for email, key in keys.items():
        r = call(key, text)
        results[email] = r
        print(f"{email}: ok={r.get('ok')} ms={r.get('ms')} {'' if r.get('ok') else r.get('code')} {'' if r.get('ok') else r.get('msg')}")
        if r.get("ok"):
            v = {x["id"]: x["verdict"] for x in r["data"].get("verdicts", [])}
            print("   ", v)
    (ROOT / "crosscheck_gemini.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

    # 계정 간 일치도
    ok = {e: {x["id"]: x["verdict"] for x in r["data"].get("verdicts", [])} for e, r in results.items() if r.get("ok")}
    print(f"\n응답한 계정 {len(ok)}/{len(keys)}")
    agree = {}
    for cid, _ in CLAIMS:
        votes = [d.get(cid) for d in ok.values() if d.get(cid)]
        agree[cid] = dict(votes=dict(Counter(votes)), unanimous=len(set(votes)) == 1 if votes else False)
        print(cid, agree[cid])
    (ROOT / "crosscheck_agreement.json").write_text(json.dumps(agree, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
