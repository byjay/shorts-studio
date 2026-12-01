"""타이포 배치 테스트 — 가운데 정렬·2줄 균형·강조 박스·수치 팝업(렌더 없이 레이어만)."""
from __future__ import annotations

import os
import sys
import unittest

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio import motion as M  # noqa: E402

ACCENT = (255, 197, 61)


class BalanceTest(unittest.TestCase):
    def test_two_lines_are_balanced(self):
        text = "매일 바르는 선크림 2개에 11,700원 개당 5,850원입니다"
        lines, size, f = M.head_layout([text], 58, M.W - M.MARGIN * 2, max_lines=2)
        self.assertEqual(len(lines), 2)
        wa, wb = M.text_w(lines[0], f), M.text_w(lines[1], f)
        self.assertLess(max(wa, wb) / max(1, min(wa, wb)), 1.6, lines)

    def test_no_line_exceeds_width(self):
        text = "리뷰에서 자주 나오는 발림과 가격 이야기를 한 줄에 다 담아 봅니다"
        lines, size, f = M.head_layout([text], 58, M.W - M.MARGIN * 2, max_lines=2)
        for ln in lines:
            self.assertLessEqual(M.text_w(ln, f), M.W - M.MARGIN * 2 * 0.999)


class CenterAlignTest(unittest.TestCase):
    def test_headline_block_is_centered(self):
        layer = M.kinetic_type("뷰티 · 2/4", ["개당 5,850원꼴"], 0.9, accent=ACCENT,
                               y=262, zone="top", head_size=58, badge="11,700원")
        box = layer.getbbox()
        self.assertIsNotNone(box)
        center = (box[0] + box[2]) / 2
        self.assertLess(abs(center - M.W / 2), 60, box)

    def test_nothing_leaves_margins(self):
        layer = M.kinetic_type("뷰티 · 2/4", ["리뷰가 말한 개당 5,850원꼴"], 1.0, accent=ACCENT,
                               y=262, zone="top", head_size=58)
        box = layer.getbbox()
        self.assertGreaterEqual(box[0], M.MARGIN - 12)
        self.assertLessEqual(box[2], M.W - M.MARGIN + 12)


class EmphasisTest(unittest.TestCase):
    def test_highlight_draws_accent_box(self):
        layer = M.kinetic_type("", ["개당 5,850원꼴"], 1.0, accent=ACCENT, y=262,
                               zone="top", head_size=58, highlight="5,850원")
        px = layer.convert("RGB")
        hits = sum(1 for x in range(0, M.W, 4) for y in range(260, 340, 4)
                   if abs(px.getpixel((x, y))[0] - ACCENT[0]) < 40
                   and abs(px.getpixel((x, y))[1] - ACCENT[1]) < 60)
        self.assertGreater(hits, 20)

    def test_subtitle_emphasis_box(self):
        band = M.caption_band("개당 5,850원꼴이에요 그래서 매일 씁니다", 0.5, accent=ACCENT,
                              y=1336, size=46, emphasis=["5,850원"])
        self.assertEqual(band.size, (M.W, M.H))
        self.assertIsNotNone(band.getbbox())


class PopupTest(unittest.TestCase):
    def test_popup_is_centered_and_visible(self):
        layer = M.number_popup("개당 5,850원", 0.6, accent=ACCENT)
        box = layer.getbbox()
        self.assertIsNotNone(box)
        self.assertLess(abs((box[0] + box[2]) / 2 - M.W / 2), 20)
        self.assertLess(box[3], 1345)      # 자막 밴드 위


if __name__ == "__main__":
    unittest.main()
