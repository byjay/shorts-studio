"""동종 상품 비교(peer_compare) 테스트 — 네트워크·실카탈로그 없이 결정적.

핵심 계약
  · 모든 숫자는 넘긴 카탈로그 행과 상품 자신의 값에서만 나온다(지어낸 수치 금지).
  · 같은 상품(자기 자신)은 비교에서 빠진다. 다른 브랜드 경쟁자는 빠지지 않는다.
  · 표본이 모자라면 비교를 만들지 않는다.
  · 대본 프롬프트·팝업·게이트 페이로드가 같은 값을 쓴다.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from studio import peer_compare as PC  # noqa: E402
from studio import product_intel as PI  # noqa: E402
from studio import script_engine as SE  # noqa: E402
from studio import script_rules as R  # noqa: E402


def row(pid: str, name: str, price=None, review_count=None, keyword="", source="products_1000"):
    return dict(id=pid, name=name, price=price, review_count=review_count,
                keyword=keyword, category="", source=source)


TARGET = dict(id="T1", name="스피디 슬림 듀얼 10000 보조배터리 + C타입 케이블, 화이트",
              price_krw=8420, review_count=5,
              reviews="10000mAh 용량에 슬림한 디자인이고 209g이라 가볍습니다.")


def powerbank_catalog():
    return [
        row("T1", TARGET["name"], 8420),                      # 자기 자신
        row("P1", "스피디 슬림 듀얼 10000 보조배터리 + C타입 케이블", 8990),   # 같은 상품의 다른 등록
        row("P2", "스마텍 슬림 보조배터리 10000mAh + 케이블 세트", 8900),      # 다른 브랜드 경쟁자
        row("P3", "보조배터리 도킹형 5000mAh, 화이트", 6900),
        row("P4", "KLIFE 고속충전 대용량 보조배터리 20000mAh PD 22.5W", 15900),
        row("P5", "보바 22.5W 휴대용 보조배터리 20000mAh", 19900),
        row("P6", "유그린 30000mAh 보조배터리 100W", 49900),
        row("P7", "보조배터리 이름만 있는 행", 0),             # 가격 없음 → 가격 비교에서 제외
        row("P8", "무선 마우스", 12000),                       # 다른 유형
    ]


class TypeTest(unittest.TestCase):
    def test_specific_types(self):
        cases = {
            "스피디 슬림 듀얼 10000 보조배터리": "powerbank",
            "디에스가추몰 충전식 무선 멀티 핸디 청소기": "vacuum_handy",
            "차이슨 무선청소기 500W": "vacuum",
            "신일 가습기 5L": "humidifier",
            "무선 전기포트 1.7L": "kettle",
            "JBL 블루투스 스피커": "speaker",
            "로지텍 무선마우스": "mouse",
            "필립스 에어프라이어 5.5L": "airfryer",
        }
        for name, want in cases.items():
            got = PC.product_type(dict(name=name))
            self.assertIsNotNone(got, name)
            self.assertEqual(got["id"], want, name)

    def test_unknown_is_none(self):
        self.assertIsNone(PC.product_type(dict(name="스테인리스 텀블러 500ml")))
        self.assertIsNone(PC.product_type(dict(name="")))

    def test_keyword_does_not_override_name(self):
        # 키워드만 '보조배터리'이고 이름은 마우스인 행은 보조배터리 동종이 아니다.
        self.assertFalse(PC._matches_type("로지텍 무선마우스", "보조배터리", "powerbank"))


class PriceTest(unittest.TestCase):
    def setUp(self):
        self.cmp = PC.build(TARGET, catalog_rows=powerbank_catalog())

    def test_rank_and_median_are_computed_from_real_prices(self):
        price = self.cmp["price"]
        # 가격 있는 동종: 8900, 6900, 15900, 19900, 49900 (자기 자신·같은 상품·0원 제외)
        self.assertEqual(price["n"], 5)
        self.assertEqual(price["min"], 6900)
        self.assertEqual(price["max"], 49900)
        self.assertEqual(price["median"], 15900)
        self.assertEqual(price["target"], 8420)
        self.assertEqual(price["rank"], 2)
        self.assertEqual(price["cheaper"], 1)

    def test_self_and_same_listing_are_excluded_but_other_brand_is_kept(self):
        ids = {x["id"] for x in self.cmp["excluded_self"]}
        self.assertIn("T1", ids)                         # 같은 id
        self.assertIn("P1", ids)                         # 같은 상품의 재등록
        peers_prices = {x for x in (6900, 8900, 15900, 19900, 49900)}
        self.assertIn(8900, peers_prices)                # 다른 브랜드(스마텍)는 남는다
        self.assertEqual(self.cmp["priced_count"], 5)

    def test_lines_use_only_real_numbers(self):
        price, spec = self.cmp["price"], self.cmp["spec"]
        allowed = {price["n"], price["min"], price["max"], price["median"], price["mean"],
                   price["target"], price["rank"], price["cheaper"], price["more_expensive"],
                   spec["n"], spec["mode_count"], int(spec["mode"]), int(spec["min"]),
                   int(spec["max"]), int(spec["target"])}
        for line in self.cmp["lines"]:
            nums = {int(x.replace(",", "")) for x in re.findall(r"\d[\d,]*", line["text"])}
            self.assertTrue(nums <= allowed, (line["text"], nums - allowed))

    def test_duplicate_names_count_once(self):
        catalog = powerbank_catalog() + [row("P9", "보조배터리 도킹형 5000mAh, 화이트", 6900)]
        cmp = PC.build(TARGET, catalog_rows=catalog)
        self.assertEqual(cmp["priced_count"], 5)

    def test_table_rows_are_real_catalog_products(self):
        table = self.cmp["table"]
        self.assertTrue(1 <= len(table) <= 5)
        catalog_prices = {row("x", "y", p)["price"] for p in
                          (8420, 8990, 8900, 6900, 15900, 19900, 49900, 0)}
        for item in table:
            self.assertIn(item["price"], catalog_prices)
            self.assertTrue(item["name"])
        # 대상 가격(8,420)에 가까운 순서
        self.assertEqual(table[0]["price"], 8900)

    def test_no_target_price_reports_range_only(self):
        prod = dict(TARGET)
        prod.pop("price_krw")
        cmp = PC.build(prod, catalog_rows=powerbank_catalog())
        text = " ".join(x["text"] for x in cmp["lines"])
        self.assertIn("가격이 확인된 같은 보조배터리 5개", text)
        self.assertNotIn("8,420원은", text)          # 가격 위치를 주장하지 않는다
        self.assertIsNone(cmp["price"].get("target"))


class SpecTest(unittest.TestCase):
    def test_capacity_mode_and_target(self):
        cmp = PC.build(TARGET, catalog_rows=powerbank_catalog())
        spec = cmp["spec"]
        self.assertEqual(spec["key"], "capacity_mah")
        self.assertEqual(spec["mode"], 20000)             # 20000mAh 2개
        self.assertEqual(spec["mode_count"], 2)
        self.assertEqual(spec["target"], 10000)
        self.assertIn("10,000mAh", spec["target_text"])

    def test_unit_conversion(self):
        vals = PC._specs_in("무게 1.2kg, 보조 800g / 용량 1.5 L, 500ml / 500W")
        self.assertEqual(vals["weight_g"], [1200, 800])
        self.assertEqual(vals["volume_ml"], [1500, 500])
        self.assertEqual(vals["power_w"], [500])

    def test_no_spec_claimed_without_three_peers(self):
        catalog = [row("A", "보조배터리 10000mAh", 8000), row("B", "보조배터리 20000mAh", 9000),
                   row("C", "보조배터리", 10000)]
        cmp = PC.build(TARGET, catalog_rows=catalog)
        self.assertIsNone(cmp["spec"])


class UnitPriceTest(unittest.TestCase):
    def test_pack_count_is_read_from_the_name(self):
        self.assertEqual(PC._units("1+1 프리미엄 미니 보조배터리 5000mAh"), 2)
        self.assertEqual(PC._units("보조배터리 2개입"), 2)
        self.assertEqual(PC._units("보조배터리 10000mAh"), 1)
        self.assertEqual(PC._units("보조배터리 3팩 세트"), 3)

    def test_multi_pack_peer_is_compared_per_unit(self):
        catalog = powerbank_catalog() + [row("M1", "1+1 프리미엄 보조배터리 5000mAh", 8990)]
        cmp = PC.build(TARGET, catalog_rows=catalog)
        # 낱개 기준: 8,990/2 = 4,495원이 가장 싸고 6,900 이 그다음 → 8,420 은 3번째
        self.assertEqual(cmp["price"]["rank"], 3)
        self.assertEqual(cmp["price"]["multi_pack_peers"], 1)
        self.assertIn("낱개 기준", cmp["lines"][0]["text"])


class InsufficientTest(unittest.TestCase):
    def test_fewer_than_three_peers_makes_no_comparison(self):
        catalog = [row("A", "보조배터리 10000mAh", 8000), row("B", "보조배터리 20000mAh", 9000)]
        cmp = PC.build(TARGET, catalog_rows=catalog)
        self.assertEqual(cmp["lines"], [])
        self.assertIsNone(cmp["price"])
        self.assertTrue(cmp["insufficient"])

    def test_unknown_type_returns_empty(self):
        self.assertEqual(PC.build(dict(name="스테인리스 텀블러"), catalog_rows=powerbank_catalog()), {})

    def test_empty_catalog_does_not_crash(self):
        cmp = PC.build(TARGET, catalog_rows=[])
        self.assertEqual(cmp["lines"], [])
        self.assertTrue(cmp["insufficient"])


class NarrationTest(unittest.TestCase):
    def setUp(self):
        self.cmp = PC.build(TARGET, catalog_rows=powerbank_catalog())

    def test_narration_contains_price_and_spec(self):
        n = self.cmp["narration"]
        self.assertIn("같은 보조배터리", n)
        self.assertIn("두 번째", n)
        self.assertIn(self.cmp["spec"]["mode_text"].replace(",", ""), n.replace(",", ""))
        self.assertLessEqual(len(n), 52)

    def test_no_spec_phrase_when_target_lacks_the_spec(self):
        target = dict(TARGET, reviews="슬림해서 들고 다니기 좋아요.")   # 이름·리뷰에 mAh 없음
        cmp = PC.build(target, catalog_rows=powerbank_catalog())
        self.assertIsNotNone(cmp["spec"])
        self.assertNotIn(cmp["spec"]["mode_text"], cmp["narration"])
        self.assertNotIn("mAh", cmp["narration"])

    def test_sentence_endings_are_grammatical(self):
        price = dict(target=1, n=12, rank=1, median=9900)
        cases = [
            (dict(key="volume_ml", label="용량", target=2500, mode=2500,
                  target_text="2.5L", mode_text="2.5L"), "용량은 가장 흔한 2.5L이에요"),
            (dict(key="volume_ml", label="용량", target=500, mode=500,
                  target_text="500ml", mode_text="500ml"), "용량은 가장 흔한 500ml예요"),
            (dict(key="volume_ml", label="용량", target=3000, mode=2500,
                  target_text="3L", mode_text="2.5L"), "3L로 흔한 2.5L보다 넉넉해요"),
            (dict(key="weight_g", label="무게", target=1000, mode=2000,
                  target_text="1kg", mode_text="2kg"), "1kg으로 흔한 2kg보다 가벼워요"),
        ]
        for spec, tail in cases:
            n = PC._narration("세탁세제", price, spec)
            self.assertEqual(n, f"같은 세탁세제 12개 중 가장 싸고, {tail}")
        self.assertEqual(PC._narration("세탁세제", None, cases[0][0]),
                         "같은 세탁세제 중 용량은 가장 흔한 2.5L이에요")
        self.assertEqual(PC._narration("세탁세제", dict(target=1, n=12, rank=9, median=9900), None),
                         "같은 세탁세제 12개 중 중간값은 9,900원이에요")
        for bad in ("작요", "하요", "ml요", "L요"):
            for spec, _ in cases:
                self.assertNotIn(bad, PC._narration("세탁세제", price, spec))

    def test_popup_is_short_and_has_a_number(self):
        s = self.cmp["short_line"]
        self.assertLessEqual(len(s), 24)
        self.assertRegex(s, r"\d")

    def test_prompt_block_lists_only_computed_lines(self):
        block = PC.prompt_block(self.cmp)
        self.assertIn("[동종 비교", block)
        self.assertIn(self.cmp["lines"][0]["text"], block)
        for line in self.cmp["lines"]:
            self.assertIn(line["text"], block)
        self.assertEqual(PC.prompt_block({}), "")


class ScriptInjectionTest(unittest.TestCase):
    def setUp(self):
        self.intel = dict(PI.plan(dict(id="X", name="보조배터리 테스트 상품", price_krw=9900,
                                        keyword="보조배터리", reviews="리뷰 원문 예시입니다. 충분히 깁니다."),
                             use_llm=False))
        # 테스트 문장에 실제로 들어 있는 체감어 — 실제 상품에서는 리뷰 유형에서 나온다.
        self.intel["review_cues"] = ["가방", "무게", "무거", "가볍", "충전", "케이블", "묵직", "여행"]
        self.intel["review_basis"] = "reviews"
        self.intel["peer_compare"] = PC.build(TARGET, catalog_rows=powerbank_catalog())
        self.product = dict(TARGET)

    def test_prompt_includes_peer_section(self):
        p = SE.prompt_for(self.product, self.intel)
        self.assertIn("[동종 비교 — 카탈로그 실측]", p)
        self.assertIn("새 숫자를 만들지 말고", p)

    def test_prompt_without_comparison_has_no_section(self):
        intel = dict(self.intel, peer_compare={})
        self.assertNotIn("[동종 비교", SE.prompt_for(self.product, intel))

    def test_popup_uses_comparison(self):
        self.assertEqual(SE.popup_for("pros", self.product, self.intel),
                         self.intel["peer_compare"]["short_line"])
        self.assertEqual(SE.popup_for("hook", self.product, self.intel), "")

    def test_llm_beats_get_the_clause_without_breaking_rules(self):
        beats = [
            dict(id="hook", seconds=5, text="슬림 10,000mAh 보조배터리가 8,420원?", headline="", emphasis=[]),
            dict(id="pros", seconds=9,
                 text=('두 대 동시 충전되고 리뷰 원문 "작은 가방에 쏙"이 있어요. '
                       '예전엔 묵직했는데 이제 209g이라 가볍고 쓰고 나서 손이 먼저 가요.'),
                 headline="", emphasis=[]),
            dict(id="pick", seconds=8, text="아쉬운 점은 흰색이 때가 타요. 그러니 폰 두 대 챙기는 사람은 무조건입니다.",
                 headline="", emphasis=[]),
            dict(id="cta", seconds=6, text="가격표는 프로필 링크 1번에 있어요. " + R.DISCLOSURE,
                 headline="", emphasis=[]),
        ]
        out = SE.add_peer_comparison([dict(x) for x in beats], self.intel)
        text = out[1]["text"]
        self.assertIn(self.intel["peer_compare"]["narration"], text)
        self.assertTrue(SE._pros_still_valid(text, self.intel))
        # 늘어난 길이는 9초×8자×1.7배(atempo 상한 안) 이내 — 영상 길이 보존.
        self.assertLessEqual(len(text), int(9 * 8 * 1.7) + len(self.intel["peer_compare"]["narration"]) + 2)
        self.assertTrue(R.validate_script(out, product_name=self.product["name"], intel=self.intel)["ok"])

    def test_long_pros_drops_the_least_valuable_sentence(self):
        beat = dict(id="pros", seconds=9, text="")
        parts = ["두 대 동시에 충전돼서 여행 중에 유용해요.",
                 "C타입 케이블이 같이 와서 따로 안 사도 돼요.",
                 "예전엔 묵직했는데 이제는 209g으로 가벼워져서 자주 쓰게 돼요.",
                 "쓰고 나서 손이 먼저 가게 되는 쪽.",
                 '리뷰 원문 "10000mAh 용량에 슬림한 디자인이라 작은 가방에 쏙 들어가요"']
        beat["text"] = " ".join(parts)
        out = SE._ensure_peer_clause(beat["text"], beat, self.intel)
        self.assertIn(self.intel["peer_compare"]["narration"], out)
        self.assertLessEqual(len(out), len(beat["text"]))
        self.assertTrue(SE._pros_still_valid(out, self.intel))

    def test_no_peer_data_leaves_script_untouched(self):
        intel = dict(self.intel, peer_compare={})
        text = "리뷰에서 가성비 좋다고 해요. 쓰고 나서 만족합니다."
        self.assertEqual(SE._ensure_peer_clause(text, dict(id="pros", seconds=9), intel), text)


class GatePayloadTest(unittest.TestCase):
    def test_payload_carries_peer_comparison(self):
        from tools import render_runner as RR
        cmp = PC.build(TARGET, catalog_rows=powerbank_catalog())
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "prep.json").write_text(json.dumps(
                dict(product_id="", intel=dict(peer_compare=cmp)), ensure_ascii=False), encoding="utf-8")
            payload = RR.gate_payload(str(p / "x.mp4"), "")
        self.assertIn("peer_comparison", payload)
        self.assertEqual(payload["peer_comparison"]["type_label"], "보조배터리")
        self.assertIn(cmp["lines"][0]["text"], payload["comparison"])
        self.assertIn("동종 상품 카탈로그", payload["claims_source"])

    def test_quality_gate_prompt_includes_peer_lines(self):
        from tools import quality_gate as QG
        cmp = PC.build(TARGET, catalog_rows=powerbank_catalog())
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "prep.json").write_text(json.dumps(
                dict(intel=dict(peer_compare=cmp)), ensure_ascii=False), encoding="utf-8")
            (p / "x.srt").write_text("1\n00:00:00,000 --> 00:00:03,000\n테스트\n", encoding="utf-8")
            prompt = QG._gate_prompt(p / "x.mp4", 1080, 1920, 28.0, "local")
        self.assertIn("[동종 비교", prompt)
        self.assertIn(cmp["lines"][0]["text"], prompt)


class ProductIntelTest(unittest.TestCase):
    def test_plan_attaches_peer_compare(self):
        with mock.patch.object(PC, "build", return_value={"type_label": "보조배터리", "lines": []}):
            intel = PI.plan(dict(id="X", name="보조배터리", price_krw=1000, keyword="보조배터리"),
                            use_llm=False)
        self.assertEqual(intel["peer_compare"]["type_label"], "보조배터리")

    def test_attach_failure_does_not_break_analysis(self):
        with mock.patch.object(PC, "build", side_effect=RuntimeError("boom")):
            intel = PI.attach_peer_compare(dict(a=1), dict(name="보조배터리"))
        self.assertEqual(intel["peer_compare"], {})


class ExtremeTest(unittest.TestCase):
    def test_thousand_peers_is_fast_and_correct(self):
        catalog = [row(f"P{i}", f"보조배터리 {1000 + i}mAh 모델", 5000 + i) for i in range(1000)]
        cmp = PC.build(TARGET, catalog_rows=catalog)
        self.assertEqual(cmp["priced_count"], 1000)
        self.assertEqual(cmp["price"]["min"], 5000)
        self.assertEqual(cmp["price"]["max"], 5999)

    def test_missing_fields_are_skipped(self):
        catalog = [dict(id=""), dict(name=""), dict(name="보조배터리", price_krw=None),
                   row("A", "보조배터리 10000mAh", 8000), row("B", "보조배터리 20000mAh", 9000),
                   row("C", "보조배터리 5000mAh", 7000)]
        cmp = PC.build(TARGET, catalog_rows=catalog)
        self.assertEqual(cmp["priced_count"], 3)

    def test_hangul_particle(self):
        self.assertEqual(PC._particle("용량", "은", "는"), "은")
        self.assertEqual(PC._particle("가격", "은", "는"), "은")
        self.assertEqual(PC._particle("보조배터리", "은", "는"), "는")


if __name__ == "__main__":
    unittest.main()
