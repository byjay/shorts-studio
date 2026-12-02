"""설명란·고정댓글 제품 링크 보장 테스트(실제 게시 없음).

지키려는 것 (존 님 2026-12-03: "고정댓글에 무조건제품링크달아 상세내용도 자동링크안돼")
1) 호출자가 링크를 빠뜨린 캡션이 와도 YouTube 설명란에는 제품 링크가 들어간다
2) 대가성 문구는 중복되지 않고, 링크는 길이 제한에 잘리지 않는다
3) 링크가 없는 job 에는 링크를 지어내지 않는다(없다고 보고)
4) 업로드 직후 댓글(API) → 고정(화면)까지 실제로 시도하고,
   고정이 확인되지 않으면 성공이라고 쓰지 않고 재시도 큐에 남긴다
5) 스튜디오 경로도 설명란에 링크를 채우고, 고정 실패를 숨기지 않는다
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from publish import pin_queue  # noqa: E402
from publish.affiliate import (  # noqa: E402
    DISCLOSURE, YOUTUBE_DESCRIPTION_LIMIT, ensure_description, link_present,
    pinned_comment_text)
from publish.channels.base import Outcome  # noqa: E402
from publish.channels.youtube import YouTubeChannel  # noqa: E402
from publish.channels.youtube_studio import (  # noqa: E402
    YouTubeStudioChannel, pin_comment_with_session)
from publish.http import Http, Resp  # noqa: E402
from publish.job import PublishJob  # noqa: E402

LINK = "https://go.codeb.app/cp-p0084"


class FakePage:
    def __init__(self, body="", url="https://studio.youtube.com/", present=None):
        self.url = url
        self.body = body
        self.present = set(present or [])
        self.clicks: list[str] = []
        self.fills: list[tuple[str, str]] = []
        self.files: list[tuple[str, str]] = []
        self.gotos: list[str] = []
        self.shots: list[str] = []

    def goto(self, url, wait_until=None):
        self.gotos.append(url)
        self.url = url

    def click(self, selector, timeout=None):
        self.clicks.append(selector)

    def fill(self, selector, value, timeout=None):
        self.fills.append((selector, value))

    def set_input_files(self, selector, path, timeout=None):
        self.files.append((selector, path))

    def inner_text(self, selector):
        return self.body

    def wait_for_selector(self, selector, timeout=None, state=None):
        text = str(selector).replace("text=", "")
        if text in self.body or text in self.present:
            return True
        raise RuntimeError("not found")

    def get_attribute(self, selector, name):
        raise RuntimeError("not found")

    def screenshot(self, path=None, full_page=None):
        self.shots.append(path)
        return path

    def frame(self, name=None):
        return self


def make_job(**kwargs) -> PublishJob:
    base = dict(id="p0084", video="/tmp/none.mp4", title="액체세제 리필",
                caption="액체세제 12,900원 · 2026-11-30 수집 기준",
                go_slug="cp-p0084", channels=["youtube"])
    base.update(kwargs)
    return PublishJob(**base)


class TestDescriptionGuarantee(unittest.TestCase):
    def test_link_and_disclosure_added_when_missing(self):
        text = ensure_description("액체세제 12,900원", LINK)
        self.assertIn(LINK, text)
        self.assertIn(DISCLOSURE, text)
        self.assertTrue(text.endswith(LINK))
        self.assertLessEqual(len(text), YOUTUBE_DESCRIPTION_LIMIT)

    def test_existing_link_is_not_duplicated(self):
        text = ensure_description(f"액체세제 12,900원\n{LINK}", LINK)
        self.assertEqual(text.count(LINK), 1)

    def test_existing_disclosure_is_not_duplicated(self):
        text = ensure_description(f"{DISCLOSURE}\n액체세제", LINK)
        self.assertEqual(text.count("제공받습니다"), 1)
        # 대가성 문구는 맨 위(쇼츠 첫 줄 게이트)
        self.assertTrue(text.splitlines()[0].endswith("제공받습니다."))

    def test_long_caption_keeps_link(self):
        text = ensure_description("가" * 6000, LINK)
        self.assertLessEqual(len(text), YOUTUBE_DESCRIPTION_LIMIT)
        self.assertIn(LINK, text)

    def test_no_link_does_not_invent_one(self):
        text = ensure_description("액체세제 12,900원", "")
        self.assertNotIn("상품 링크", text)
        # 링크가 없으면 대가성 문구도 새로 넣지 않는다(없는 제휴를 주장하지 않는다).
        self.assertNotIn(DISCLOSURE, text)
        self.assertEqual(text, "액체세제 12,900원")

    def test_job_description_for_youtube_only(self):
        job = make_job()
        self.assertIn(LINK, job.description_for("youtube"))
        self.assertIn(LINK, job.description_for("youtube_studio"))
        self.assertNotIn(LINK, job.description_for("threads"))

    def test_build_body_description_has_link_even_if_caption_lacks_it(self):
        job = make_job()
        body = YouTubeChannel(http=Http(transport=lambda *a: Resp(200, b"{}"))).build_body(job)
        self.assertTrue(link_present(body["snippet"]["description"], LINK))
        self.assertIn(DISCLOSURE, body["snippet"]["description"])
        self.assertLessEqual(len(body["snippet"]["description"]), 5000)

    def test_dry_run_says_link_is_missing(self):
        os.environ.update({"GOOGLE_ACCESS_TOKEN": "tok"})
        try:
            job = make_job(video=VIDEO.name, go_slug="", link_url="")
            result = YouTubeChannel(http=Http(transport=lambda *a: Resp(200, b"{}"))) \
                .publish(job, dry_run=True)
            self.assertIs(result.outcome, Outcome.DRY_RUN)
            self.assertIn("설명란 링크 없음", result.detail)
            self.assertFalse(result.payload["link_in_description"])
        finally:
            os.environ.pop("GOOGLE_ACCESS_TOKEN", None)


class TestPinnedCommentText(unittest.TestCase):
    def test_extra_without_link_gets_link(self):
        job = make_job(extra={"pinned_comment": "가격표·품번 확인"})
        text = pinned_comment_text(job)
        self.assertIn(LINK, text)
        self.assertIn(DISCLOSURE, text)

    def test_extra_with_link_is_kept(self):
        job = make_job(extra={"pinned_comment": f"가격표·품번: {LINK} · {DISCLOSURE}"})
        text = pinned_comment_text(job)
        self.assertEqual(text.count(LINK), 1)
        self.assertEqual(text.count("제공받습니다"), 1)

    def test_no_extra_uses_link(self):
        text = pinned_comment_text(make_job())
        self.assertIn(LINK, text)


def fake_http(routes):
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


def upload_routes(comment_response):
    return {
        ("POST", "https://www.googleapis.com/upload/youtube/v3/videos"):
            Resp(200, b"{}", {"Location": "https://upload.example/s/1"}),
        ("PUT", "https://upload.example/s/1"):
            Resp(200, json.dumps({"id": "VID777"}).encode()),
        ("POST", "https://www.googleapis.com/youtube/v3/commentThreads"):
            comment_response,
    }


VIDEO = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
VIDEO.write(b"0" * 2048)
VIDEO.close()


class TestYouTubeApiCommentAndPin(unittest.TestCase):
    def setUp(self):
        os.environ["GOOGLE_ACCESS_TOKEN"] = "tok"

    def tearDown(self):
        os.environ.pop("GOOGLE_ACCESS_TOKEN", None)

    def test_comment_posted_then_pinned(self):
        page = FakePage(body=f"가격표·품번: {LINK} · {DISCLOSURE} 고정 해제",
                        url="https://www.youtube.com/watch?v=VID777")
        channel = YouTubeChannel(
            http=Http(transport=fake_http(upload_routes(
                lambda url, body: Resp(200, json.dumps({"id": "Ugx1"}).encode())))),
            pin_page_factory=lambda: page)
        result = channel.publish(make_job(video=VIDEO.name), dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertEqual(result.payload["comment"], "posted")
        self.assertEqual(result.payload["comment_id"], "Ugx1")
        self.assertEqual(result.payload["pin"], "pinned")
        self.assertIn("작성·고정 확인", result.detail)
        self.assertTrue(any("youtube.com/watch" in u for u in page.gotos))

    def test_comment_forbidden_falls_back_to_screen_post(self):
        posted = pinned_comment_text(make_job())
        page = FakePage(body=f"{posted} 고정 해제",
                        url="https://www.youtube.com/watch?v=VID777")
        with mock.patch.object(pin_queue, "record_failure") as queued:
            channel = YouTubeChannel(
                http=Http(transport=fake_http(upload_routes(
                    Resp(403, b'{"error":{"code":403}}')))),
                pin_page_factory=lambda: page)
            result = channel.publish(make_job(video=VIDEO.name), dry_run=False,
                                     allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertEqual(result.payload["comment"], "forbidden")
        # 화면에서 댓글을 새로 썼다(입력값에 링크·대가성 문구)
        comments = [v for _, v in page.fills if LINK in v]
        self.assertTrue(comments)
        self.assertIn("파트너스", comments[0])
        self.assertEqual(result.payload["pin"], "pinned")
        queued.assert_not_called()

    def test_unconfirmed_pin_is_queued_not_success(self):
        # 고정 버튼은 눌리지만 '고정 해제' 신호가 없다 → 성공이라고 쓰지 않는다
        page = FakePage(body=f"가격표·품번: {LINK} · {DISCLOSURE}",
                        url="https://www.youtube.com/watch?v=VID777")
        with mock.patch.object(pin_queue, "record_failure") as queued:
            channel = YouTubeChannel(
                http=Http(transport=fake_http(upload_routes(
                    lambda url, body: Resp(200, json.dumps({"id": "Ugx1"}).encode())))),
                pin_page_factory=lambda: page)
            result = channel.publish(make_job(video=VIDEO.name), dry_run=False,
                                     allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK)      # 업로드는 확인됨
        self.assertEqual(result.payload["pin"], "posted_not_pinned")
        self.assertIn("고정 미확인", result.detail)
        queued.assert_called_once()
        self.assertEqual(queued.call_args.args[0] if queued.call_args.args else
                         queued.call_args.kwargs.get("video_id"), "VID777")

    def test_no_comment_box_is_queued(self):
        class NoBox(FakePage):
            def click(self, selector, timeout=None):
                if "placeholder" in selector:
                    raise RuntimeError("no comment box")
                super().click(selector, timeout=timeout)

        page = NoBox(body="댓글", url="https://www.youtube.com/watch?v=VID777")
        with mock.patch.object(pin_queue, "record_failure") as queued:
            channel = YouTubeChannel(
                http=Http(transport=fake_http(upload_routes(
                    Resp(403, b"{}")))),
                pin_page_factory=lambda: page)
            result = channel.publish(make_job(video=VIDEO.name), dry_run=False,
                                     allow_publish=True)
        self.assertEqual(result.payload["pin"], "no_comment_box")
        queued.assert_called_once()


    def test_scheduled_upload_queues_pin_until_public(self):
        # 예약 = 공개 전까지 비공개 → YouTube 는 비공개 영상 댓글을 막는다
        with mock.patch.object(pin_queue, "record_failure") as queued:
            transport = fake_http({
                ("POST", "https://www.googleapis.com/upload/youtube/v3/videos"):
                    Resp(200, b"{}", {"Location": "https://upload.example/s/1"}),
                ("PUT", "https://upload.example/s/1"):
                    Resp(200, json.dumps({"id": "VID888"}).encode()),
            })
            channel = YouTubeChannel(http=Http(transport=transport))
            result = channel.publish(make_job(video=VIDEO.name, scheduled_at="2026-12-05 09:00"),
                                     dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertEqual(result.payload["pin"], "waiting_public")
        self.assertIn("공개 후", result.detail)
        self.assertEqual(len(transport.calls), 2)      # 댓글 호출 안 함
        queued.assert_called_once()


class TestYouTubeStudioPin(unittest.TestCase):
    def test_description_has_link_and_pin_confirmed(self):
        posted = pinned_comment_text(make_job())
        body = f"동영상 게시됨 고정 해제\n{posted}"
        page = FakePage(body=body, url="https://studio.youtube.com/video/abc123XYZ/edit",
                        present={"#dialog", "input[type=file]"})
        page.get_attribute = lambda selector, name: "https://youtu.be/abc123XYZ"
        channel = YouTubeStudioChannel(page_factory=lambda: page)
        result = channel.publish(make_job(video=VIDEO.name), dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        # 업로드 화면 설명란에 링크가 들어갔다
        self.assertTrue(any(LINK in v for _, v in page.fills))
        self.assertIn("고정댓글 작성·고정 확인", result.detail)
        self.assertTrue(any("youtube.com/watch?v=abc123XYZ" in u for u in page.gotos))
        self.assertTrue(any(LINK in v for _, v in page.fills))

    def test_pin_signal_missing_is_reported_and_queued(self):
        page = FakePage(body="동영상 게시됨\n" + pinned_comment_text(make_job()),
                        url="https://studio.youtube.com/video/abc123XYZ/edit",
                        present={"#dialog", "input[type=file]"})
        page.get_attribute = lambda selector, name: "https://youtu.be/abc123XYZ"
        channel = YouTubeStudioChannel(page_factory=lambda: page)
        with mock.patch.object(pin_queue, "record_failure") as queued:
            result = channel.publish(make_job(video=VIDEO.name), dry_run=False,
                                     allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK)
        self.assertIn("고정 미확인", result.detail)
        queued.assert_called_once()

    def test_dry_plan_reports_link(self):
        channel = YouTubeStudioChannel(page_factory=None, pin_comment=True)
        result = channel.publish(make_job(video=VIDEO.name), dry_run=True)
        self.assertIs(result.outcome, Outcome.DRY_RUN)
        self.assertIn("설명란 링크 포함", result.detail)
        self.assertTrue(result.payload["link_in_description"])
        self.assertIn(LINK, result.payload["pinned_comment_text"])

    def test_scheduled_studio_upload_defers_pin(self):
        page = FakePage(body="게시 예약됨", url="https://studio.youtube.com/video/abc123XYZ/edit",
                        present={"#dialog", "input[type=file]"})
        page.get_attribute = lambda selector, name: "https://youtu.be/abc123XYZ"
        channel = YouTubeStudioChannel(page_factory=lambda: page)
        with mock.patch.object(pin_queue, "record_failure") as queued:
            result = channel.publish(make_job(video=VIDEO.name, scheduled_at="2026-12-05 09:00"),
                                     dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertEqual(result.payload["pin"], "waiting_public")
        self.assertIn("공개 후", result.detail)
        queued.assert_called_once()


class TestPinRetry(unittest.TestCase):
    def test_retry_writes_comment_only_when_missing(self):
        posted = pinned_comment_text(make_job())
        page = FakePage(body=f"{posted} 고정 해제",
                        url="https://www.youtube.com/watch?v=VID1")
        result = pin_comment_with_session("VID1", posted, page_factory=lambda: page,
                                          post=True, link=LINK)
        self.assertEqual(result["status"], "pinned")
        self.assertTrue(result["comment_posted"])
        self.assertTrue(page.fills)                    # 댓글을 새로 썼다

        page2 = FakePage(body=f"{posted} 고정 해제",
                         url="https://www.youtube.com/watch?v=VID1")
        result2 = pin_comment_with_session("VID1", posted, page_factory=lambda: page2,
                                           post=False, link=LINK)
        self.assertEqual(result2["status"], "pinned")
        self.assertEqual(page2.fills, [])              # 같은 댓글을 또 쓰지 않는다


if __name__ == "__main__":
    unittest.main()
