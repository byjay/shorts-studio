#!/usr/bin/env python3
"""전 SNS 100+ 소스 통계 — 스레드/인스타 릴스/블로그/유튜브.

입력: naver_blog.json, threads.jsonl, insta.jsonl, youtube_set.json
출력: stats.json(기계 판독용), digest.md(교차검증 입력), report.txt(사람용 요약)

원칙: 표본 수(n)를 항상 같이 낸다. n<5 패턴은 '참고'로만 표시.
"""
from __future__ import annotations

import json
import re
import statistics as st
from pathlib import Path

ROOT = Path(__file__).parent


def load() -> dict:
    naver = json.loads((ROOT / "naver_blog.json").read_text(encoding="utf-8"))
    threads = [json.loads(l) for l in (ROOT / "threads.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    insta = [json.loads(l) for l in (ROOT / "insta.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    yt = json.loads((ROOT / "youtube_set.json").read_text(encoding="utf-8"))
    return dict(naver=naver, threads=threads, insta=insta, youtube=yt)


# ---------------------------------------------------------------- 스레드
def threads_pattern(text: str) -> str:
    t = text or ""
    if re.search(r"(합격|받았다|따고|취득|인증|합격\.\.)", t) and re.search(r"(자격증|면접|시험|수업)", t):
        return "합격·인증 자랑"
    if re.search(r"(뭐임\?|있어\?|어때\?|나요\?|까\?|해\?|누구|계시나요|알려 ?주세요|빌어주라|공유 ?좀)", t):
        return "질문·도움 요청"
    if re.search(r"(다들|나만|혹시|너넨|국룰|하지 않|그런 거 아니지)", t):
        return "공감·동조 유도"
    if re.search(r"(\d+\s*(가지|개|원칙|번)|\d\)|BEST|TOP)", t):
        return "목록·숫자"
    if re.search(r"(래|더라|임|함|됨|했음|았음|었음|단다)", t):
        return "경험 단정·정보"
    return "기타"


def threads_stats(rows: list[dict]) -> dict:
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(threads_pattern(r.get("text")), []).append(r)
    out = {}
    for k, rs in groups.items():
        likes = [r["likes"] for r in rs if isinstance(r.get("likes"), (int, float))]
        reps = [r["replies"] for r in rs if isinstance(r.get("replies"), (int, float))]
        ratios = [r["replies"] / r["likes"] for r in rs
                  if isinstance(r.get("likes"), (int, float)) and r["likes"] and isinstance(r.get("replies"), (int, float))]
        out[k] = dict(n=len(rs),
                      median_likes=st.median(likes) if likes else None,
                      median_replies=st.median(reps) if reps else None,
                      median_reply_ratio=round(st.median(ratios), 2) if ratios else None,
                      examples=[dict(a=r["author"], url=r["url"], likes=r.get("likes"), replies=r.get("replies")) for r in rs[:3]])
    # 답글 비율 상위(질문·답글 유도 효과)
    return out


# ---------------------------------------------------------------- 블로그
TITLE_PATTERNS = {
    "숫자(N가지·N개·가격)": r"(\d+\s*(가지|개|종|원|위|년|차)|BEST|TOP)",
    "괄호·대괄호": r"[\[\(【]",
    "연도(2025/2026)": r"20(2[4-6])",
    "손실회피(후회·안 사면·모르고)": r"(후회|안 ?사면|모르고|모르는|실패)",
    "추천·정리·모음": r"(추천|정리|모음|총정리|리스트)",
    "브랜드(다이소·쿠팡)": r"(다이소|쿠팡)",
    "비교·차이": r"(비교|차이|vs|VS)",
    "질문형": r"(까\?|나요\?|\?$)",
    "체험·후기(내돈내산)": r"(내돈내산|써보|사용기|후기|실사용)",
}


def naver_stats(rows: list[dict]) -> dict:
    top = [r for r in rows if r["rank"] <= 5]
    rest = [r for r in rows if r["rank"] > 5]
    res = {}
    for name, pat in TITLE_PATTERNS.items():
        a = sum(1 for r in top if re.search(pat, r["title"]))
        b = sum(1 for r in rest if re.search(pat, r["title"]))
        res[name] = dict(top=a, top_n=len(top), rest=b, rest_n=len(rest),
                         top_rate=round(a / len(top), 2) if top else None,
                         rest_rate=round(b / len(rest), 2) if rest else None)
    lens_top = [len(r["title"]) for r in top]
    lens_rest = [len(r["title"]) for r in rest]
    res["_title_len"] = dict(top_median=st.median(lens_top) if lens_top else None,
                            rest_median=st.median(lens_rest) if lens_rest else None)
    return res


# ---------------------------------------------------------------- 릴스
INSTA_CTA = {
    "저장 유도": r"저장",
    "댓글 유도": r"(댓글|아무말|아무 ?댓글|남겨)",
    "숫자 목록(BEST N·N가지)": r"(\d+\s*(가지|개)|BEST|TOP)",
    "1인칭 실사용": r"(제가|저는|저희|직접|내가)",
    "조건 제시(자취생·신혼)": r"(자취|신혼|원룸|대학생|직장인)",
    "손실회피·경고": r"(후회|모르는|안 사|따지마|꽤|실패)",
}


def insta_stats(rows: list[dict]) -> dict:
    res = {}
    for name, pat in INSTA_CTA.items():
        hits = [r for r in rows if re.search(pat, r["caption"])]
        res[name] = dict(n=len(hits), rate=round(len(hits) / len(rows), 2), examples=[h["caption"][:60] for h in hits[:2]])
    secs = []
    for r in rows:
        m = re.match(r"(\d+):(\d+)", r.get("duration") or "")
        if m:
            secs.append(int(m.group(1)) * 60 + int(m.group(2)))
    res["_duration"] = dict(n=len(secs), median_s=st.median(secs) if secs else None,
                            min_s=min(secs) if secs else None, max_s=max(secs) if secs else None)
    return res


# ---------------------------------------------------------------- 유튜브
YT_PATTERNS = {
    "숫자(N가지)": r"\d+\s*(가지|개|위)",
    "손실회피": r"(후회|안 ?사면|모르고)",
    "비교·검증": r"(비교|검증|실측|차이)",
    "질문형": r"(\?|까\?)",
    "모음·정리": r"(모음|정리|총정리|몰아보기)",
}


def youtube_stats(rows: list[dict]) -> dict:
    views = [r["views"] for r in rows if r.get("views")]
    med = st.median(views) if views else 0
    res = {}
    for name, pat in YT_PATTERNS.items():
        hit = [r["views"] for r in rows if r.get("views") and re.search(pat, r["title"])]
        res[name] = dict(n=len(hit), median_views=int(st.median(hit)) if hit else None,
                         multiple=round(st.median(hit) / med, 2) if hit else None)
    res["_all"] = dict(n=len(views), median_views=int(med) if views else None,
                       max_views=max(views) if views else None)
    return res


def main() -> None:
    d = load()
    stats = dict(
        counts=dict(naver_blog=len(d["naver"]), threads=len(d["threads"]),
                    instagram_reel=len(d["insta"]), youtube=len(d["youtube"]),
                    total=len(d["naver"]) + len(d["threads"]) + len(d["insta"]) + len(d["youtube"])),
        threads=threads_stats(d["threads"]),
        naver=naver_stats(d["naver"]),
        insta=insta_stats(d["insta"]),
        youtube=youtube_stats(d["youtube"]),
    )
    (ROOT / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")

    # 교차검증용 다이제스트(소스 원문 요약) — 100개 이상 실제 제목/훅을 그대로 넣는다
    lines = ["# 전 SNS 100+ 소스 다이제스트 (2026-11-30 수집)", ""]
    lines.append(f"총 {stats['counts']['total']}개: 블로그 {len(d['naver'])} · 스레드 {len(d['threads'])} · 릴스 {len(d['insta'])} · 유튜브 {len(d['youtube'])}")
    lines.append("\n## 스레드 (URL/좋아요/답글/리포스트/본문)")
    for r in d["threads"]:
        lines.append(f"- @{r['author']} L{r.get('likes')} R{r.get('replies')} RP{r.get('reposts')} | {r['text'][:160]} | {r['url']}")
    lines.append("\n## 인스타 릴스 (게시자/캡션/길이)")
    for r in d["insta"]:
        lines.append(f"- {r['author']} | {r['caption']} | {r['duration']}")
    lines.append("\n## 네이버 블로그 검색 상위(순위/블로그/제목)")
    for r in d["naver"]:
        lines.append(f"- [{r['keyword']} #{r['rank']}] {r['blog_name']} | {r['title']} | {r['url']}")
    lines.append("\n## 유튜브 상위(조회/제목/URL)")
    for r in d["youtube"]:
        lines.append(f"- {r.get('views')} | {r['title'][:90]} | {r['url']}")
    (ROOT / "digest.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(stats["counts"], ensure_ascii=False))
    print("stats.json / digest.md written")


if __name__ == "__main__":
    main()
