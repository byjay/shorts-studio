"""통합 자동화 파이프라인 테스트 — 오프라인·결정적(네트워크 0, 브라우저 0, 유료 호출 0).

    python3 -m unittest tests.test_autopilot -v

무엇을 고정하는가
1) 단축 링크 도메인은 codeb.app 하나다(blogreet 재도입 금지) — 생성물 전체에서 확인.
2) 파이프라인 6단계가 순서대로 남고, 막힌 단계는 숨기지 않고 blocked/semi 로 적힌다.
3) 검수 없이(--dry) 원고를 '발행 가능'으로 올리지 않는다(hold_review_required).
4) 풀: 계정 8슬롯, designssir6·7 은 logged_out, 배정은 슬롯·모델을 섞고 같은 쌍을 반복하지 않는다.
5) 김뽕 엔진(PROTOCOL v1.0): OK/RATE_LIMITED/AUTH_REQUIRED/알 수 없는 상태의 분류와
   AUTH_REQUIRED 재시도 금지 규칙.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import autopilot_pipeline as AP  # noqa: E402
from studio import pool as P  # noqa: E402
from studio import script_rules  # noqa: E402
from studio import switcher  # noqa: E402

# 운영 박스의 상품 DB(work/product_db_1000)가 없으면 저장소 사본으로 — factory_auto 와 같은 규칙
OPS_PRODUCTS = REPO.parents[1] / "work" / "product_db_1000" / "products_1000.json"
PRODUCTS = OPS_PRODUCTS
if not PRODUCTS.exists():
    PRODUCTS = REPO / "data" / "products_1000.json"


class LinkDomainTest(unittest.TestCase):
    def test_short_origin_is_codeb(self):
        self.assertEqual(AP.SHORT_LINK_ORIGIN, "https://go.codeb.app")
        from publish.job import SHOP_LINK_ORIGIN
        self.assertEqual(SHOP_LINK_ORIGIN, "https://go.codeb.app")

    def test_no_blogreet_in_published_paths(self):
        from publish.gate import _is_affiliate_link
        self.assertTrue(_is_affiliate_link("https://go.codeb.app/cp-1", ""))
        for path in ("publish/job.py", "publish/gate.py", "tools/autopilot_pipeline.py",
                     "publish_all.py", "README.md"):
            text = (REPO / path).read_text(encoding="utf-8")
            self.assertNotIn("go.blogreet.com/", text, f"{path} 에 옛 단축 도메인 링크가 남아 있다")


class ContentTest(unittest.TestCase):
    def setUp(self):
        db = json.loads(PRODUCTS.read_text(encoding="utf-8"))
        self.product = db["products"][0]

    def test_item_passes_rules_and_uses_only_db_values(self):
        item = AP.build_item(self.product, 0, "testrun")
        self.assertEqual(item["status"], "content_ready", item["rules"]["violations"])
        self.assertTrue(any(f"{self.product['price_krw']:,}원" in b["text"]
                            for b in item["script"]["beats"]), item["script"]["beats"])
        self.assertTrue(item["link"]["short_url"].startswith("https://go.codeb.app/"))
        self.assertRegex(item["link"]["slug"], r"^[a-z0-9][a-z0-9-]{1,40}$")
        # 대본은 룰 검사기를 그대로 통과한다(25~32초·훅·단점·CTA·대가성)
        self.assertEqual([b["id"] for b in item["script"]["beats"]],
                         ["hook", "pros", "pick", "cta"])
        result = script_rules.validate_script(item["script"]["beats"],
                                              product_name=self.product["name"])
        self.assertTrue(result["ok"], result["violations"])

    def test_slug_is_unique_per_item(self):
        a = AP.build_item(self.product, 0, "r1")
        b = AP.build_item(self.product, 1, "r1")
        self.assertEqual(a["link"]["slug"], b["link"]["slug"])   # 상품이 같으면 같은 슬러그
        self.assertNotEqual(a["item_id"], b["item_id"])


class PoolTest(unittest.TestCase):
    def test_eight_slots_and_logged_out_are_reported(self):
        slots = P.load_slots()
        self.assertEqual(len(slots), 8)
        by_id = {s.slot_id: s for s in slots}
        for sid in ("kori-dss6", "kori-dss7"):
            self.assertIn(by_id[sid].state, ("logged_out", "api_only"))
        status = P.Pool(slots).status()
        self.assertEqual(status["size"], 8)
        self.assertIn("kori-dss6", status["logged_out"] + status["stale_web"])

    def test_assignment_rotates_slots_and_models(self):
        slots = [P.Slot(slot_id=f"kori-t{i}", alias=f"t{i}", api_key="k", plan="free")
                 for i in range(4)]
        pool = P.Pool(slots, models=("m1", "m2", "m3"))
        got = pool.assignments(6)
        self.assertEqual(len(got), 6)
        self.assertEqual(len({a.slot.slot_id for a in got[:4]}), 4)      # 4계정 모두 참여
        self.assertEqual(len({a.model for a in got[:4]}), 3)             # 모델도 섞인다
        self.assertEqual(len({(a.slot.slot_id, a.model) for a in got}), 6)  # 같은 쌍 반복 없음

    def test_aggregate_votes_counts_and_flags(self):
        votes = [
            dict(slot_id="a", model="m1", data={"verdicts": [{"id": "G1", "verdict": "TRUE"},
                                                             {"id": "G2", "verdict": "FALSE"}]}),
            dict(slot_id="b", model="m2", data={"verdicts": [{"id": "G1", "verdict": "TRUE"},
                                                             {"id": "G2", "verdict": "TRUE"}]}),
            dict(slot_id="c", model="m3", data={"verdicts": [{"id": "G1", "verdict": "TRUE"}]}),
        ]
        agg = P.aggregate_votes(votes)
        self.assertEqual(agg["G1"]["votes"], {"TRUE": 3})
        self.assertTrue(agg["G1"]["unanimous"])
        # 1:1 동률은 '다수'라고 말하지 않는다(보류)
        self.assertEqual(agg["G2"]["majority"], "")
        self.assertTrue(agg["G2"]["tie"])
        self.assertFalse(agg["G2"]["unanimous"])


class EngineProtocolTest(unittest.TestCase):
    def test_classification_matches_protocol_v1(self):
        self.assertEqual(switcher.classify({"ok": True, "state": "OK"}), "success")
        self.assertEqual(switcher.classify({"ok": False, "state": "RATE_LIMITED"}), "retry")
        self.assertEqual(switcher.classify({"ok": False, "state": "AUTH_REQUIRED"}), "human")
        self.assertEqual(switcher.classify({"ok": False, "state": "NO_ACCOUNT"}), "human")
        self.assertEqual(switcher.classify({"ok": False, "state": "SOMETHING_NEW"}), "failed")

    def test_auth_required_never_retries(self):
        self.assertFalse(switcher.retryable({"state": "AUTH_REQUIRED", "code": "AUTH_REQUIRED"}))
        self.assertFalse(switcher.retryable({"state": "ERROR", "code": "TASK_MODE_UNAVAILABLE"}))
        self.assertTrue(switcher.retryable({"state": "RATE_LIMITED", "code": "RATE_LIMITED"}))
        self.assertTrue(switcher.retryable({"state": "ERROR", "code": "HTTP_ERROR"}))

    def test_human_tasks_are_passed_through(self):
        result = {"state": "AUTH_REQUIRED", "human_action": [
            {"kind": "login", "account_id": "web-01", "detail": "로그인 후 reset", "evidence": "2단계 인증"}]}
        tasks = switcher.human_tasks(result)
        self.assertEqual(tasks[0]["kind"], "login")
        self.assertEqual(tasks[0]["account_id"], "web-01")

    def test_job_input_shape(self):
        job = switcher.Job(goal="g", kind="research", meta={"queue": "cori"})
        body = job.as_dict()
        self.assertEqual(body["kind"], "research")
        self.assertEqual(body["max_attempts_per_account"], 1)
        self.assertIn("acceptance", body)

    def test_unreachable_engine_is_an_error_not_a_crash(self):
        result = switcher.submit(switcher.Job(goal="g"), timeout=2,
                                 url="http://127.0.0.1:9", api_token="x")
        self.assertFalse(result["ok"])
        self.assertEqual(switcher.classify(result), "failed")


class PipelineDryRunTest(unittest.TestCase):
    def test_dry_run_marks_all_stages_and_holds_items(self):
        # 전체 드라이런은 운영 박스(work/product_db_1000·repos/gisablog)가 있어야 한다
        if not OPS_PRODUCTS.exists():
            self.skipTest("운영 상품 DB 없음")
        tmp = Path(tempfile.mkdtemp())
        env = {"AUTOPILOT_STATE_DIR": str(tmp / "state"),
               "AUTOPILOT_STATUS_DOC": str(tmp / "status.json")}
        with mock.patch.dict(os.environ, env, clear=False):
            import importlib
            module = importlib.reload(AP)
            code = module.main(["--dry", "--limit", "2", "--json"])
            self.assertEqual(code, 0)
            status = json.loads((tmp / "status.json").read_text(encoding="utf-8"))
        names = [s["stage"] for s in status["stages"]]
        self.assertEqual(names, ["products", "content", "render", "links", "publish",
                                 "sync", "review"])
        render = next(s for s in status["stages"] if s["stage"] == "render")
        self.assertEqual(render["mode"], "skipped")   # --render 없이는 렌더하지 않는다
        for stage in status["stages"]:
            self.assertIn(stage["mode"], ("auto", "semi", "blocked", "skipped"))
        self.assertEqual(status["totals"]["items"], 2)
        self.assertEqual(status["totals"]["links"], 2)
        # 검수 없이는 발행 가능으로 올리지 않는다
        self.assertEqual(status["totals"]["ready"], 0)
        self.assertEqual(status["totals"]["hold"], 2)
        for item in status["items"]:
            self.assertTrue(item["short_url"].startswith("https://go.codeb.app/"))
        # 파일 산출물
        self.assertTrue((tmp / "state" / "last_run.json").exists())
        self.assertTrue(list((tmp / "state").glob("links_*.sql")))
        self.assertTrue(list((tmp / "state").glob("manifest_*.json")))
        # blogreet 흔적 0
        self.assertNotIn("blogreet", json.dumps(status))
        importlib.reload(AP)   # 모듈 전역(경로) 원복


if __name__ == "__main__":
    unittest.main()
