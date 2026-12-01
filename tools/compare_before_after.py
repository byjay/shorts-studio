#!/usr/bin/env python3
"""개선 전/후 비교 이미지 — 오늘(2026-12-01) 소스 반영 전후를 프레임·표로 나란히.

    python3 tools/compare_before_after.py <before_video> <after_video> <out.png>
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parents[1]
FONT_DIR = REPO / "assets" / "fonts"
W, H = 1500, 1700
BG = (16, 18, 22)
FG = (238, 240, 244)
DIM = (150, 156, 168)
ACCENT = (255, 214, 64)
GOOD = (90, 214, 148)
BAD = (232, 110, 110)


def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    path = FONT_DIR / f"Pretendard-{weight}.otf"
    if not path.exists():                 # 이 저장소에는 Black·Bold 두 웨이트만 들어 있다
        path = FONT_DIR / "Pretendard-Bold.otf"
    return ImageFont.truetype(str(path), size)


def frame(video: str, at: float, out: Path) -> Path:
    import imageio_ffmpeg

    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-v", "error", "-ss", str(at),
                    "-i", video, "-frames:v", "1", "-vf", "scale=270:480", str(out)], check=True)
    return out


def text(d: ImageDraw.ImageDraw, xy, s: str, *, weight="Regular", size=26, fill=FG):
    d.text(xy, s, font=font(weight, size), fill=fill)


def wrap(s: str, f: ImageFont.FreeTypeFont, width: int) -> list[str]:
    """열 너비에 맞춰 줄바꿈(한국어는 글자 단위로도 끊는다)."""
    lines, cur = [], ""
    for ch in str(s):
        if f.getlength(cur + ch) > width and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


ROWS = [
    ("상품 소스", "work/product_db_1000 (1,059건, 제휴 링크·사진 없음)",
     "오늘 수집 15건 (partners 웹에서 실제 단축링크·썸네일 발급)"),
    ("링크", "쿠팡 검색 URL (제휴 추적 불가)",
     "link.coupang.com 제휴 단축링크 → go.codeb.app/cp-… (302 확인)"),
    ("실물 사진", "없음 — 텍스트 카드만 (photo_source=none)",
     "쿠팡 썸네일 492px 다운로드 → 카드 배경 (photo_source=crawled)"),
    ("대본 엔진", "claude-sonnet-4-5 은퇴(HTTP 404) → 무료 flash API 폴백",
     "claude-opus-5-5 복구 → primary:claude (실호출 검증)"),
    ("키워드·태그", "고정 3개 (살림템·쿠팡추천·카테고리)",
     "검색의도·리뷰 포인트 분석 → 태그 8~12개 + 훅 각도 반영"),
    ("음성", "EdgeEngine 단일 음성(InJoon +8%)",
     "AI 보이스 6프리셋(3음성×속도·음높이) 카테고리별 배정 — 6/6 합성 검증"),
    ("영상 길이", "40.6 ~ 56.9초 (비트 28초보다 김)",
     "30.3 ~ 38.2초 (비트 길이에 맞춰 내레이션 압축)"),
    ("품질검사", "QA 10항목 통과 후 적재",
     "QA 10항목 + 대가성·기준일·AI 고지 게이트 — 실패 1건 실제 출고 차단"),
    ("발행", "채널 배정 없음(수동)",
     "채널당 하루 2편 라운드로빈 배정 기록(channel_plan.json)"),
]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    before, after, out = argv[0], argv[1], argv[2]
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    text(d, (48, 40), "쇼츠 공장 개선 전 / 후 (2026-12-01)", weight="Black", size=44)
    text(d, (48, 100), "왼쪽: 11-30~12-01 01:2x 배치   ·   오른쪽: 오늘 12-01 11:3x~11:5x 배치", size=24, fill=DIM)

    bf = frame(before, 2.0, Path("/workspace/work/compare/before.png"))
    af = frame(after, 2.0, Path("/workspace/work/compare/after.png"))
    for i, (p, label, sub) in enumerate(((bf, "개선 전", "cp-p0082 · 56.9초 · 사진 없음 · 3층 폴백 대본"),
                                        (af, "개선 후", "cp-9663157579 · 34.6초 · 실물 사진 · Claude 대본"))):
        x = 48 + i * 720
        im = Image.open(p).convert("RGB")
        img.paste(im, (x, 160))
        d.rectangle([x, 160, x + im.width, 160 + im.height], outline=(70, 74, 84), width=2)
        text(d, (x, 650), label, weight="Bold", size=32, fill=ACCENT if i else DIM)
        text(d, (x, 692), sub, size=24, fill=DIM)

    y = 760
    d.line([48, y - 16, W - 48, y - 16], fill=(60, 64, 74), width=1)
    text(d, (48, y), "항목", weight="Bold", size=26)
    text(d, (330, y), "개선 전", weight="Bold", size=26, fill=DIM)
    text(d, (900, y), "개선 후(오늘 소스 반영)", weight="Bold", size=26, fill=GOOD)
    y += 46
    fb, fbg, fa = font("Bold", 22), font("Bold", 20), font("Bold", 20)
    for idx, (name, b, a) in enumerate(ROWS):
        bl, al = wrap(b, fbg, 500), wrap(a, fa, 560)
        rh = max(len(bl), len(al), 1) * 30 + 26
        d.rectangle([48, y - 6, W - 48, y + rh - 10],
                    fill=(24, 27, 33) if idx % 2 == 0 else (20, 23, 28))
        text(d, (60, y), name, weight="Bold", size=22)
        for i, ln in enumerate(bl):
            d.text((320, y + i * 30), ln, font=fbg, fill=DIM)
        for i, ln in enumerate(al):
            d.text((860, y + i * 30), ln, font=fa, fill=FG)
        y += rh

    text(d, (48, H - 56), "근거: state/factory/queue.json · 차단된 1건(cp-7232503577 재렌더) · 업로드는 채널 세션 부재로 NEEDS_SESSION",
         size=20, fill=DIM)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    print(json.dumps({"out": str(out), "size": img.size}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
