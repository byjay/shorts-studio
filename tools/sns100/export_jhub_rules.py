#!/usr/bin/env python3
"""J-Hub(`byjay/gisablog` `blog/dash/data/sns_rules.json`)용 룰 현황 내보내기.

`studio/sns_viral_rules.py`가 유일한 원본이다. 이 스크립트는 그 모듈을 읽어 JSON만 만든다
(사람이 손으로 수치를 적지 않는다 — 규칙·표본 수가 코드와 어긋나지 않게).
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1] if (ROOT.parents[1] / "studio").exists() else Path("/workspace/repos/shorts-studio")
sys.path.insert(0, str(REPO))

from studio import sns_viral_rules as V  # noqa: E402

KST = timezone(timedelta(hours=9))
OUT = Path("/workspace/repos/gisablog/blog/dash/data/sns_rules.json")

LABEL = {"threads": "스레드", "instagram_reels": "인스타 릴스", "blog": "블로그(네이버)", "common": "공통"}
KEY_FINDING = {
    "threads": "좋아요 최고 = 목록·숫자(중위 318, n=4) · 답글 최고 = 질문·도움 요청(답글/좋아요 1.08, n=4) · 첫 줄 질문은 역효과(3 vs 50)",
    "instagram_reels": "길이 중위 36초(18~92, n=42) · 48%가 N가지/BEST · CTA는 댓글 6건 > 저장 2건 > 공유 0건",
    "blog": "상위 5위 제목 중위 37자 · 숫자 57% · 추천/정리 48% · 연도 0/67 · 괄호 12%(하위 41%)",
    "common": "확인하지 않은 수치·순위는 쓰지 않는다(표시광고법)",
}


def main() -> None:
    plats = []
    for pid in ("threads", "instagram_reels", "blog", "common"):
        rs = [r for r in V.RULES if r.platform == pid]
        plats.append(dict(
            id=pid, label=LABEL[pid], rules=len(rs),
            enforced=sum(1 for r in rs if r.enforced),
            measured=sum(1 for r in rs if r.grade == V.GRADE_MEASURED),
            key=KEY_FINDING[pid],
        ))
    data = dict(
        version=1,
        updated_at=datetime.now(KST).replace(microsecond=0).isoformat(),
        research=dict(
            doc="repos/shorts-studio/docs/SNS_VIRAL_RESEARCH_100.md",
            code="repos/shorts-studio/studio/sns_viral_rules.py",
            collected_at=V.COLLECTED_AT,
            sources=V.COLLECTED,
            crosscheck=dict(accounts=5, claims=10, unanimous=3, unanimous_but_wrong=1,
                            note="5계정 만장일치 3건 중 1건(릴스 길이>30초)이 실측과 반대 — 실측이 기준"),
        ),
        platforms=plats,
        totals=dict(rules=len(V.RULES), enforced=sum(1 for r in V.RULES if r.enforced)),
        rules=[dict(r.as_dict(), label=LABEL[r.platform]) for r in V.RULES],
        gaps=[
            "인스타 릴스 개별 permalink·좋아요·조회수: 계정 정지(checkpoint)·비로그인 차단 (캡션·길이만 수집)",
            "스레드 팔로워 수·답글 텍스트: 검색 DOM에 없음 (게시물 상세 순회 필요)",
            "블로그 본문·이미지 수·공감: 검색 HTML에 없음",
            "티스토리: 네이버 VIEW 검색 결과 0건 (별도 수집 경로 필요)",
        ],
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {OUT} ({len(data['rules'])} rules, enforced {data['totals']['enforced']})")


if __name__ == "__main__":
    main()
