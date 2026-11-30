"""Preview the 2026-11-30 실측 looks on a real still, so a look is not just data.

    python3 docs/preview_looks.py            # → out/look_*.jpg + out/look_sheet.jpg

Renders one frame per look at p=0.35 from the repository's own photos
(`assets/photos/`) with the look's camera / scrim / type values.
No network, no API, ~5 s.
"""
from __future__ import annotations

import os
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from studio import motion as M, presets  # noqa: E402

PHOTO = os.path.join(HERE, "assets", "photos", "01_hand_phone.jpg")
FONT = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
OUT = os.path.join(HERE, "out")

PREVIEW = [
    ("macro_asmr", "30초", ["이렇게", "됩니다"]),
    ("fact_label", "1위", ["세계에서", "가장 큰"]),
    ("split_compare", "A vs B", ["터틀 vs", "고양이"]),
    ("loop_reveal", "전", ["3천원으로", "끝"]),
]


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    src = Image.open(PHOTO).convert("RGB")
    frames = []
    for name, kicker, head in PREVIEW:
        lk = presets.look(name)
        cam = M.Camera(src, preset=lk["camera"], seed=3)
        im = cam.frame(0.35)
        im = M.grade(im, grain=0.06, seed=3, bottom=lk["scrim"][0], start=lk["scrim"][1])
        ty = M.kinetic_type(kicker, head, 0.75, accent=lk["accent"],
                            y=presets.type_y(lk, len(head)), head_size=lk["head_size"],
                            kicker_size=lk["kicker_size"])
        im = Image.alpha_composite(im.convert("RGBA"), ty).convert("RGB")
        p = os.path.join(OUT, f"look_{name}.jpg")
        im.save(p, quality=88)
        frames.append((name, im))
        print("rendered", p)

    tw, th = 300, 534
    sheet = Image.new("RGB", (tw * len(frames), th + 26), (18, 18, 18))
    d = ImageDraw.Draw(sheet)
    # 번들 서체(Pretendard)를 쓰고, 없으면 PIL 기본 폰트로 떨어진다.
    bundled = os.path.join(HERE, "assets", "fonts", "Pretendard-Bold.otf")
    label_font = bundled if os.path.exists(bundled) else (
        FONT if os.path.exists(FONT) else ImageFont.load_default())
    f = ImageFont.truetype(label_font, 16) if isinstance(label_font, str) else label_font
    for i, (name, im) in enumerate(frames):
        sheet.paste(im.resize((tw - 6, th - 6)), (i * tw + 3, 22))
        d.text((i * tw + 3, 3), name, fill=(255, 220, 90), font=f)
    out = os.path.join(OUT, "look_sheet.jpg")
    sheet.save(out, quality=88)
    print("sheet", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
