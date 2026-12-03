"""순차 업로드 후 자동 삭제 판정 — 하나라도 미확인이면 절대 지우지 않는다."""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from publish import cleanup, log  # noqa: E402
from publish.channels.base import ChannelResult, Outcome  # noqa: E402
from publish.job import PublishJob  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Tmp:
    """허용 루트(state/) 안에 임시 렌더 폴더를 만든다 — cleanup 은 repo 밖을 거부한다."""

    def __enter__(self):
        base = os.path.join(ROOT, "state")
        os.makedirs(base, exist_ok=True)
        self.dir = tempfile.mkdtemp(prefix="test-cleanup-", dir=base)
        self.video = os.path.join(self.dir, "v.mp4")
        with open(self.video, "wb") as f:
            f.write(b"x" * 32)
        return self

    def __exit__(self, *exc):
        shutil.rmtree(self.dir, ignore_errors=True)


def _ok(name, rid="abc123"):
    return ChannelResult(name, name, Outcome.OK, remote_id=rid, url=f"https://x/{rid}")


class TestCleanupVerdict(unittest.TestCase):
    def test_all_confirmed_and_keep_option(self):
        with _Tmp() as t:
            job = PublishJob(id="j1", video=t.video, channels=["youtube", "naver_clip"])
            results = [_ok("youtube"), _ok("naver_clip", "n9")]
            p = cleanup.plan(job, results)
            self.assertFalse(p["deletable"]) if p["keep"] else self.assertTrue(p["deletable"])
            rec = cleanup.run(job, results, keep=True)
            self.assertFalse(rec["deletable"])
            self.assertTrue(os.path.exists(t.video), "keep=True 인데 지웠다")

    def test_one_skipped_keeps_everything(self):
        with _Tmp() as t:
            job = PublishJob(id="j2", video=t.video, channels=["youtube", "instagram"])
            results = [_ok("youtube"),
                       ChannelResult("instagram", "Instagram", Outcome.SKIPPED, detail="세션 없음")]
            rec = cleanup.run(job, results)
            self.assertFalse(rec["deletable"])
            self.assertTrue(os.path.exists(t.video))
            self.assertEqual(rec["blocked"][0]["channel"], "instagram")

    def test_ok_without_identifier_is_not_confirmed(self):
        with _Tmp() as t:
            job = PublishJob(id="j3", video=t.video, channels=["youtube"])
            results = [ChannelResult("youtube", "YouTube", Outcome.OK, detail="id 없음")]
            rec = cleanup.run(job, results)
            self.assertFalse(rec["deletable"])
            self.assertTrue(os.path.exists(t.video))

    def test_missing_channel_result_keeps(self):
        with _Tmp() as t:
            job = PublishJob(id="j4", video=t.video, channels=["youtube", "tiktok"])
            rec = cleanup.run(job, [_ok("youtube")])
            self.assertFalse(rec["deletable"])
            self.assertEqual(rec["blocked"][0]["outcome"], "MISSING")

    def test_deletes_and_logs_when_all_confirmed(self):
        with _Tmp() as t:
            job = PublishJob(id="j5", video=t.video, channels=["youtube"])
            log_path = os.path.join(t.dir, "publish_log.jsonl")
            rec = cleanup.run(job, [_ok("youtube")])
            self.assertTrue(rec["deletable"], rec)
            self.assertFalse(os.path.exists(t.video), "전부 확인됐는데 지우지 않았다")
            self.assertFalse(os.path.exists(t.dir), "렌더 폴더가 남았다")
            # 원장에 cleanup 기록이 남는다
            rows = [r for r in log.records(30) if r.get("action") == "cleanup" and r.get("job") == "j5"]
            self.assertTrue(rows, "publish_log.jsonl 에 cleanup 기록이 없다")
            self.assertEqual(rows[-1]["deleted"], rec["deleted"])

    def test_outside_repo_path_is_refused(self):
        job = PublishJob(id="j6", video="/etc/hostname", channels=["youtube"])
        p = cleanup.plan(job, [_ok("youtube")])
        self.assertIn("targets", p)
        self.assertEqual(p["targets"], [], "repo 밖 경로를 삭제 대상에 넣었다")

    def test_should_cleanup_predicate(self):
        job = PublishJob(id="j7", channels=["youtube"])
        self.assertTrue(cleanup.should_cleanup(job, [_ok("youtube")]))
        self.assertFalse(cleanup.should_cleanup(job, [ChannelResult("youtube", "y", Outcome.UNCONFIRMED)]))


if __name__ == "__main__":
    unittest.main()
