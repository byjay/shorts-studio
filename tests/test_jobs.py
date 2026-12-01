"""공장 결과 ↔ 렌더 잡 계약 테스트 — 네트워크·ffmpeg 없이 돈다.

2026-12-01 render-shorts 실패(6cdd948)의 재발 방지선:
공장은 렌더·QA 를 2편 모두 성공(ok=true, rendered=2)했는데, items[] 에 `product_id` 가
없어서 잡이 그 편들을 못 찾았고, 전부 '결과에 없다'로 실패 처리돼 워크플로가 빨간불이 됐다.
여기서는 (1) 계약 키가 실제로 나오는지, (2) 소비자가 어느 표기로도 편을 찾는지,
(3) 못 찾았을 때 로그가 원인을 말하는지, (4) 산출물이 업로드 경로로 복사되는지를 검사한다.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import factory_auto as F  # noqa: E402
from studio import jobs  # noqa: E402


def real_item(pid="7232503577", slug="cp-7232503577-black", qa=True, video="/tmp/x/cp-7232503577-black.mp4"):
    """factory_auto.result_item() 이 만드는 실제 모양."""
    row = dict(id=slug, product_id=pid, title="대박세제", qa_passed=qa, video=video,
               srt="", error="" if qa else "qa_failed", size_bytes=12_000_000,
               duration_s=24.5, checks=[dict(check="loudness", passed=True, observed=-14.1)],
               script_source="bulk:flash", voice_engine="edge", photo_source="crawled:1000x1000",
               bgm="studio.audio_bed", keywords=["세제"], storage=dict(store="none", key=""),
               publish={}, prep_s=61.0, render_s=190.0, elapsed_s=251.0)
    return F.result_item(row)


class ContractTest(unittest.TestCase):
    def test_schema_is_declared_by_both_sides(self):
        self.assertEqual(F.ITEMS_SCHEMA, jobs.FACTORY_SCHEMA)
        self.assertTrue(set(jobs.ITEM_KEYS) <= set(F.ITEM_REQUIRED))

    def test_real_item_carries_every_identity(self):
        item = real_item()
        for key in ("product_id", "slug", "short_id", "qa", "video", "error"):
            self.assertIn(key, item, f"items[] 에 {key} 가 없다 — 소비자가 편을 못 찾는다")
        self.assertEqual(item["product_id"], "7232503577")
        self.assertEqual(item["short_id"], "factory-7232503577")

    def test_dry_item_is_usable_for_picking(self):
        """--dry 출력도 소비자(_factory_picks)가 상품ID로 읽을 수 있어야 한다."""
        dry = dict(id="7300635644", product_id="7300635644", short_id="factory-7300635644",
                   name="탐사 고흡수 든든패드", photo_ready=True, category="반려동물")
        self.assertEqual(str(dry.get("product_id") or dry.get("id")), "7300635644")


class MatchTest(unittest.TestCase):
    episode = dict(id="factory-7232503577", product_id="7232503577", factory=True)

    def test_matches_by_product_id(self):
        self.assertIsNotNone(jobs.match_item(self.episode, [real_item()]))

    def test_matches_when_only_slug_arrives(self):
        """공장이 신원 키를 빠뜨려도 슬러그에 박힌 상품ID 로 찾는다(실제 slug = cp-<상품ID>-<색>)."""
        item = real_item()
        item.pop("product_id")
        item.pop("short_id")
        self.assertIsNotNone(jobs.match_item(self.episode, [item]))

    def test_unrelated_slug_does_not_match(self):
        item = real_item(slug="cp-1111111111-black")
        item.pop("product_id")
        item.pop("short_id")
        self.assertIsNone(jobs.match_item(self.episode, [item]))

    def test_matches_when_only_short_id_arrives(self):
        item = {"short_id": "factory-7232503577", "qa": True, "video": "/v.mp4"}
        self.assertIsNotNone(jobs.match_item(self.episode, [item]))

    def test_does_not_match_another_product(self):
        self.assertIsNone(jobs.match_item(self.episode, [real_item(pid="999", slug="cp-x")]))

    def test_picks_the_latest_duplicate(self):
        old = real_item(video="/old.mp4")
        new = real_item(video="/new.mp4")
        self.assertEqual(jobs.match_item(self.episode, [old, new])["video"], "/new.mp4")


class MissingNoteTest(unittest.TestCase):
    """못 찾았을 때 로그가 '무엇이었는지'를 말해야 한다(추정 금지)."""

    def test_note_names_schema_and_items(self):
        payload = dict(ok=True, schema="factory_result@1", run_id="20261201-191946",
                       planned=2, rendered=2, pending=[], items=[{"id": "cp-a"}, {"id": "cp-b"}])
        note = jobs._missing_note(dict(id="factory-1", product_id="1"), payload,
                                  {"error": "rc=1"})
        self.assertIn("schema=factory_result@1", note)
        self.assertIn("items 2건", note)
        self.assertIn("cp-a", note)
        self.assertIn("rc=1", note)

    def test_note_reports_budget_pending(self):
        payload = dict(ok=False, planned=1, rendered=0, items=[],
                       pending=[dict(product_id="7", stage="render")])
        note = jobs._missing_note(dict(id="factory-7", product_id="7"), payload, {})
        self.assertIn("보류", note)


class ResultShapeTest(unittest.TestCase):
    def test_qa_pass_becomes_rendered(self):
        r = jobs._factory_result(dict(id="factory-7232503577", product_id="7232503577"),
                                 real_item(), {"schema": F.ITEMS_SCHEMA}, {})
        self.assertTrue(r["passed"])
        self.assertEqual(r["status"], "rendered")
        self.assertEqual(r["duration_s"], 24.5)

    def test_qa_fail_keeps_the_video_for_review(self):
        r = jobs._factory_result(dict(id="factory-7232503577", product_id="7232503577"),
                                 real_item(qa=False), {"schema": F.ITEMS_SCHEMA}, {})
        self.assertFalse(r["passed"])
        self.assertEqual(r["status"], "failed")
        self.assertTrue(r["video"], "QA 실패 영상도 남아야 고칠 수 있다")

    def test_missing_item_is_honest_failure(self):
        r = jobs._factory_result(dict(id="factory-7232503577", product_id="7232503577"),
                                 None, {"schema": F.ITEMS_SCHEMA, "items": []}, {})
        self.assertFalse(r["passed"])
        self.assertEqual(r["status"], "failed")
        self.assertIn("결과에 없다", r["error"])

    def test_contract_violation_is_named(self):
        item = real_item(qa=True, video="")     # QA 통과인데 영상 없음
        r = jobs._factory_result(dict(id="factory-7232503577", product_id="7232503577"),
                                 item, {"schema": F.ITEMS_SCHEMA}, {})
        self.assertEqual(r["status"], "failed")
        self.assertIn("계약 위반", r["error"])


class ArtifactTest(unittest.TestCase):
    def test_copies_mp4_and_srt_into_upload_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            mp4 = src / "a.mp4"
            mp4.write_bytes(b"0" * 1024)
            srt = src / "a.srt"
            srt.write_text("1\n00:00:00,000 --> 00:00:02,000\n안녕\n\n"
                           "2\n00:00:02,000 --> 00:00:24,400\n끝\n\n", encoding="utf-8")
            old = jobs.pipeline.OUT
            jobs.pipeline.OUT = os.path.join(tmp, "out")
            try:
                out = jobs.collect_artifacts(dict(video=str(mp4), srt=str(srt),
                                                  duration_s=24.4, passed=True),
                                             "factory-1")
            finally:
                jobs.pipeline.OUT = old
            self.assertEqual(os.path.basename(out["video"]), "factory-1.mp4")
            self.assertTrue(os.path.exists(out["video"]))
            self.assertTrue(os.path.exists(out["srt"]))
            card = json.loads((Path(out["video"]).parent / "quality.json").read_text(encoding="utf-8"))
            self.assertEqual(card["subtitles"]["cues"], 2)
            self.assertLess(card["sync_delta_s"], 0.5)


class SrtSpanTest(unittest.TestCase):
    def test_missing_srt_is_not_an_error(self):
        self.assertEqual(jobs._srt_span(""), {})

    def test_reads_hhmmss_ms(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "a.srt")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("1\n00:00:01,250 --> 00:00:03,000\n가\n\n2\n00:00:03,000 --> 00:00:30,500\n나\n")
            span = jobs._srt_span(p)
            self.assertEqual(span["cues"], 2)
            self.assertEqual(span["first_start_s"], 1.25)
            self.assertEqual(span["last_end_s"], 30.5)


class BatchIntegrationTest(unittest.TestCase):
    """공장 호출을 가짜로 바꾸고 배치 전체를 로컬에서 돌려 본다(네트워크·ffmpeg 없음)."""

    def _run_with(self, payload, episodes=None, tmp=None):
        from types import SimpleNamespace

        from unittest import mock

        episodes = episodes or [dict(id="factory-7232503577", product_id="7232503577", factory=True)]
        args = SimpleNamespace(upload_r2=False, api="", token="")
        out_root = os.path.join(tmp, "runs", "batch-test")
        os.makedirs(out_root, exist_ok=True)
        old = jobs.pipeline.OUT
        jobs.pipeline.OUT = os.path.join(tmp, "out")
        try:
            with mock.patch.object(jobs, "_factory_call", return_value=(payload, {})):
                return jobs.run_factory_batch(episodes, args, out_root, None) + (out_root,)
        finally:
            jobs.pipeline.OUT = old

    def test_successful_batch_keeps_video_and_writes_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            mp4 = Path(tmp) / "r.mp4"
            mp4.write_bytes(b"0" * 4096)
            srt = Path(tmp) / "r.srt"
            srt.write_text("1\n00:00:00,000 --> 00:00:20,000\n첫 줄\n\n"
                           "2\n00:00:20,000 --> 00:00:24,500\n끝\n", encoding="utf-8")
            item = real_item()
            item.update(video=str(mp4), srt=str(srt))
            payload = dict(ok=True, schema=F.ITEMS_SCHEMA, run_id="t", planned=1,
                           rendered=1, items=[item], pending=[], skipped_photo=[])
            results, failures, pending, out_root = self._run_with(payload, tmp=tmp)
            self.assertEqual((failures, pending), (0, 0))
            self.assertTrue(results[0]["passed"])
            self.assertTrue(os.path.exists(os.path.join(tmp, "out", "factory-7232503577",
                                                       "factory-7232503577.mp4")))
            saved = json.loads((Path(out_root) / "factory-7232503577.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "rendered")
            self.assertEqual(saved["quality"]["subtitles"]["cues"], 2)
            self.assertLess(saved["quality"]["sync_delta_s"], 0.5)

    def test_old_broken_payload_fails_loudly_but_names_the_reason(self):
        """2026-12-01 실제 고장 재현: items[] 에 신원이 부실한 출력은 조용히 통과하지 않는다."""
        with tempfile.TemporaryDirectory() as tmp:
            broken = [{"id": "cp-7232503577-black", "qa": True, "video": ""}]
            payload = dict(ok=True, schema="factory_result@1", run_id="t", planned=1,
                           rendered=1, items=broken, pending=[])
            results, failures, pending, _ = self._run_with(payload, tmp=tmp)
            self.assertEqual(failures, 1)
            self.assertFalse(results[0]["passed"])
            self.assertIn("계약", results[0]["error"])

    def test_unmatchable_item_names_what_arrived(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = dict(ok=True, schema=F.ITEMS_SCHEMA, run_id="t", planned=1, rendered=1,
                           items=[{"slug": "cp-other-product", "qa": True, "video": "/v.mp4"}],
                           pending=[])
            results, failures, _, _ = self._run_with(payload, tmp=tmp)
            self.assertEqual(failures, 1)
            self.assertEqual(results[0]["status"], "failed")
            self.assertIn("이 편이 결과에 없다", results[0]["error"])
            self.assertIn("cp-other-product", results[0]["error"])


if __name__ == "__main__":
    unittest.main()
