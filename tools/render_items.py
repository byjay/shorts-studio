#!/usr/bin/env python3
"""파이프라인 원고 → 세로 영상 렌더 (무인).

`autopilot_pipeline.py` 의 비트 원고(②)를 그대로 받아 **1080x1920 MP4 + SRT** 로
만든다. 상품 사진이 없어도 되도록, 각 비트를 브랜드 텍스트 카드로 그려
`studio.pipeline.render_episode` 에 넘긴다(모션·자막·믹싱·QA 는 기존 렌더러 그대로).

지키는 것
- 원고에 있는 문장만 쓴다(가격·순위는 원고 값 그대로).
- 렌더 실패는 실패로 남긴다(반쪽 mp4 를 성공이라 하지 않는다 — QA 통과 여부를 함께 본다).
- 같은 슬러그를 두 번 렌더하면 덮어쓴다(원고가 바뀌면 영상도 바뀐다).

    python3 tools/render_items.py --from-run 20261201-004632   # state/autopilot/items_<run>.json
    python3 tools/render_items.py --items path/items.json --out out/render
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

W, H = 1080, 1920
FONT_DIR = REPO / "assets" / "fonts"
FONTS = {
    "black": FONT_DIR / "Pretendard-Black.otf",
    "bold": FONT_DIR / "Pretendard-Bold.otf",
    "regular": FONT_DIR / "Pretendard-Bold.otf",   # 저장소에는 Black/Bold 만 있다
}
ACCENT = {"hook": (255, 197, 61), "value": (94, 210, 255), "proof": (114, 231, 160),
          "review": (255, 138, 171), "cta": (122, 162, 255)}
BG_TOP, BG_BOTTOM = (13, 15, 20), (26, 32, 44)


def _font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    path = FONTS.get(kind) or FONTS["bold"]
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        return ImageFont.load_default()


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    """한글은 공백 단위로, 한 단어가 너무 길면 글자 단위로 자른다."""
    lines, line = [], ""
    for word in (text or "").split():
        candidate = f"{line} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width:
            line = candidate
            continue
        if line:
            lines.append(line)
        if draw.textlength(word, font=font) <= max_width:
            line = word
        else:
            chunk = ""
            for ch in word:
                if draw.textlength(chunk + ch, font=font) > max_width:
                    lines.append(chunk)
                    chunk = ch
                else:
                    chunk += ch
            line = chunk
    if line:
        lines.append(line)
    return lines


def make_card(text: str, path: Path, *, kicker: str = "", accent=(255, 197, 61),
              index: int = 0, total: int = 1, footer: str = "", price_badge: str = "",
              photo: Path | None = None) -> Path:
    """비트 하나를 9:16 카드로 그린다.

    `photo` 가 있으면 크롤링한 상품 실물 사진을 배경으로 깔고(어둡게+살짝 블러)
    글자를 위에 얹는다. 없으면 그라데이션 배경만 쓴다 — 사진이라고 속이지 않는다.
    """
    img = Image.new("RGB", (W, H), BG_TOP)
    if photo and Path(photo).exists():
        try:
            shot = Image.open(photo).convert("RGB")
            scale = max(W / shot.width, H / shot.height)
            shot = shot.resize((max(1, int(shot.width * scale)), max(1, int(shot.height * scale))),
                               Image.LANCZOS)
            left, top = (shot.width - W) // 2, (shot.height - H) // 2
            shot = shot.crop((left, top, left + W, top + H))
            from PIL import ImageFilter

            shot = shot.filter(ImageFilter.GaussianBlur(6))
            shot = Image.blend(shot, Image.new("RGB", (W, H), (8, 10, 14)), 0.55)
            img = shot
        except Exception:  # noqa: BLE001 — 사진이 깨져도 카드는 만든다
            pass
    draw = ImageDraw.Draw(img)
    # 세로 그라데이션 + 좌상단 액센트 글로우(사진 위에도 글자 대비를 만든다)
    for y in range(H):
        k = y / H
        band = tuple(int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * k) for i in range(3))
        if photo and Path(photo).exists():
            overlay = Image.new("RGB", (W, 1), band)
            img.paste(Image.blend(img.crop((0, y, W, y + 1)), overlay, 0.45), (0, y))
        else:
            draw.line([(0, y), (W, y)], fill=band)
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([-260, -420, 780, 520], fill=tuple(int(c * 0.28) for c in accent))
    img = Image.blend(img, Image.blend(img, glow, 0.55), 0.55)
    draw = ImageDraw.Draw(img)

    # 액센트 바
    draw.rounded_rectangle([72, 300, 96, 300 + 150], radius=12, fill=accent)
    if kicker:
        draw.text((124, 300), kicker, font=_font("bold", 44), fill=(196, 205, 220))

    # 본문(자동 축소: 카드 안에 들어오는 가장 큰 글자)
    size, lines = 96, []
    while size >= 52:
        font = _font("black", size)
        lines = _wrap(draw, text, font, W - 176)
        if len(lines) * int(size * 1.32) <= 900:
            break
        size -= 6
    font = _font("black", size)
    y = 520
    for line in lines[:9]:
        draw.text((76, y), line, font=font, fill=(248, 250, 252))
        y += int(size * 1.32)

    if price_badge:
        bfont = _font("black", 64)
        tw = draw.textlength(price_badge, font=bfont)
        draw.rounded_rectangle([76, y + 40, 76 + tw + 56, y + 40 + 108], radius=24,
                               fill=tuple(int(c * 0.20) for c in accent),
                               outline=accent, width=3)
        draw.text((104, y + 62), price_badge, font=bfont, fill=accent)
        y += 160

    # 진행 점 + 푸터(대가성 문구)
    dot_y = H - 190
    for i in range(total):
        cx = 80 + i * 34
        color = accent if i == index else (70, 78, 92)
        draw.ellipse([cx, dot_y, cx + 14, dot_y + 14], fill=color)
    if footer:
        ffont = _font("bold", 30)
        for i, line in enumerate(_wrap(draw, footer, ffont, W - 160)[:3]):
            draw.text((76, H - 140 + i * 40), line, font=ffont, fill=(150, 158, 172))

    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return path


ONSCREEN = {"hook": "이거 진짜 쓸 만할까?", "value": "한 가지면 됩니다", "proof": "가격 근거",
            "review": "아쉬운 점 1가지", "cta": "프로필 링크 1번"}
MOTION = ["push_in", "screen_scroll", "push_in", "pan_right", "push_in"]
SFX = ["whoosh_soft", "tap", "ding", "tap", "rise"]


def episode_from_item(item: dict, card_dir: Path) -> dict:
    """파이프라인 원고 → studio.pipeline 이 읽는 episode dict."""
    beats = item["script"]["beats"]
    timeline = item.get("script", {}).get("timeline") or []
    disclosure = next((ln for ln in (item["threads"]["text"] or "").splitlines()
                       if "파트너스" in ln), "")
    price_badge = f"{item['price_krw']:,}원" if item.get("price_krw") else ""
    scenes = []
    for i, beat in enumerate(beats):
        beat_id = beat.get("id", f"b{i}")
        accent = ACCENT.get(beat_id, ACCENT["value"])
        card = make_card(
            beat.get("text", ""), card_dir / f"{item['link']['slug']}_{i:02d}.png",
            kicker=f"{item.get('category', '')} · {i + 1}/{len(beats)}".strip(" ·"),
            accent=accent, index=i, total=len(beats),
            footer=disclosure if beat_id == "cta" else "",
            price_badge=price_badge if beat_id == "proof" else "")
        entry = timeline[i] if i < len(timeline) else {}
        scenes.append(dict(
            kind="still", asset=str(card), motion=MOTION[i % len(MOTION)],
            line=beat.get("text", ""), onscreen=ONSCREEN.get(beat_id, ""),
            sfx=SFX[i % len(SFX)], start_s=entry.get("at", 0.0), end_s=entry.get("end", 0.0)))
    duration = sum(float(b.get("seconds") or 0) for b in beats) or 20.0
    return dict(
        id=item["link"]["slug"], title=item.get("blog", {}).get("title") or item.get("name", ""),
        angle="affiliate-v4", hook=beats[0].get("text", "") if beats else "",
        narration=" ".join(b.get("text", "") for b in beats),
        cta=beats[-1].get("text", "") if beats else "", bpm=96,
        captions=True, safe_overlay="shorts", scenes=scenes, duration_s=duration,
        fp=f"autopilot:{item.get('item_id', '')}")


def fix_loudness(path: str, attempts: int = 2) -> dict:
    """-14 LUFS 에서 벗어나면 오디오만 게인 교정해 다시 인코딩한다(영상은 복사).

    loudnorm 2-pass 는 짧은 클립에서 목표를 자주 놓친다. 측정값과 목표의 차이를
    dB 게인으로 직접 적용하고 리미터로 피크를 막는 쪽이 재현 가능하다.
    """
    from studio import qa as QA
    from studio.pipeline import ffmpeg
    import subprocess

    before = QA.loudness(path)
    if not before:
        return dict(fixed=False, reason="loudness 측정 실패")
    target = QA.TARGET["lufs"]
    history = [before["input_i"]]
    for _ in range(attempts):
        info = QA.loudness(path)
        if not info:
            break
        delta = target - info["input_i"]
        if abs(delta) <= 1.0:
            break
        tmp = str(path) + ".norm.mp4"
        cmd = [ffmpeg(), "-y", "-loglevel", "error", "-i", str(path), "-c:v", "copy",
               "-af", f"volume={delta:.2f}dB,alimiter=limit=0.89:level=false",
               "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
               "-movflags", "+faststart", tmp]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=180)
            os.replace(tmp, path)
            history.append((QA.loudness(path) or {}).get("input_i"))
        except Exception as exc:  # noqa: BLE001
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return dict(fixed=False, reason=f"{type(exc).__name__}: {exc}"[:160], history=history)
    after = QA.loudness(path) or {}
    return dict(fixed=len(history) > 1, before=before["input_i"],
                after=after.get("input_i"), history=history,
                ok=abs((after.get("input_i") or 99) - target) <= QA.TARGET["lufs_tol"])


def render_item(item: dict, out_root: Path) -> dict:
    """한 원고를 렌더한다. 실패는 이유와 함께 돌려준다(예외를 밖으로 던지지 않는다)."""
    slug = item["link"]["slug"]
    started = time.time()
    out_dir = out_root / slug
    try:
        from studio import pipeline as SP

        episode = episode_from_item(item, out_root / "cards" / slug)
        result = SP.render_episode(episode, out_dir=str(out_dir),
                                   ledger_path=os.environ.get("SHORTS_DB") or None)
        video = result.get("out", "")
        if video and os.path.exists(video) and not result.get("passed"):
            # QA 실패 중 흔한 것(음량)만 자동 교정하고 다시 잰다. 나머지는 실패로 남긴다.
            fixed = fix_loudness(video)
            if fixed.get("fixed"):
                from studio import qa as QA

                recheck = QA.check(video)
                result.update(passed=recheck["passed"], checks=recheck["checks"],
                              size_bytes=os.path.getsize(video), loudness_fix=fixed)
        ok = bool(video and os.path.exists(video) and result.get("passed"))
        return dict(slug=slug, item=item.get("item_id", ""), video=video if ok else "",
                    candidate=video, ok=ok, passed=bool(result.get("passed")),
                    seconds=round(time.time() - started, 1), size_bytes=result.get("size_bytes"),
                    duration=result.get("duration_s"), checks=result.get("checks"),
                    srt=result.get("srt", ""), error="" if ok else "QA 미통과")
    except Exception as exc:  # noqa: BLE001 — 한 편 실패가 배치를 멈추지 않는다
        return dict(slug=slug, item=item.get("item_id", ""), video="", ok=False,
                    seconds=round(time.time() - started, 1),
                    error=f"{type(exc).__name__}: {exc}"[:300])


def render_items(items: list[dict], out_root: Path | str) -> list[dict]:
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    results = []
    for item in items:
        result = render_item(item, out_root)
        (out_root / f"{item['link']['slug']}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        results.append(result)
    (out_root / "index.json").write_text(json.dumps(results, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
    return results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="render_items", description="원고 배치 → 세로 영상 렌더")
    ap.add_argument("--items", default="", help="원고 JSON 파일(items 배열)")
    ap.add_argument("--from-run", default="", help="state/autopilot/items_<run>.json")
    ap.add_argument("--out", default="", help="산출물 폴더(기본 state/autopilot/renders)")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args(argv)

    if args.from_run:
        path = Path(os.environ.get("AUTOPILOT_STATE_DIR") or (REPO / "state" / "autopilot")) / \
            f"items_{args.from_run}.json"
    else:
        path = Path(args.items)
    if not path.exists():
        print(f"원고 파일이 없다: {path}", file=sys.stderr)
        return 2
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("items") if isinstance(data, dict) else data
    if args.limit:
        items = items[:args.limit]
    out_root = Path(args.out) if args.out else (
        Path(os.environ.get("AUTOPILOT_STATE_DIR") or (REPO / "state" / "autopilot")) / "renders")
    results = render_items(items, out_root)
    ok = [r for r in results if r["ok"]]
    print(json.dumps(dict(ok=len(ok), failed=len(results) - len(ok), out=str(out_root),
                          items=[dict(slug=r["slug"], video=r["video"], error=r["error"],
                                      seconds=r["seconds"]) for r in results]),
                     ensure_ascii=False, indent=1))
    return 0 if len(ok) == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
