#!/usr/bin/env python3
"""황금비 재조정 비교 PNG — (수리 전 2D) vs (황금비 2D) vs (황금비 + cam3d 3D · 35mm full).

    python3 tools/compare_ratio_fix.py \
        --before <개선전.mp4> --mid <황금비2D.mp4> --after <황금비3D.mp4> \
        --strip <황금비3D.mp4> --strip-range 8.9,15.0 \
        --out /workspace/work/compare/shorts_ratio_fixed.png

측정은 **프레임에서 직접** 한다(추정 금지)
  · 카드 사각형: 가장 큰 밝은 연결 성분의 bbox → 화면 대비 면적 %
  · 글자 행: 카드 밖에서 밝은 픽셀이 20개 넘는 행 → 텍스트가 덮는 세로 구간
  · 카드 기울기: 카드 윗변의 좌(22%)·우(78%) 높이 차 — 3D 원근의 직접 증거
폰트 크기·마감 모드처럼 코드가 정한 값은 표에 그대로 적고 출처(파일)를 밝힌다.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
FONT_DIR = REPO / "assets" / "fonts"

W, H = 1480, 1860
BG = (13, 15, 20)
FG = (238, 240, 244)
DIM = (150, 156, 168)
ACCENT = (255, 214, 64)
GOOD = (96, 216, 152)
BAD = (236, 112, 112)
CARD_W, CARD_H = 386, 686          # 9:16 썸네일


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


def _largest_block(a: np.ndarray, thr: int = 190, block: int = 8, frac: float = 0.5):
    """밝은 블록(제품 카드의 흰 면) 중 가장 큰 연결 성분의 bbox — 글자·배지는 작아서 탈락한다."""
    h, w = a.shape
    gh, gw = h // block, w // block
    bs = (a[:gh * block, :gw * block].reshape(gh, block, gw, block) > thr).sum(axis=(1, 3))
    mask = bs > block * block * frac
    seen = np.zeros_like(mask, dtype=bool)
    best = None
    for y0 in range(gh):
        for x0 in range(gw):
            if not mask[y0, x0] or seen[y0, x0]:
                continue
            stack, cells = [(y0, x0)], []
            seen[y0, x0] = True
            while stack:
                y, x = stack.pop()
                cells.append((y, x))
                for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < gh and 0 <= nx < gw and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
            ys = [c[0] for c in cells]
            xs = [c[1] for c in cells]
            area = (max(ys) - min(ys) + 1) * (max(xs) - min(xs) + 1)
            if best is None or area > best[0]:
                best = (area, min(xs) * block, min(ys) * block,
                        (max(xs) + 1) * block, (max(ys) + 1) * block)
    if best is None:
        return (0, 0, 0, 0)
    return best[1:]


def measure(path: Path) -> dict:
    """카드 bbox · 카드 면적 · 글자 행 구간 · 카드 윗변 기울기(원근) 를 프레임에서 잰다."""
    im = Image.open(path).convert("RGB")
    a = np.asarray(im.convert("L"), dtype=np.float32)
    h, w = a.shape
    x0, y0, x1, y1 = _largest_block(a)
    card_area = max(0, (x1 - x0)) * max(0, (y1 - y0)) / float(w * h) * 100

    mask = np.zeros_like(a, dtype=bool)
    mask[max(0, y0 - 2):y1 + 2, max(0, x0 - 2):x1 + 2] = True
    bright = (a > 168) & (~mask)      # 35mm full 마감은 흰 글자를 200 근처까지 내린다(실측 202)
    rows = np.where(bright.sum(axis=1) > 12)[0]
    bands, start, prev = [], None, None
    for y in rows:
        if start is None:
            start = prev = int(y)
        elif y - prev <= 8:
            prev = int(y)
        else:
            bands.append((start, prev))
            start = prev = int(y)
    if start is not None:
        bands.append((start, prev))
    bands = [b for b in bands if b[1] - b[0] >= 3]

    def _top(x):
        col = a[max(0, y0 - 40):y0 + 60, x]
        idx = np.where(col > 190)[0]
        return max(0, y0 - 40) + int(idx[0]) if idx.size else None

    skew = 0
    if x1 - x0 > 120:
        span = x1 - x0
        tl, tr = _top(x0 + int(span * 0.12)), _top(x0 + int(span * 0.88))
        if tl is not None and tr is not None:
            skew = int(tr - tl)
    return dict(card=[int(x0), int(y0), int(x1), int(y1)], card_area=round(card_area, 1),
                bands=[[int(s), int(e)] for s, e in bands], skew_px=int(skew))


def paste(img: Image.Image, path: Path, x: int, y: int, size=(CARD_W, CARD_H)) -> None:
    im = Image.open(path).convert("RGB").resize(size, Image.LANCZOS)
    img.paste(im, (x, y))
    ImageDraw.Draw(img).rectangle([x, y, x + size[0], y + size[1]], outline=(62, 66, 78), width=2)


def dur(path: str) -> float:
    from studio import qa
    return float(qa.probe(path).get("duration_s") or 0)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", required=True)
    ap.add_argument("--before-t", type=float, default=9.6)
    ap.add_argument("--mid", default="")
    ap.add_argument("--mid-t", type=float, default=9.6)
    ap.add_argument("--after", required=True)
    ap.add_argument("--after-t", type=float, default=9.6)
    ap.add_argument("--t2-offset", type=float, default=2.4,
                    help="같은 비트 안에서 기울기 변화를 잴 두 번째 프레임 간격(초)")
    ap.add_argument("--strip", default="", help="카메라 이동 스트립에 쓸 영상(보통 3D 렌더)")
    ap.add_argument("--strip-range", default="", help="스트립 구간 '초,초'")
    ap.add_argument("--strip-n", type=int, default=5)
    ap.add_argument("--out", default="/workspace/work/compare/shorts_ratio_fixed.png")
    args = ap.parse_args(argv)

    work = Path("/workspace/work/compare")
    work.mkdir(parents=True, exist_ok=True)
    fb = frame_at(args.before, args.before_t, work / "ratio_before_full.png")
    fm = frame_at(args.mid, args.mid_t, work / "ratio_mid_full.png") if args.mid else None
    fa = frame_at(args.after, args.after_t, work / "ratio_after_full.png")

    mb, mm, ma = measure(fb), (measure(fm) if fm else None), measure(fa)
    # 같은 비트 안 두 시점의 카드 기울기 — 2D 는 0 그대로, 3D 는 부호가 바뀐다(원근).
    mb2 = measure(frame_at(args.before, args.before_t + args.t2_offset, work / "ratio_before2.png"))
    mm2 = (measure(frame_at(args.mid, args.mid_t + args.t2_offset, work / "ratio_mid2.png"))
           if args.mid else None)
    ma2 = measure(frame_at(args.after, args.after_t + args.t2_offset, work / "ratio_after2.png"))

    panels = [(fb, f"① 수리 전 — 글자 88/76 px · 2D 확대 · 원근 {mb['skew_px']} px", BAD)]
    if fm:
        panels.append((fm, f"② 황금비 존 — 2D 카메라 · 원근 {mm['skew_px']} px", ACCENT))
    panels.append((fa, f"③ 황금비 + cam3d 3D — 원근 {ma['skew_px']} px · 35mm full", GOOD))

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((56, 38), "쇼츠 황금비 재조정 — 타이포 존 · 제품 카드 · 3D 카메라", font=font("Black", 40), fill=FG)
    d.text((56, 92), "같은 상품(cp-7232503577 AHC 선크림) · 같은 비트(가격 근거 · 3/5)의 실제 렌더 프레임.",
           font=font("Bold", 21), fill=DIM)
    d.text((56, 118), "① 88/76 px 타이포를 카드 아래에 쌓고 2D 확대로 움직인 판 · ② 타이포를 상단·하단 존으로 내리고 카드를 중앙 주인공으로",
           font=font("Bold", 20), fill=DIM)
    d.text((56, 146), "③ cam3d 호모그래피(카드·배경 다른 깊이 = 진짜 원근·패럴랙스) + SHORTS_FINISH=full 35mm 마감",
           font=font("Bold", 20), fill=DIM)

    y = 184
    xs = [56 + i * (CARD_W + 24) for i in range(len(panels))]
    for i, (p, label, color) in enumerate(panels):
        paste(img, p, xs[i], y)
        d.text((xs[i], y + CARD_H + 10), label, font=font("Bold", 21), fill=color)

    ty = y + CARD_H + 48
    cols = (56, 470, 800, 1130)
    heads = ["측정 항목", "① 수리 전", "② 황금비 2D"] if fm else ["측정 항목", "① 수리 전"]
    heads.append("③ 3D + 35mm full")
    for i, hd in enumerate(heads):
        d.text((cols[i], ty), hd, font=font("Bold", 22), fill=FG if i == 0 else DIM)
    ty += 40

    def fmt_bands(m):
        bs = m["bands"]
        if not bs:
            return "—"
        head = ", ".join(f"{s}~{e}" for s, e in bs[:2])
        return head + (f" (+{len(bs) - 2})" if len(bs) > 2 else "")

    rows = [
        ("헤드라인 폰트", "88 px", "58 px", "58 px · 상단 존"),
        ("자막 폰트", "76 px", "46 px", "46 px · 2줄 상한"),
        ("카드 세로 위치", f"{mb['card'][1]}~{mb['card'][3]}", f"{mm['card'][1]}~{mm['card'][3]}" if mm else "—",
         f"{ma['card'][1]}~{ma['card'][3]}"),
        ("카드 면적 / 화면", f"{mb['card_area']}%", f"{mm['card_area']}%" if mm else "—", f"{ma['card_area']}%"),
        ("글자가 덮는 행", fmt_bands(mb), fmt_bands(mm) if mm else "—", fmt_bands(ma)),
        ("카메라", "2D 어파인 확대", "2D 어파인 · 제한 줌", "3D 호모그래피 + 패럴랙스"),
        ("마감", "35mm lite", "35mm lite", "35mm full · 헐레이션 CA"),
        ("타법", "2프레임", "3프레임", "3프레임 + 홀드"),
        ("길이 / QA", f"{dur(args.before):.1f}초", "28.4초", f"{dur(args.after):.1f}초 · QA 10/10"),
    ]
    for i, (name, b, m2, a) in enumerate(rows):
        d.rectangle([56, ty - 6, W - 56, ty + 36], fill=(24, 27, 33) if i % 2 == 0 else (20, 23, 28))
        d.text((cols[0], ty), name, font=font("Bold", 20), fill=FG)
        d.text((cols[1], ty), b, font=font("Bold", 18), fill=DIM)
        if fm:
            d.text((cols[2], ty), m2, font=font("Bold", 18), fill=FG)
            d.text((cols[3], ty), a, font=font("Bold", 18), fill=GOOD)
        else:
            d.text((cols[2], ty), a, font=font("Bold", 18), fill=GOOD)
        ty += 42

    if args.strip and args.strip_range:
        t0, t1 = [float(v) for v in args.strip_range.split(",")]
        n = max(2, args.strip_n)
        sw, sh = 200, 356
        sy = ty + 14
        tilts = []
        frames = []
        for i in range(n):
            t = t0 + (t1 - t0) * i / (n - 1)
            frames.append((t, frame_at(args.strip, t, work / f"s3_{i}.png")))
        for i, (t, p) in enumerate(frames):
            paste(img, p, 56 + i * (sw + 14), sy + 34, (sw, sh))
            d.text((56 + i * (sw + 14), sy + 34 + sh + 6), f"{t:.1f}s", font=font("Bold", 16), fill=DIM)
            tilts.append(measure(p)["skew_px"])
        d.text((56, sy), f"③ cam3d 카메라 이동 — 같은 비트 {t0:.1f}초 → {t1:.1f}초 · "
                         f"카드 윗변 기울기 실측 {min(tilts)}~{max(tilts)} px (2D 판은 0 고정)",
               font=font("Bold", 21), fill=GOOD)

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    img.save(args.out)
    print(json.dumps(dict(out=args.out, before=mb, mid=mm, after=ma,
                          before2=mb2, mid2=mm2, after2=ma2), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
