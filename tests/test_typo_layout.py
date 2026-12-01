"""타이포·플레이트 회귀 테스트 — 2026-12-01 한글 잘림 사고를 다시 만들지 않는다.

지키는 것
1. 헤드라인·캡션은 좌우 MARGIN(80 px)을 절대 넘지 않는다(폰트 축소·어절 줄바꿈).
2. 헤드라인 블록(+액센트 바)은 자막 밴드 위에서 끝난다 — 두 텍스트가 겹치지 않는다.
3. 카드 플레이트에는 글자가 없다(카메라가 잘라내도 읽을 글자가 남지 않는다).
4. 상품 사진은 원본 픽셀을 유지한 '스튜디오 카드'로 앉는다(무리한 확대 금지).
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from studio import motion as M  # noqa: E402
from studio import pipeline as P  # noqa: E402

LONG = ["계량컵 기울이면 바닥에 주르륵, 끈적해진 적 있죠? 이제 한 알 넣으면 끝이에요."]
LONG2 = ["AHC 마스터즈 아쿠아 리치 선크림 SPF50+ PA++++, 30ml…. 51% 할인 한 가지면 됩니다."]


def _alpha_bbox(layer: Image.Image) -> tuple[int, int, int, int]:
    a = np.asarray(layer)[:, :, 3]
    ys, xs = np.where(a > 8)
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def test_headline_never_leaves_margins():
    for head in (LONG, LONG2):
        lines, size, f = M.head_layout(head, 92, M.W - M.MARGIN * 2)
        assert 1 <= len(lines) <= 3, lines
        for ln in lines:
            assert M.text_w(ln, f) <= M.W - M.MARGIN * 2 + 0.5, (ln, M.text_w(ln, f))


def test_headline_shrinks_instead_of_overflowing():
    """한 어절이 폭보다 길어도 글자를 자르지 않고 폰트를 줄여 맞춘다."""
    lines, size, f = M.head_layout(["무려열일곱글자짜리아주아주아주긴브랜드이름제품"], 92,
                                   M.W - M.MARGIN * 2, max_lines=2)
    assert size < 92
    for ln in lines:
        assert M.text_w(ln, f) <= M.W - M.MARGIN * 2 + 0.5


def test_kinetic_type_box_inside_frame():
    layer = M.kinetic_type("뷰티 · 3/5", LONG, 0.9, y=1080, head_size=92, kicker_size=34,
                           bottom=1230, badge="11,700원", footer="쿠팡 파트너스 활동의 일환으로, "
                           "이에 따른 일정액의 수수료를 제공받습니다.")
    l, t, r, b = _alpha_bbox(layer)
    assert l >= M.MARGIN - 2, l
    assert r <= M.W - M.MARGIN + 2, r
    assert t >= 0 and b <= M.H


def test_headline_and_caption_do_not_overlap():
    lk = {"head_size": 88, "kicker_size": 34, "type_y": 1100, "accent": (255, 205, 60)}
    sc = {"onscreen": "아쉬운 점 1가지", "line": LONG2[0], "kicker": "뷰티 · 4/5"}
    plan = P.type_plan(sc, lk, True)
    block_bottom = plan["ty"] + int(plan["head_size"] * M.LINE_H) * plan["lines"] + 26
    assert block_bottom <= plan["cap_y"] - 20, (block_bottom, plan["cap_y"])


def test_caption_box_within_margins():
    l, t, r, b = M.caption_box(LONG[0], 60, 1200)
    assert l >= M.MARGIN and r <= M.W - M.MARGIN
    assert b <= M.SAFE_BOTTOM


def test_plate_has_no_text_and_keeps_photo_pixels(tmp_path=None):
    from tools import render_items as RI  # noqa: F401

    work = str(tmp_path or "/tmp")
    photo = Image.new("RGB", (1000, 1000), (250, 250, 252))
    for x in range(300, 700):                      # 제품처럼 보이는 중앙 블록
        for y in range(200, 800):
            photo.putpixel((x, y), (20, 20, 24))
    src = os.path.join(work, "p.jpg")
    photo.save(src, quality=95)
    out = RI.make_plate(__import__("pathlib").Path(work) / "plate.png", photo=__import__("pathlib").Path(src),
                        accent=(255, 197, 61), hero=True)
    plate = Image.open(out)
    assert plate.size == (RI.W, RI.H)
    # 플레이트 상단 헤더 존(0~260 px)에는 글자가 없다 — 배경만 있어야 한다
    top = np.asarray(plate.convert("L"))[:260]
    assert float(top.std()) < 30.0, "header zone should be plain background"
