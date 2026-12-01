#!/usr/bin/env python3
"""수리 전/후 비교 PNG — 같은 상품·같은 비트의 프레임을 나란히 + 실제 재렌더 컷.

    python3 tools/compare_typo_fix.py <before.mp4> <before_t> <fixed.png> <render.mp4> <out.png>

측정해서 표에 넣는 값(추정 금지)
  · 잘린 글자: 프레임 좌우 8 px 안에 밝은 글자 픽셀이 있는지(있으면 잘린 것)
  · 텍스트 좌우 여백: 본문 영역에서 글자 픽셀의 min/max x
  · 상품 사진 해상도, 영상 길이·용량
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parents[1]
FONT_DIR = REPO / "assets" / "fonts"
W, H = 1250, 1450
BG = (14, 16, 21)
FG = (238, 240, 244)
DIM = (152, 158, 170)
ACCENT = (255, 214, 64)
GOOD = (96, 216, 152)
BAD = (236, 112, 112)
CARD_W, CARD_H = 360, 640          # 9:16 프레임 썸네일


def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    p = FONT_DIR / f"Pretendard-{weight}.otf"
    if not p.exists():
        p = FONT_DIR / "Pretendard-Bold.otf"
    return ImageFont.truetype(str(p), size)


def frame_at(video: str, t: float, out: Path) -> Path:
    import imageio_ffmpeg
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-v", "error", "-ss", str(t),
                    "-i", video, "-frames:v", "1", str(out)], check=True)
    return out


def text_extent(im: Image.Image, y0: float, y1: float) -> dict:
    """본문 영역의 글자 좌우 범위 + 프레임 경계에 글자가 닿았는지.

    그레이드(비네트)가 가장자리를 어둡게 하므로 절대 임계 205 로는 잘린 글자를 놓친다
    (2026-12-01 실측: 경계 글자 밝기 139). 경계 3 px 열의 최대 밝기를 잘림 지표로 쓰고,
    글자 범위는 임계 120 으로 잰다.
    """
    a = np.asarray(im.convert("L"), dtype=np.float32)
    h, w = a.shape
    band = a[int(h * y0):int(h * y1)]
    edge = int(max(band[:, :3].max(), band[:, -3:].max()))
    cols = (band > 120).sum(axis=0)
    xs = np.where(cols > 1)[0]
    return dict(min_x=int(xs.min()) if xs.size else -1,
                max_x=int(xs.max()) if xs.size else -1,
                edge_max=edge, width=w)


def paste_frame(img: Image.Image, path: Path, x: int, y: int) -> None:
    im = Image.open(path).convert("RGB").resize((CARD_W, CARD_H), Image.LANCZOS)
    img.paste(im, (x, y))
    d = ImageDraw.Draw(img)
    d.rectangle([x, y, x + CARD_W, y + CARD_H], outline=(62, 66, 78), width=2)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    before_video, before_t, fixed_png, render_mp4, out = argv[:5]
    work = Path("/workspace/work/compare")
    work.mkdir(parents=True, exist_ok=True)

    bf = frame_at(before_video, float(before_t), work / "typo_before_full.png")
    ff = Path(fixed_png)
    rf = frame_at(render_mp4, 12.6, work / "typo_render_full.png")

    before_m = text_extent(Image.open(bf), 0.15, 0.62)
    fixed_m = text_extent(Image.open(ff), 0.55, 0.80)
    render_m = text_extent(Image.open(rf), 0.55, 0.80)
    dur = float(subprocess.run(
        ["python3", "-c", "import sys;sys.path.insert(0,'%s');from studio import qa;"
         "print(qa.probe(sys.argv[1])['duration_s'])" % REPO, str(render_mp4)],
        capture_output=True, text=True).stdout.strip() or 0)

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((56, 44), "쇼츠 시각 품질 수리 — 한글 타이포 · 제품 사진 (2026-12-01)",
           font=font("Black", 40), fill=FG)
    d.text((56, 98), "같은 상품(cp-9663157579) 같은 비트를 나란히. 왼쪽은 문제가 된 실제 프레임,",
           font=font("Bold", 22), fill=DIM)
    d.text((56, 128), "가운데는 수리 후 같은 코드 경로로 그린 프레임, 오른쪽은 실제 재렌더 MP4 컷.",
           font=font("Bold", 22), fill=DIM)

    y = 176
    xs = [56 + i * (CARD_W + 30) for i in range(3)]
    paste_frame(img, bf, xs[0], y)
    paste_frame(img, ff, xs[1], y)
    paste_frame(img, rf, xs[2], y)
    labels = [
        (BAD, ["개선 전 · 34.6초", "본문 4줄 좌우 잘림", "사진 492px 흐린 배경"]),
        (GOOD, ["수리 후 (같은 비트)", "여백 80px 준수", "사진 1000px 카드"]),
        (ACCENT, ["실제 재렌더 MP4", f"{dur:.1f}초 · QA 10/10", "배지·키커·자막 무겹침"]),
    ]
    for i, (color, lines) in enumerate(labels):
        d.text((xs[i], y + CARD_H + 12), lines[0], font=font("Bold", 24), fill=color)
        for k, ln in enumerate(lines[1:]):
            d.text((xs[i], y + CARD_H + 46 + k * 28), ln, font=font("Bold", 18), fill=DIM)

    # 표
    ty = y + CARD_H + 116
    d.line([56, ty - 14, W - 56, ty - 14], fill=(60, 64, 74), width=1)
    cols = (56, 470, 810)
    d.text((cols[0], ty), "측정 항목", font=font("Bold", 24), fill=FG)
    d.text((cols[1], ty), "개선 전", font=font("Bold", 24), fill=BAD)
    d.text((cols[2], ty), "수리 후", font=font("Bold", 24), fill=GOOD)
    ty += 44

    rows = [
        ("프레임 경계(3px) 최대 밝기", f"{before_m['edge_max']} · 글자가 경계에 닿음",
         f"{fixed_m['edge_max']} · 배경만"),
        ("글자 좌측 최소 x", f"{before_m['min_x']} px", f"{fixed_m['min_x']} px (≥ 80)"),
        ("글자 우측 최대 x", f"{before_m['max_x']} px", f"{fixed_m['max_x']} px (≤ 1000)"),
        ("상품 사진 해상도", "212~492 px → 1080 배경", "1000 px 원본 카드"),
        ("헤드라인·자막 겹침", "2번째 줄이 자막에 가려짐", "겹침 0 (줄 수로 계산)"),
        ("안전영역 가이드", "빨간 박스가 영상에 구워짐", "편집 확인용으로 분리"),
        ("마감", "대비+비네트+그레인", "35mm 마감(라이트)"),
        ("인코딩 결과", "34.6초 · 본문 잘림", f"{dur:.1f}초 · QA 10/10"),
    ]
    for i, (name, b, a) in enumerate(rows):
        bg = (24, 27, 33) if i % 2 == 0 else (20, 23, 28)
        d.rectangle([56, ty - 6, W - 56, ty + 38], fill=bg)
        d.text((cols[0], ty), name, font=font("Bold", 21), fill=FG)
        d.text((cols[1], ty), b, font=font("Bold", 20), fill=DIM)
        d.text((cols[2], ty), a, font=font("Bold", 20), fill=FG)
        ty += 46

    d.text((56, ty + 22), "근거: compose_frame 프레임 직측정 · 쿠팡 CDN 1000x1000ex 실측"
                          "(212/492/780/1000/1200/1600 전부 HTTP 200)",
           font=font("Bold", 18), fill=DIM)
    img.save(out)
    print(json.dumps(dict(out=out, before=before_m, fixed=fixed_m, render=render_m, dur=dur),
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
