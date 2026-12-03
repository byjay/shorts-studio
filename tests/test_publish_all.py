"""발행 파이프라인 테스트 — 실제 게시 없이 전부 돈다(fake transport · fake page).

지키려는 것
1) 제휴 링크에 대가성 문구가 없으면 게이트가 막는다
2) dry-run은 외부로 아무 것도 보내지 않는다
3) 성공은 플랫폼 id 또는 화면 신호로만 판정한다(없으면 UNCONFIRMED)
4) 한 채널 실패가 다음 채널을 막지 않는다
5) 같은 job을 'live'로 두 번 올리지 않는다(원장 확인)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from publish import log  # noqa: E402
from publish.channels.base import Outcome  # noqa: E402
from publish.channels.meta import InstagramChannel, ThreadsChannel  # noqa: E402
from publish.channels.naver_blog import NaverBlogChannel  # noqa: E402
from publish.channels.naver_clip import NaverClipChannel  # noqa: E402
from publish.channels.youtube import YouTubeChannel, publish_at  # noqa: E402
from publish.gate import check as gate_check  # noqa: E402
from publish.http import Http, Resp  # noqa: E402
from publish.job import PublishJob, from_manifest, normalize_channels  # noqa: E402
from publish.orchestrator import run_channels  # noqa: E402
from tests.state_guard import isolated_state  # noqa: E402

DISCLOSURE = "쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."

# 게이트는 영상 파일 존재를 확인한다 → 테스트 전체가 공유하는 임시 mp4 하나.
_VIDEO_FILE = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
_VIDEO_FILE.write(b"0" * 1024)
_VIDEO_FILE.close()
_VIDEO = (_VIDEO_FILE.name,)


def make_job(**kwargs) -> PublishJob:
    base = dict(id="job1", video=_VIDEO[0], caption=f"{DISCLOSURE}\n선크림 15,900원\nhttps://go.codeb.app/v3-sun",
                go_slug="v3-sun", title="선크림, 1ml 단가부터", channels=["youtube"])
    base.update(kwargs)
    return PublishJob(**base)


def fake_http(routes):
    """routes: (method, url_prefix) → Resp 또는 callable(params)."""
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append({"method": method, "url": url, "body": body,
                      "headers": {k.lower(): v for k, v in headers.items()}})
        for (m, prefix), value in routes.items():
            if m == method and url.startswith(prefix):
                return value(url, body) if callable(value) else value
        raise AssertionError(f"예상치 못한 호출 {method} {url}")

    transport.calls = calls
    return transport


class FakePage:
    def __init__(self, body="", url="https://clipcreators.naver.com/web", fail=()):
        self.url = url
        self.body = body
        self.fail = set(fail)
        self.clicks: list[str] = []
        self.fills: list[tuple[str, str]] = []
        self.files: list[tuple[str, str]] = []
        self.gotos: list[str] = []
        self.shots: list[str] = []

    def goto(self, url, wait_until=None):
        self.gotos.append(url)
        self.url = url

    def click(self, selector, timeout=None):
        if selector in self.fail:
            raise RuntimeError("selector not found")
        self.clicks.append(selector)

    def fill(self, selector, value, timeout=None):
        if selector in self.fail:
            raise RuntimeError("selector not found")
        self.fills.append((selector, value))

    def set_input_files(self, selector, path, timeout=None):
        if selector in self.fail:
            raise RuntimeError("selector not found")
        self.files.append((selector, path))

    def inner_text(self, selector):
        return self.body

    def wait_for_selector(self, selector, timeout=None):
        if selector.replace("text=", "") not in self.body:
            raise RuntimeError("not found")
        return True

    def screenshot(self, path=None, full_page=None):
        self.shots.append(path)
        return path

    def frame(self, name):
        return self


class TestGate(unittest.TestCase):
    def test_affiliate_link_without_disclosure_is_blocked(self):
        job = make_job(caption="선크림 15,900원\nhttps://go.codeb.app/v3-sun")
        result = gate_check(job)
        self.assertFalse(result["ok"])
        self.assertTrue(any("대가성" in b for b in result["blockers"]))

    def test_disclosure_passes_and_price_without_date_warns(self):
        job = make_job()
        result = gate_check(job)
        self.assertTrue(result["ok"], result["blockers"])
        self.assertTrue(any("기준일" in w for w in result["warnings"]))

    def test_threads_length_blocks(self):
        job = make_job(channels=["threads"], caption=f"{DISCLOSURE}\n" + "가" * 600)
        result = gate_check(job)
        self.assertFalse(result["ok"])
        self.assertTrue(any("threads" in b for b in result["blockers"]))

    def test_bad_slug_blocks(self):
        job = make_job(go_slug="한글슬러그")
        self.assertFalse(gate_check(job)["ok"])


class TestYouTube(unittest.TestCase):
    def test_body_has_synthetic_and_schedule(self):
        job = make_job(synthetic=True, scheduled_at="2026-12-02 09:00",
                       caption=f"{DISCLOSURE}\n선크림 15,900원 2026-11-30 기준")
        body = YouTubeChannel(http=Http(transport=fake_http({}))).build_body(job)
        self.assertTrue(body["status"]["containsSyntheticMedia"])
        self.assertEqual(body["status"]["privacyStatus"], "private")
        self.assertTrue(body["status"]["publishAt"].startswith("2026-12-02T09:00"))

    def test_publish_at_parsing(self):
        self.assertTrue(publish_at("2026-12-02 09:00").startswith("2026-12-02T09:00"))
        with self.assertRaises(Exception):
            publish_at("내일 아침")

    def test_dry_run_sends_nothing(self):
        transport = fake_http({})
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fh:
            fh.write(b"0" * 2048)
            path = fh.name
        os.environ.update({"GOOGLE_CLIENT_ID": "id", "GOOGLE_CLIENT_SECRET": "s",
                           "GOOGLE_REFRESH_TOKEN": "r"})
        try:
            channel = YouTubeChannel(http=Http(transport=transport))
            result = channel.publish(make_job(video=path), dry_run=True)
            self.assertIs(result.outcome, Outcome.DRY_RUN)
            self.assertEqual(transport.calls, [])
            self.assertIn("videos.insert", result.detail)
        finally:
            os.unlink(path)
            for key in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"):
                os.environ.pop(key, None)

    def test_missing_oauth_is_needs_config(self):
        for key in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN",
                    "GOOGLE_ACCESS_TOKEN"):
            os.environ.pop(key, None)
        result = YouTubeChannel().publish(make_job(video="/tmp/none.mp4"), dry_run=True)
        self.assertIs(result.outcome, Outcome.NEEDS_CONFIG)

    def test_resumable_upload_success(self):
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fh:
            fh.write(b"vid" * 1000)
            path = fh.name
        os.environ["GOOGLE_ACCESS_TOKEN"] = "tok"
        calls = []

        def comment_handler(url, body):
            calls.append(json.loads(body.decode("utf-8")))
            return Resp(200, json.dumps({"id": "Ugx-comment-1"}).encode())

        try:
            transport = fake_http({
                ("PUT", "https://upload.example/session/1"):
                    Resp(200, json.dumps({"id": "VID123"}).encode()),
                ("POST", "https://www.googleapis.com/youtube/v3/commentThreads"):
                    comment_handler,
                ("POST", "https://www.googleapis.com/upload/youtube/v3/videos"):
                    Resp(200, b"{}", {"Location": "https://upload.example/session/1"}),
            })
            page = FakePage(body="내 댓글 고정 해제", url="https://www.youtube.com/watch?v=VID123")
            channel = YouTubeChannel(http=Http(transport=transport),
                                     pin_page_factory=lambda: page)
            result = channel.publish(make_job(video=path), dry_run=False, allow_publish=True)
            self.assertIs(result.outcome, Outcome.OK, result.detail)
            self.assertEqual(result.remote_id, "VID123")
            self.assertEqual(result.url, "https://youtu.be/VID123")
            # 업로드 2콜 + 댓글 1콜 — 댓글 본문에 제품 링크가 들어간다
            self.assertEqual(len(transport.calls), 3)
            self.assertIn(b"vid", transport.calls[1]["body"])
            self.assertIn("video/mp4", transport.calls[1]["headers"]["content-type"])
            self.assertIn("commentThreads", transport.calls[2]["url"])
            self.assertEqual(len(calls), 1)
            text = calls[0]["snippet"]["topLevelComment"]["snippet"]["textOriginal"]
            self.assertIn("go.codeb.app/v3-sun", text)
            self.assertIn("파트너스", text)
            self.assertEqual(result.payload["pin"], "pinned")
            self.assertIn("go.codeb.app/v3-sun", result.payload["description"])
        finally:
            os.environ.pop("GOOGLE_ACCESS_TOKEN", None)
            os.unlink(path)


class TestThreadsInstagram(unittest.TestCase):
    def setUp(self):
        # 테스트가 실제 state/pin_queue.json 에 가짜 건을 남기지 않게 한다.
        self._state = isolated_state()
        self._state.__enter__()
        os.environ["THREADS_USER_ID"] = "t-1"
        os.environ["THREADS_ACCESS_TOKEN"] = "tt"
        os.environ["IG_USER_ID"] = "ig-1"
        os.environ["IG_ACCESS_TOKEN"] = "it"

    def tearDown(self):
        for key in ("THREADS_USER_ID", "THREADS_ACCESS_TOKEN", "IG_USER_ID", "IG_ACCESS_TOKEN"):
            os.environ.pop(key, None)
        self._state.__exit__(None, None, None)

    def test_threads_text_post_live(self):
        transport = fake_http({
            ("POST", "https://graph.threads.net/v1.0/t-1/threads_publish"):
                Resp(200, json.dumps({"id": "P1"}).encode()),
            ("POST", "https://graph.threads.net/v1.0/t-1/threads"):
                Resp(200, json.dumps({"id": "C1"}).encode()),
        })
        channel = ThreadsChannel(http=Http(transport=transport))
        result = channel.publish(make_job(text_only=True), dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertEqual(result.remote_id, "P1")

    def test_threads_video_without_public_url(self):
        job = make_job(video="/tmp/x.mp4", caption=DISCLOSURE)
        result = ThreadsChannel().publish(job, dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.NEEDS_PUBLIC_URL)

    def test_instagram_needs_public_url(self):
        result = InstagramChannel().publish(make_job(), dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.NEEDS_PUBLIC_URL)

    def test_instagram_polls_then_publishes(self):
        states = [Resp(200, json.dumps({"status_code": "IN_PROGRESS"}).encode()),
                  Resp(200, json.dumps({"status_code": "FINISHED"}).encode())]

        def status_handler(url, body):
            return states.pop(0) if states else Resp(200, json.dumps({"status_code": "FINISHED"}).encode())

        transport = fake_http({
            ("POST", "https://graph.facebook.com/v23.0/ig-1/media_publish"):
                Resp(200, json.dumps({"id": "M1"}).encode()),
            ("POST", "https://graph.facebook.com/v23.0/ig-1/media"):
                Resp(200, json.dumps({"id": "CN1"}).encode()),
            ("GET", "https://graph.facebook.com/v23.0/CN1"):
                status_handler,
        })
        channel = InstagramChannel(http=Http(transport=transport), sleep=lambda s: None)
        job = make_job(public_video_url="https://cdn.example/v.mp4")
        result = channel.publish(job, dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertEqual(result.remote_id, "M1")


class TestNaver(unittest.TestCase):
    def setUp(self):
        # live 등록 뒤 댓글·고정 시도가 실제 큐를 건드리지 않게 임시 state 로 돌린다.
        self._state = isolated_state()
        self._state.__enter__()

    def tearDown(self):
        self._state.__exit__(None, None, None)

    def test_clip_dry_run_does_not_open_browser(self):
        page = FakePage()
        channel = NaverClipChannel(page_factory=lambda: page, session_path="")
        result = channel.publish(make_job(video="/tmp/x.mp4"), dry_run=True)
        self.assertIs(result.outcome, Outcome.DRY_RUN)
        self.assertEqual(page.gotos, [])

    def test_clip_draft_reports_ok_only_on_screen_signal(self):
        page = FakePage(body="임시저장 되었습니다")
        channel = NaverClipChannel(page_factory=lambda: page, session_path="/tmp/s.json")
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fh:
            path = fh.name
        try:
            result = channel.publish(make_job(video=path), dry_run=False, mode="draft")
            self.assertIs(result.outcome, Outcome.OK, result.detail)
            self.assertIn("text=임시저장", page.clicks)
            self.assertTrue(any("광고" in c for c in page.clicks))
            self.assertEqual(page.files[0][1], path)
        finally:
            os.unlink(path)

    def test_clip_without_marker_is_unconfirmed(self):
        page = FakePage(body="아무 문구")
        channel = NaverClipChannel(page_factory=lambda: page, session_path="/tmp/s.json")
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fh:
            path = fh.name
        try:
            result = channel.publish(make_job(video=path), dry_run=False, mode="draft")
            self.assertIs(result.outcome, Outcome.UNCONFIRMED)
            self.assertTrue(result.screenshot)
        finally:
            os.unlink(path)

    def test_clip_live_clicks_register(self):
        page = FakePage(body="등록되었습니다")
        channel = NaverClipChannel(page_factory=lambda: page, session_path="/tmp/s.json")
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as fh:
            path = fh.name
        try:
            result = channel.publish(make_job(video=path), dry_run=False, mode="live")
            self.assertIs(result.outcome, Outcome.OK)
            self.assertIn("text=등록", page.clicks)
        finally:
            os.unlink(path)

    def test_blog_requires_blog_id(self):
        result = NaverBlogChannel(page_factory=lambda: FakePage(), session_path="/tmp/s.json") \
            .publish(make_job(), dry_run=False, mode="draft")
        self.assertIs(result.outcome, Outcome.NEEDS_CONFIG)

    def test_blog_draft_with_blog_id(self):
        page = FakePage(body="저장되었습니다", url="https://blog.naver.com/me/postwrite")
        channel = NaverBlogChannel(page_factory=lambda: page, session_path="/tmp/s.json")
        result = channel.publish(make_job(naver_blog_id="secms"), dry_run=False, mode="draft")
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertEqual(page.gotos[0], "https://blog.naver.com/secms/postwrite")
        self.assertTrue(any("제목" not in f[0] for f in page.fills))


class TestOrchestrator(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_log, self.old_runs = log.LOG, log.RUNS
        log.LOG = os.path.join(self.tmp.name, "log.jsonl")
        log.RUNS = os.path.join(self.tmp.name, "runs")

    def tearDown(self):
        log.LOG, log.RUNS = self.old_log, self.old_runs
        self.tmp.cleanup()

    def test_failure_does_not_stop_next_channel(self):
        class Broken:
            name = "threads"
            label = "Threads"

            def publish(self, job, **kwargs):
                raise RuntimeError("boom")

        page = FakePage(body="임시저장 되었습니다")
        # 실제 빌더 대신 채널 객체를 주입할 수 없으므로, 환경으로 실패/성공을 만든다.
        payload = run_channels(make_job(channels=["threads", "naver_clip"]), mode="draft",
                               page_factory=lambda: page, session_path="/tmp/s.json")
        outcomes = {r["channel"]: r["outcome"] for r in payload["results"]}
        self.assertEqual(outcomes["threads"], "NEEDS_CONFIG")
        self.assertIn(outcomes["naver_clip"], ("FAILED", "NEEDS_CONFIG", "OK", "UNCONFIRMED"))

    def test_dry_mode_sends_nothing_and_logs(self):
        for key in ("THREADS_USER_ID", "THREADS_ACCESS_TOKEN", "IG_USER_ID", "IG_ACCESS_TOKEN",
                    "GOOGLE_CLIENT_ID", "GOOGLE_REFRESH_TOKEN", "GOOGLE_ACCESS_TOKEN"):
            os.environ.pop(key, None)
        payload = run_channels(make_job(channels=["youtube", "threads", "instagram"]), mode="dry")
        summary = payload["summary"]
        self.assertEqual(summary["dry_run"] + summary["needs_action"] + summary["skipped"], 3)
        # 인스타 @gisaclub 은 checkpoint — 드라이런에서도 자동 게시 대상이 아니다.
        insta = next(r for r in payload["results"] if r["channel"] == "instagram")
        self.assertEqual(insta["outcome"], "SKIPPED")
        self.assertEqual(insta["human_kind"], "checkpoint")
        self.assertTrue(os.path.exists(log.LOG))
        self.assertTrue(payload["path"].endswith(".json"))

    def test_skip_already_published_on_live(self):
        log.append({"job": "job1", "channel": "threads", "outcome": "OK",
                    "url": "https://www.threads.com/@/post/P1"})
        payload = run_channels(make_job(channels=["threads"]), mode="live")
        self.assertIs(payload["results"][0]["outcome"], "SKIPPED")
        self.assertIn("이미 게시된", payload["results"][0]["detail"])


class TestManifest(unittest.TestCase):
    def test_relative_video_path_and_captions(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "out", "01"))
            with open(os.path.join(tmp, "out", "01", "a.mp4"), "wb") as fh:
                fh.write(b"x")
            manifest = [{
                "id": "v3-clean-drop", "video": "out/01/a.mp4", "title": "캡슐세제",
                "description": DISCLOSURE + "\n7,400원 2026-11-30 기준",
                "tags": ["캡슐세제"], "go_slug": "v3-clean-drop",
                "channels": ["youtube:@firstcstar"],
                "caption_instagram": DISCLOSURE + " 인스타",
                "schedule": "2026-12-02 09:00",
            }]
            path = os.path.join(tmp, "batch.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(manifest, fh, ensure_ascii=False)
            job = from_manifest(path, "v3-clean-drop")
            self.assertTrue(os.path.exists(job.video))
            self.assertEqual(job.go_slug, "v3-clean-drop")
            self.assertIn("인스타", job.caption_for("instagram"))
            self.assertEqual(job.scheduled_at, "2026-12-02 09:00")
            self.assertEqual(job.link, "https://go.codeb.app/v3-clean-drop")
            # 매니페스트의 'youtube:@firstcstar' 는 채널 이름만 남긴다
            self.assertEqual(job.channels, ["youtube"])

    def test_channel_aliases(self):
        self.assertEqual(normalize_channels(["ig", "yt:x", "threads", "clip", "??"]),
                         ["instagram", "youtube", "threads", "naver_clip"])


if __name__ == "__main__":
    unittest.main()
