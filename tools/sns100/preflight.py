#!/usr/bin/env python3
"""발행 직전 검사 CLI — 홍보 자동화 엔진·예약 작업이 부르는 단일 창구.

    python3 tools/sns100/preflight.py threads --text "첫 줄\n본문\n마지막 질문"
    python3 tools/sns100/preflight.py reels  --caption "..." [--affiliate]
    python3 tools/sns100/preflight.py blog   --title "..." 
    python3 tools/sns100/preflight.py rules            # 규칙 표(마크다운)

출력은 JSON 한 덩어리. 위반(violations)이 있으면 종료 코드 1 → 발행 큐에 못 넣는다.
경고(warnings)만 있으면 0으로 통과하되 경고를 함께 남긴다(근거 약한 규칙은 막지 않는다).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]      # tools/sns100/preflight.py → 저장소 루트
if not (REPO / "studio").exists():              # 다른 위치에서 복사돼 돌 때의 안전망
    REPO = Path("/workspace/repos/shorts-studio")
sys.path.insert(0, str(REPO))

from studio import sns_viral_rules as V  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="전 SNS 발행 전 검사")
    sub = ap.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("threads")
    t.add_argument("--text", required=True, help="스레드 본문(줄바꿈 포함)")

    r = sub.add_parser("reels")
    r.add_argument("--caption", required=True)
    r.add_argument("--affiliate", action="store_true")

    b = sub.add_parser("blog")
    b.add_argument("--title", required=True)

    sub.add_parser("rules")
    args = ap.parse_args()

    if args.cmd == "rules":
        print(V.rules_table())
        return 0
    if args.cmd == "threads":
        out = V.audit_threads_post(args.text)
    elif args.cmd == "reels":
        out = V.audit_reels_caption(args.caption, affiliate=args.affiliate)
    else:
        out = V.audit_blog_title(args.title)

    print(json.dumps(dict(platform=args.cmd, **out), ensure_ascii=False, indent=1))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
