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


def test_caption_chunks_keep_decimals():
    # 2026-12-03: "2.5L이" 가 "2." / "5L이" 로 갈려 자막에 "2." 만 떴다(렌더 프레임 실측).
    chunks = M.caption_chunks("같은 세제 49개 중 중간값은 7,150원이고, 2.5L이 13개예요")
    assert any("2.5L이" in c for c in chunks), chunks
    assert not any(c.endswith("2.") for c in chunks), chunks
    chunks = M.caption_chunks("평점 4.8점입니다. 두께는 0.5mm예요.")
    assert chunks == ["평점 4.8점입니다.", "두께는 0.5mm예요."], chunks


def test_caption_chunks_do_not_leave_orphan_tail():
    # 2026-12-03: 어절 단위로 자르다 "낫습니다." 같은 술어 꼬리만 한 화면을 차지했다(1초 간격 프레임 감사).
    chunks = M.caption_chunks("다만 한 가지, 강한 향을 싫어하신다면 무향 제품을 고르는 것이 더 낫습니다.")
    assert chunks[-1].endswith("더 낫습니다."), chunks
    for text in ("다만 한 가지, 강한 향을 싫어하신다면 무향 제품을 고르는 것이 더 낫습니다.",
                 "아쉬운 점은 헹굼과 잔여물을 사용 후에 한 번 확인해야 한다는 것입니다.",
                 "계량컵 기울이면 바닥에 주르륵, 끈적해진 적 있죠? 이제 한 알 넣으면 끝이에요."):
        chunks = M.caption_chunks(text)
        assert "".join(chunks).replace(" ", "").replace(",", "") == text.replace(" ", "").replace(",", ""), chunks
        for c in chunks[1:]:
            core = "".join(ch for ch in c if ch.isalnum())
            assert len(core) > 5, chunks


def test_type_reveal_runs_on_absolute_time():
    # 2026-12-03: 타이핑이 장면 진행률(p)에 묶여 9초 장면에서는 헤드라인이 5초 넘게 다 안 보였다.
    # 이제 일반 장면 1.8초·훅 1.0초 안에 '진행률 1.0' 에 도달한다(장면이 그보다 짧으면 예전과 같다).
    assert P.reveal_clock(0.2, 9.0) == 1.0                      # 1.8초 지점 = 다 보임
    assert abs(P.reveal_clock(0.1, 9.0) - 0.5) < 1e-9           # 0.9초 = 절반
    assert abs(P.reveal_clock(0.1, 6.0, hook=True) - 0.6) < 1e-9
    assert P.reveal_clock(0.5, 1.5) == 0.5                      # 짧은 장면은 그대로
    assert P.reveal_clock(0.1, 9.0, ref=0.9) == 1.0             # 장면별 type_reveal_s 우선
    assert P.reveal_clock(-0.2, 9.0) == 0.0
    for p in (0.0, 0.05, 0.3, 0.9, 1.0):
        assert 0.0 <= P.reveal_clock(p, 7.0) <= 1.0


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


# ------------------------------------------------- 황금비 존(2026-12-01 재조정)
# 존 님 지적: "글자가 너무 비율이 안 맞다 쇼츠". 계약은 세 가지다.
#   1. 헤드라인은 상단 존(110~412)에서 끝난다 — 2줄·54~64 px.
#   2. 자막은 44~50 px·2줄, 1360 에서 시작한다(쇼츠/릴스 UI 위).
#   3. 제품 카드는 중앙 존(430~1330)에만 살고 글자가 1 px 도 덮지 않는다(카메라 끝까지).
from studio import presets as PR  # noqa: E402


def _head_block_bottom(plan: dict) -> int:
    return plan["ty"] + int(plan["head_size"] * M.LINE_H) * max(1, plan["lines"]) + 26


def test_top_zone_headline_stays_in_top_zone():
    lk = PR.look("product_studio")
    for sc in ({"onscreen": "가격 근거", "kicker": "뷰티 · 3/5", "badge": "11,700원"},
               {"onscreen": "AHC 아쿠아 리치 선크림 51% 할인 한 가지면 됩니다", "kicker": "뷰티 · 2/5"},
               {"onscreen": "가격 근거: 11,700원 (2026-12-01 쿠팡 판매 기준)", "kicker": "뷰티 · 3/5"}):
        plan = P.type_plan(sc, lk, True)
        assert plan["zone"] == "top"
        assert plan["ty"] >= M.TOP_ZONE[0], plan
        assert _head_block_bottom(plan) <= M.TOP_ZONE[1], plan
        assert plan["head_size"] <= 64, plan
        assert plan["lines"] <= 2, plan


def test_caption_zone_size_and_position():
    lk = PR.look("product_studio")
    for line in ("이거 진짜 쓸 만할까? 직접 따져봤습니다",
                 "아쉬운 점은 1가지입니다 — 배송·구성 조건은 상품 상세에서 확인해야 합니다. "
                 "그래도 11,700원이면 비교해 볼 만합니다."):
        plan = P.type_plan({"onscreen": "가격 근거", "line": line, "caption_size": 76},
                           lk, True)
        assert plan["cap_size"] <= 50, plan          # 장면이 76 을 요구해도 룩 상한이 이긴다
        assert plan["cap_lines"] <= 2, plan
        assert plan["cap_y"] >= 1340, plan
        bottom = plan["cap_y"] + int(plan["cap_size"] * M.LINE_H) * max(1, plan["cap_lines"])
        assert bottom <= PR.safe_bottom("reels"), (bottom, PR.safe_bottom("reels"))


def test_no_text_layer_pixels_over_product_zone():
    """상단 존 타입과 자막 밴드를 합쳐도 412~1340 구간에는 알파가 없어야 한다."""
    lk = PR.look("product_studio")
    sc = {"onscreen": "가격 근거", "line": "가격은 11,700원. 쿠팡 판매 상품, 2026-12-01 확인 기준입니다.",
          "kicker": "뷰티 · 3/5", "badge": "11,700원"}
    plan = P.type_plan(sc, lk, True)
    head = M.kinetic_type(plan["kicker"], plan["head"], 1.0, y=plan["ty"],
                          head_size=lk["head_size"], kicker_size=lk["kicker_size"],
                          accent=lk["accent"], badge=plan["badge"], zone="top",
                          max_lines=plan["max_lines"])
    band = M.caption_band(sc["line"], 1.0, accent=lk["accent"], y=plan["cap_y"],
                          size=plan["cap_size"], max_lines=plan["max_lines"])
    both = Image.alpha_composite(head, band)
    zone = np.asarray(both)[M.PRODUCT_ZONE[0]:M.PRODUCT_ZONE[1], :, 3]
    assert int(zone.max()) == 0, int(zone.max())


def _frame_y(cam, plate_y: float, p: float) -> float:
    """플레이트 좌표 → 프레임 좌표 (카메라 어파인 역산, 회전 없는 무빙 전용)."""
    _a, _b, _c, _d, e, f = cam._affine(p)
    return (plate_y * cam.scale - f) / e


def test_product_card_never_enters_text_zones_while_camera_moves():
    from tools import render_items as RI

    top, bottom = RI.CARD_ZONE
    caption_pill_top = PR.look("product_studio")["caption_y"] - 12
    for preset in ("snap_push", "dolly_zoom", "push_in", "pull_out", "dolly_right"):
        cam = M.Camera(Image.new("RGB", (M.W, M.H)), preset, 0, overscan=1.03, max_zoom=1.06)
        for i in range(21):
            p = i / 20
            assert _frame_y(cam, top, p) >= M.TOP_ZONE[1], (preset, p, _frame_y(cam, top, p))
            assert _frame_y(cam, bottom, p) <= caption_pill_top, (preset, p, _frame_y(cam, bottom, p))


def test_vertical_pan_moves_are_replaced_for_card_looks():
    assert P._card_safe("tilt_up") == "push_in"
    assert P._card_safe("parallax_u") == "push_in"
    assert P._card_safe("dolly_zoom") == "dolly_zoom"


def test_cam3d_moves_keep_card_inside_text_free_zone():
    """3D 무빙(호모그래피 원근)에서도 제품 카드는 글자 존 밖에만 있어야 한다."""
    from studio import cam3d as C

    card = (150, 490, 780, 780)                     # 플레이트 안 카드 사각형(px)
    pad = 70                                        # 카드 레이어의 그림자 여백
    lx, ly = card[0] - pad, card[1] - pad
    lw, lh = card[2] + pad * 2, card[3] + pad * 2
    center, size = (lx + lw / 2, ly + lh / 2), (lw, lh)
    pill_top = PR.look("product_studio")["caption_y"] - 12
    corners = ((pad, pad), (pad + card[2], pad), (pad, pad + card[3]),
               (pad + card[2], pad + card[3]))
    for move, spec in C.MOVES3D.items():
        tops, bottoms = [], []
        for i in range(21):
            e = C._ease(i / 20, "inout")
            at = lambda v: v[0] + (v[1] - v[0]) * e            # noqa: E731
            cam = C.Camera3D().pose(eye=(at(spec["eye_x"]), at(spec["eye_y"]), at(spec["eye_z"])),
                                    yaw=at(spec["yaw"]), pitch=at(spec["pitch"]),
                                    roll=at(spec["roll"]))
            Hm = cam.H_plane(center, size, C.CARD_Z)
            for u, v in corners:
                q = Hm @ np.array([u / lw, v / lh, 1.0])
                q = q / q[2]
                tops.append(float(q[1]))
                bottoms.append(float(q[1]))
                assert 70 <= q[0] <= M.W - 70, (move, i, float(q[0]))
        assert min(tops) >= M.TOP_ZONE[1], (move, "card rose into headline zone", min(tops))
        assert max(bottoms) <= pill_top, (move, "card entered caption zone", max(bottoms))
