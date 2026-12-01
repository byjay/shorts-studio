#!/usr/bin/env python3
"""파이프라인 원고 → 세로 영상 렌더 (무인).

`autopilot_pipeline.py` 의 비트 원고(②)를 그대로 받아 **1080x1920 MP4 + SRT** 로
만든다. 상품 사진이 없어도 되도록, 각 비트를 브랜드 플레이트로 그려
`studio.pipeline.render_episode` 에 넘긴다(모션·자막·믹싱·QA 는 기존 렌더러 그대로).

지키는 것
- 원고에 있는 문장만 쓴다(가격·순위는 원고 값 그대로).
- 렌더 실패는 실패로 남긴다(반쪽 mp4 를 성공이라 하지 않는다 — QA 통과 여부를 함께 본다).
- 같은 슬러그를 두 번 렌더하면 덮어쓴다(원고가 바뀌면 영상도 바뀐다).

2026-12-01 수리 — 플레이트는 **그림만** 담는다.
  · 카드 안에 대본 글자를 구워 넣으면 카메라가 확대·이동하며 좌우 여백(≈80~150 px)을
    잘라내 글자가 잘렸다. 이제 글자는 `studio.motion` 이 프레임 위에서 직접 그린다
    (자막 밴드와 겹치지 않게 배치 계산도 파이프라인이 한다).
  · 상품 사진은 원본 해상도로 중앙 스튜디오 카드에 앉힌다(원본 비율 유지·라운딩·그림자).
    212 px 썸네일을 1080 px 로 강제 확대해 배경으로 깔던 방식은 뭉개져서 버렸다.
  · 배경은 사진을 크게 흐린 "색 번짐" + 브랜드 그라데이션 — 사진의 색만 쓰고 형태는 안 쓴다.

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

from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

W, H = 1080, 1920
FONT_DIR = REPO / "assets" / "fonts"
FONTS = {
    "black": FONT_DIR / "Pretendard-Black.otf",
    "bold": FONT_DIR / "Pretendard-Bold.otf",
    "regular": FONT_DIR / "Pretendard-Bold.otf",   # 저장소에는 Black/Bold 만 있다
}
#: 4단(훅·리뷰강점·솔직+타깃·CTA) — 단계마다 색이 바뀌어 컷이 구분된다.
ACCENT = {"hook": (255, 197, 61), "pros": (114, 231, 160), "pick": (255, 138, 171),
          "cta": (122, 162, 255), "value": (94, 210, 255), "proof": (114, 231, 160),
          "review": (255, 138, 171)}
BG_TOP, BG_BOTTOM = (13, 15, 20), (26, 32, 44)

# 플레이트 안에서 그림이 놓이는 자리(px). 카메라가 최대 96 px 씩 잘라내므로
# (overscan 1.04 · dolly_zoom z1.16) 좌우 140 px 안쪽에만 둔다.
# 2026-12-01 황금비 재조정: 카드는 상단 헤드라인 존(<=412)과 하단 자막 존(1338~) 사이
# 중앙 존에만 산다. 카메라가 z 1.06 까지 밀어도(스틸 overscan 1.03) 프레임에서
# 카드 상단이 412 아래, 하단이 1334 위에 머무는 플레이트 좌표가 480~1290 이다.
CARD_MAX_W = 800
CARD_MAX_H = 780
CARD_ZONE = (490, 1275)          # 플레이트 좌표 — 프레임 좌표 약 415~1320
CARD_TOP_HERO = CARD_ZONE[0]     # (하위 호환 이름 — 이제 존 계산이 대신한다)
CARD_TOP = CARD_ZONE[0]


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


# ------------------------------------------------------------------ plate
def _background(accent, wash: Image.Image | None = None, spot: tuple[int, int, int] | None = None) -> Image.Image:
    """브랜드 세로 그라데이션 + 액센트 글로우 + (사진이 있으면) 색 번짐 + 제품 뒤 스포트라이트.

    스포트라이트는 카드 뒤에서 오는 빛 — 제품이 배경에서 떨어져 보이게 하는 장치다.
    """
    grad = Image.new("RGB", (1, H))
    gd = ImageDraw.Draw(grad)
    for y in range(H):
        k = y / (H - 1)
        gd.point((0, y), fill=tuple(int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * k)
                                    for i in range(3)))
    img = grad.resize((W, H), Image.BILINEAR)

    glow = Image.new("RGB", (W, H), (0, 0, 0))
    gdr = ImageDraw.Draw(glow)
    gdr.ellipse([-320, -520, 700, 460], fill=tuple(int(c * 0.22) for c in accent))
    glow = glow.filter(ImageFilter.GaussianBlur(150))
    img = Image.blend(img, Image.blend(img, glow, 0.5), 0.7)

    if wash is not None:
        # 사진의 색만 남긴 저해상도 판 — 형태는 지우고 분위기만 쓴다
        small = wash.convert("RGB").resize((12, 21), Image.BOX)
        small = small.resize((W, H), Image.BICUBIC).filter(ImageFilter.GaussianBlur(110))
        img = Image.blend(img, small, 0.22)

    if spot is not None:
        cx, cy, r = spot
        light = Image.new("RGB", (W, H), (0, 0, 0))
        ImageDraw.Draw(light).ellipse([cx - r, cy - int(r * 0.95), cx + r, cy + int(r * 0.95)],
                                      fill=(52, 56, 66))
        light = light.filter(ImageFilter.GaussianBlur(int(r * 0.55)))
        img = Image.blend(img, Image.blend(img, light, 0.8), 0.75)
    return img


def _wash(photo: Image.Image) -> Image.Image:
    """사진의 평균 색을 뽑기 좋게 1/8 로 줄인 판(투명 배경은 흰색으로 눌러 깐다)."""
    im = photo.convert("RGBA")
    if im.getextrema()[3][0] < 250:                      # 알파가 있으면 흰 배경에 합성
        base = Image.new("RGBA", im.size, (255, 255, 255, 255))
        base.alpha_composite(im)
        im = base
    return im.convert("RGB")


def _studio_card(photo: Image.Image, box_w: int, box_h: int, radius: int = 34) -> Image.Image:
    """상품 사진을 원본 해상도로 유지한 '스튜디오 카드'.

    · 확대는 최대 1.35배까지만 — 그 이상은 픽셀이 늘어나 뭉개진다
    · 알파가 있는 팩샷은 흰 카드 위에 얹어 제품 컷처럼 보이게
    · LANCZOS + 약한 언샵으로 축소 손실을 보정
    """
    im = photo.convert("RGBA")
    has_alpha = im.getextrema()[3][0] < 250
    src_w, src_h = im.size
    scale = min(box_w / src_w, box_h / src_h, 1.35 if max(src_w, src_h) < 900 else 1.0)
    tw, th = max(1, int(round(src_w * scale))), max(1, int(round(src_h * scale)))
    resample = Image.LANCZOS
    scaled = im.resize((tw, th), resample)
    if scale != 1.0:
        scaled = scaled.filter(ImageFilter.UnsharpMask(radius=1.6, percent=45, threshold=2))

    card = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    if has_alpha:
        card.alpha_composite(scaled)
    else:
        mask = Image.new("L", (tw, th), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, tw - 1, th - 1], radius, fill=255)
        card.paste(scaled, (0, 0), mask)
    mask = Image.new("L", (tw, th), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, tw - 1, th - 1], radius, fill=255)
    out = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    out.paste(card, (0, 0), mask)
    return out


def _layers(photo: Path | None, accent, hero: bool = False, panel: bool = True):
    """플레이트를 **두 장**으로 나눠 만든다 — 3D 카메라가 층을 따로 움직이기 위해서다.

    · bg   : 브랜드 그라데이션 + 액센트 글로우 + 사진 색 번짐 + 스포트라이트 (카드 없음)
    · card : 제품 카드 + 바닥 그림자 + 테두리 (RGBA, 나머지는 투명)
    · rect : 카드 레이어가 플레이트에서 차지하는 (x, y, w, h) — 그림자 여백 포함
    """
    src = None
    if photo and Path(photo).exists():
        try:
            src = Image.open(photo).convert("RGBA")
        except Exception:                       # noqa: BLE001 — 사진이 깨지도 플레이트는 만든다
            src = None
    if src is None:
        bg = _background(accent, None, None)
        grid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        gd = ImageDraw.Draw(grid)
        for gy in range(0, H, 96):
            gd.line([(0, gy), (W, gy)], fill=(255, 255, 255, 9), width=1)
        bg = Image.alpha_composite(bg.convert("RGBA"), grid).convert("RGB")
        return bg, None, None

    box_w = CARD_MAX_W if hero else int(CARD_MAX_W * 0.94)
    box_h = CARD_MAX_H if hero else int(CARD_MAX_H * 0.94)
    card = _studio_card(src, box_w, box_h)
    zone_top, zone_bot = CARD_ZONE
    cx_px = W // 2
    cy_px = zone_top + max(0, (zone_bot - zone_top - card.height) // 2)
    bg = _background(accent, _wash(src), spot=(cx_px, cy_px + card.height // 2, 560))

    # 그림자까지 포함한 레이어 캔버스(카드보다 위아래로 넓다)
    pad_l, pad_t, pad_r, pad_b = 70, 70, 70, 90
    lw, lh = card.width + pad_l + pad_r, card.height + pad_t + pad_b
    layer = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    sh = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(
        [pad_l, pad_t + 20, pad_l + card.width, pad_t + card.height + 26], 40, fill=(0, 0, 0, 150))
    sh = sh.filter(ImageFilter.GaussianBlur(34))
    layer.alpha_composite(sh)
    if panel:
        # 얇은 테두리 — 밝은 제품 사진이 배경과 붙는 것을 막는다
        edge = Image.new("RGBA", (card.width, card.height), (0, 0, 0, 0))
        ImageDraw.Draw(edge).rounded_rectangle(
            [0, 0, card.width - 1, card.height - 1], 34,
            outline=(255, 255, 255, 46), width=2)
        layer.alpha_composite(edge, (pad_l, pad_t))
    layer.alpha_composite(card, (pad_l, pad_t))
    x = cx_px - card.width // 2
    return bg, layer, (x - pad_l, cy_px - pad_t, lw, lh)


def make_planes(prefix: Path, *, photo: Path | None = None, accent=(255, 197, 61),
                hero: bool = False, panel: bool = True, bg_blur: float = 3.0) -> dict:
    """3D 카메라용 두 레이어를 파일로 저장하고 장면에 넣을 dict 를 돌려준다.

    배경은 패럴랙스로 가장자리가 드러나지 않게 평면 크기를 1.18배로 키워 쓴다
    (텍스처는 그대로, 파이프라인이 평면 크기만 키운다).
    """
    bg, layer, rect = _layers(photo, accent, hero, panel)
    prefix = Path(prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    bg_path = prefix.with_name(prefix.name + "_bg.png")
    bg.save(bg_path, "PNG")
    out = dict(bg=str(bg_path), card="", rect=None, bg_blur=bg_blur)
    if layer is not None and rect is not None:
        card_path = prefix.with_name(prefix.name + "_card.png")
        layer.save(card_path, "PNG")
        out.update(card=str(card_path), rect=[int(v) for v in rect])
    return out


def make_plate(path: Path, *, photo: Path | None = None, accent=(255, 197, 61),
               hero: bool = False, panel: bool = True) -> Path:
    """비트 하나의 9:16 플레이트(그림만, 글자 없음) — 두 레이어를 합쳐 한 장으로.

    `photo` 가 있으면 가운데 스튜디오 카드로 앉힌다. 없으면 브랜드 그라데이션 +
    액센트 글로우 + 아주 옅은 격자만 남긴다(글자는 파이프라인이 얹는다).
    """
    bg, layer, rect = _layers(photo, accent, hero, panel)
    img = bg.convert("RGBA")
    if layer is not None and rect is not None:
        img.alpha_composite(layer, (rect[0], rect[1]))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(path, "PNG")
    return path


def make_card(text: str, path: Path, *, kicker: str = "", accent=(255, 197, 61),
              index: int = 0, total: int = 1, footer: str = "", price_badge: str = "",
              photo: Path | None = None, hero: bool = False) -> Path:
    """예전 이름 유지용 래퍼 — 이제 글자를 굽지 않고 플레이트만 만든다.

    `text`·`kicker`·`footer`·`price_badge` 는 파이프라인의 타입 레이어
    (`studio.motion.kinetic_type`)로 옮겨졌다. 호출자는 장면 dict 에
    onscreen·kicker·badge·footer 를 넣어 넘기면 된다.
    """
    return make_plate(path, photo=photo, accent=accent, hero=hero)


ONSCREEN = {"hook": "", "value": "한 가지면 됩니다", "proof": "가격 근거",
            "review": "아쉬운 점 1가지", "cta": "프로필 링크 1번"}
MOTION = ["snap_push", "dolly_zoom", "push_in", "dolly_zoom", "push_in"]
MOTION3D = ["orbit_card", "float_push", "orbit_card", "tilt_reveal", "crane_up"]
SFX = ["whoosh_soft", "tap", "ding", "tap", "rise"]


def episode_from_item(item: dict, card_dir: Path) -> dict:
    """파이프라인 원고 → studio.pipeline 이 읽는 episode dict."""
    beats = item["script"]["beats"]
    timeline = item.get("script", {}).get("timeline") or []
    disclosure = next((ln for ln in (item["threads"]["text"] or "").splitlines()
                       if "파트너스" in ln), "")
    price_badge = f"{item['price_krw']:,}원" if item.get("price_krw") else ""
    photo = Path(item["photo"]) if item.get("photo") else None
    scenes = []
    for i, beat in enumerate(beats):
        beat_id = beat.get("id", f"b{i}")
        accent = ACCENT.get(beat_id, ACCENT["pros"])
        planes = make_planes(card_dir / f"{item['link']['slug']}_{i:02d}.png",
                             photo=photo, accent=accent, hero=(i == 0))
        plate = make_plate(card_dir / f"{item['link']['slug']}_{i:02d}_flat.png",
                           photo=photo, accent=accent, hero=(i == 0))
        entry = timeline[i] if i < len(timeline) else {}
        scenes.append(dict(
            kind="still", asset=str(plate), planes=planes,
            motion=MOTION[i % len(MOTION)], motion3d=MOTION3D[i % len(MOTION3D)],
            line=beat.get("text", ""), onscreen=ONSCREEN.get(beat_id, ""),
            kicker=f"{item.get('category', '')} · {i + 1}/{len(beats)}".strip(" ·"),
            badge=price_badge if beat_id == "proof" else "",
            footer=disclosure if beat_id == "cta" else "",
            accent=accent, look="product_studio", caption_size=48 if i == 0 else 0,
            sfx=SFX[i % len(SFX)], start_s=entry.get("at", 0.0), end_s=entry.get("end", 0.0)))
    duration = sum(float(b.get("seconds") or 0) for b in beats) or 20.0
    return dict(
        id=item["link"]["slug"], title=item.get("blog", {}).get("title") or item.get("name", ""),
        angle="affiliate-v4", hook=beats[0].get("text", "") if beats else "",
        narration=" ".join(b.get("text", "") for b in beats),
        cta=beats[-1].get("text", "") if beats else "", bpm=96,
        captions=True, scenes=scenes, duration_s=duration,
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
