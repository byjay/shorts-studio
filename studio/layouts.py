import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFont
import studio.motion

_WEIGHT = {"black": "Black", "bold": "Bold"}


def _f(weight: str, size: int):
    """Pretendard 실제 파일명(Black/Bold)으로 매핑한 폰트."""
    return studio.motion.font(_WEIGHT.get(weight.lower(), weight), int(size))

ACCENT = (255, 214, 64)

def _draw_shadowed_text(draw, pos, text, font, color=(255, 255, 255), shadow_color=(0, 0, 0, 130)):
    x, y = pos
    draw.text((x + 2, y + 2), text, font=font, fill=shadow_color)
    draw.text((x, y), text, font=font, fill=color)

def build_overlay(scene: dict, cfg: dict, ep: dict, index: int, n_scenes: int) -> list[tuple[np.ndarray, tuple[int, int, int, int]]]:
    layers = []
    w, h = cfg["w"], cfg["h"]

    # 1. HUD Layer
    if cfg.get("hud") and (scene.get("hud_left") or scene.get("hud_right")):
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        f = _f("bold", 28)
        if scene.get("hud_left"):
            d.text((cfg["margin"], cfg["hud_y"]), scene["hud_left"], font=f, fill=(235, 235, 235))
        if scene.get("hud_right"):
            txt = scene["hud_right"]
            bbox = d.textbbox((0, 0), txt, font=f)
            d.text((w - cfg["margin"] - (bbox[2] - bbox[0]), cfg["hud_y"]), txt, font=f, fill=(235, 235, 235))
        if bbox := img.getbbox(): layers.append((np.array(img.crop(bbox)), bbox))

    # 2. Chapter bar
    if cfg.get("chapter") and scene.get("chapter"):
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        f = _f("bold", cfg["chapter_size"])
        d.rectangle([cfg["margin"], cfg["chapter_y"], cfg["margin"] + 6, cfg["chapter_y"] + 30], fill=ACCENT)
        d.text((cfg["margin"] + 18, cfg["chapter_y"]), scene["chapter"], font=f, fill=(255, 255, 255))
        if route := ep.get("route_label", ""):
            f_r = _f("bold", 26)
            bbox = d.textbbox((0, 0), route, font=f_r)
            d.text((w - cfg["margin"] - (bbox[2] - bbox[0]), cfg["chapter_y"] + 2), route, font=f_r, fill=(255, 255, 255, 200))
        if bbox := img.getbbox(): layers.append((np.array(img.crop(bbox)), bbox))

    # 3. Product Pill
    if p := scene.get("product"):
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        f = _f("bold", 30)
        txt = f"{p.get('note', '')} {p.get('name', '')}".strip()
        tb = d.textbbox((0, 0), txt, font=f)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        pw, ph = tw + 32, th + 20
        # 긴폼은 캡션/헤드라인과 겹치지 않게 우하단(크레딧 위)에 둔다.
        if cfg["name"] == "long":
            y_base = h - 78
            x0 = w - cfg["margin"] - pw
        else:
            y_base = cfg["caption_y"] - 104
            x0 = (w - pw) // 2
        d.rounded_rectangle([x0, y_base - ph, x0 + pw, y_base], radius=22, fill=(*ACCENT, 235))
        d.text((x0 + 16, y_base - ph + 10), txt, font=f, fill=(18, 20, 24))
        if bbox := img.getbbox(): layers.append((np.array(img.crop(bbox)), bbox))

    # 4. Kicker (accent 라벨 + 40px 밑줄)
    if kicker := scene.get("kicker"):
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        f = _f("bold", cfg["kicker_size"])
        tb = d.textbbox((0, 0), kicker, font=f)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        x = cfg["margin"] if cfg["name"] == "long" else (w - tw) // 2
        d.text((x, cfg["kicker_y"]), kicker, font=f, fill=ACCENT)
        d.rectangle([x, cfg["kicker_y"] + th + 12, x + 40, cfg["kicker_y"] + th + 16], fill=ACCENT)
        if bbox := img.getbbox(): layers.append((np.array(img.crop(bbox)), bbox))

    # 5. Headline (onscreen)
    if text := scene.get("onscreen"):
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        f = _f("black", cfg["headline_size"])
        lines = studio.motion.wrap_paragraph(text, f, w - 2 * cfg["margin"])[:cfg["headline_lines"]]
        for i, line in enumerate(lines):
            tb = d.textbbox((0, 0), line, font=f)
            x = (w - (tb[2] - tb[0])) // 2 if cfg["name"] == "shorts" else cfg["margin"] + 26
            y = cfg["headline_y"] + i * (cfg["headline_size"] + 10)
            _draw_shadowed_text(d, (x, y), line, f)
        # 긴폼: 헤드라인 왼쪽 액센트 바 — 글자 블록 높이에 맞춘다
        if cfg["name"] == "long":
            n = max(1, len(lines))
            bar_h = int(n * (cfg["headline_size"] + 10) * 0.86)
            d.rectangle([cfg["margin"], cfg["headline_y"] + 6, cfg["margin"] + 7,
                         cfg["headline_y"] + 6 + bar_h], fill=ACCENT)
        if bbox := img.getbbox(): layers.append((np.array(img.crop(bbox)), bbox))

    # 5. Caption plate
    if scene.get("line"):
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        f = _f("bold", cfg["caption_size"])
        lines = studio.motion.wrap_paragraph(scene["line"], f, cfg["caption_max_w"])[:cfg["caption_lines"]]
        max_line_w = max((d.textbbox((0, 0), l, font=f)[2] - d.textbbox((0, 0), l, font=f)[0] for l in lines))
        plate_w, plate_h = max_line_w + 36, len(lines) * (cfg["caption_size"] + 8) + 24
        x0, y0 = (w - plate_w) // 2, cfg["caption_y"] if cfg["name"] == "long" else cfg["safe_bottom"] - plate_h - 20
        d.rounded_rectangle([x0, y0, x0 + plate_w, y0 + plate_h], radius=18, fill=(8, 10, 14, 168))
        for i, line in enumerate(lines):
            tw = d.textbbox((0, 0), line, font=f)[2] - d.textbbox((0, 0), line, font=f)[0]
            d.text((x0 + (plate_w - tw) // 2, y0 + 12 + i * (cfg["caption_size"] + 8)), line, font=f, fill=(255, 255, 255))
        if bbox := img.getbbox(): layers.append((np.array(img.crop(bbox)), bbox))

    # 7. Credit (Esri World Imagery 라이선스 표기 — 항상 포함)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = _f("bold", cfg["credit_size"])
    credit = cfg.get("credit_text") or "Imagery © Esri, Maxar"
    tb = d.textbbox((0, 0), credit, font=f)
    d.text((w - cfg["margin"] - (tb[2] - tb[0]), h - 40), credit, font=f, fill=(235, 235, 235, 165))
    if bbox := img.getbbox(): layers.append((np.array(img.crop(bbox)), bbox))
    return layers

def composite(frame: np.ndarray, layers: list[tuple[np.ndarray, tuple[int, int, int, int]]]) -> np.ndarray:
    for arr, (x0, y0, x1, y1) in layers:
        alpha = arr[..., 3:4].astype(np.float32) / 255.0
        target = frame[y0:y1, x0:x1].astype(np.float32)
        frame[y0:y1, x0:x1] = (target * (1.0 - alpha) + arr[..., :3].astype(np.float32) * alpha).astype(np.uint8)
    return frame

def draw_progress(frame: np.ndarray, cfg: dict, elapsed: float, total: float) -> None:
    if not cfg.get("chapter"): return
    x0, x1, y, h = cfg["margin"], frame.shape[1] - cfg["margin"], cfg["progress_y"], cfg["progress_h"]
    a_track, a_fill = 45 / 255.0, 1.0
    for y_idx in range(y, y + h):
        frame[y_idx, x0:x1] = (frame[y_idx, x0:x1] * (1 - a_track) + np.array([255, 255, 255]) * a_track)
        progress = min(1.0, elapsed / total)
        x_fill = x0 + int((x1 - x0) * progress)
        frame[y_idx, x0:x_fill] = (frame[y_idx, x0:x_fill] * (1 - a_fill) + np.array(ACCENT) * a_fill)

def preview(layers, cfg, out_path: str) -> str:
    canvas = np.full((cfg["h"], cfg["w"], 3), 50, dtype=np.uint8)
    Image.fromarray(composite(canvas, layers)).save(out_path)
    return out_path
