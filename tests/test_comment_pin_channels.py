"""인스타·네이버 클립 고정댓글(게시 직후 댓글 + 고정) 테스트 — 실제 게시 없음.

지키려는 것 (김뽕 님 측 요청: 멀티채널 자동 발행 + 고정댓글 쿠팡 링크)
1) 게시가 확인된 뒤에만 댓글을 단다(임시저장·미확인에는 달지 않는다)
2) 댓글 본문에는 제품 단축 링크와 대가성 문구가 반드시 들어간다
3) 고정이 확인되면 'pinned', 화면에 고정 메뉴가 없으면 'no_pin_ui', 세션이 없으면
   'no_session' — 실패로 죽지 않고 state/pin_queue.json 에 남긴다(성공이라고 쓰지 않는다)
4) 재시도는 같은 댓글을 두 번 쓰지 않는다(이미 달렸으면 고정만)
5) 오케스트레이터는 세 채널(youtube·instagram_web·naver_clip)의 댓글·고정 결과를
   같은 키로 돌려준다
6) checkpoint 정책(인스타 @gisaclub 자동 게시 금지)은 그대로다 — live 에서도 SKIPPED
7) 테스트가 실제 state/ 큐를 오염시키지 않는다(tests.state_guard)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from publish import human_tasks, pin_queue  # noqa: E402
from publish.affiliate import DISCLOSURE  # noqa: E402
from publish.channels.base import ChannelResult, Outcome  # noqa: E402
from publish.channels.comment_pin import probe_text  # noqa: E402
from publish.channels.instagram_web import InstagramWebChannel  # noqa: E402
from publish.channels.meta import InstagramChannel  # noqa: E402
from publish.channels.naver_clip import NaverClipChannel  # noqa: E402
from publish.http import Http, Resp  # noqa: E402
from publish.job import PublishJob  # noqa: E402
from publish.orchestrator import comment_rows, run_channels  # noqa: E402
from publish.pin_retry import link_in_text, retry_row  # noqa: E402
from tests.state_guard import StateGuardMixin, isolated_state  # noqa: E402

LINK = "https://go.codeb.app/cp-p0084"
REEL = "https://www.instagram.com/reel/XYZ123abc/"
CLIP = "https://tv.naver.com/v/12345678"
#: 댓글 본문(코드가 만드는 문장과 같은 모양) — 고정 메뉴 셀렉터의 {probe} 가 이 앞부분이다.
TEXT = f"가격표·품번은 여기서 확인하세요 → {LINK}\n{DISCLOSURE}"
PROBE = probe_text(TEXT)

#: 인스타 웹 셀렉터(코드 기본값과 같아야 화면 대역이 맞는다)
IG_BOX = "textarea[aria-label*='댓글']"
IG_SUBMIT = "button:has-text('게시')"
IG_MENU = f"div:has-text('{PROBE}') button[aria-label*='더 보기']"
IG_PIN = "div[role='button']:has-text('고정')"
#: 네이버 클립 셀렉터
NV_BOX = "textarea[placeholder*='댓글']"
NV_SUBMIT = "button:has-text('등록')"
NV_MENU = f"div:has-text('{PROBE}') button[aria-label*='더보기']"
NV_PIN = "text=PICK"
#: 업로드 단계 셀렉터(등록 흐름을 통과시키기 위해 화면에 있다고 둔다)
NV_UPLOAD = {"text=업로드", "input[type=file]", "textarea", "text=광고・협찬 설정",
             "text=등록", "button:has-text('등록')"}


class FakePage:
    """화면 대역 — present 에 있는 셀렉터만 눌리고, fill 한 본문은 화면에 나타난다."""

    def __init__(self, body="", url="", present=None, attrs=None, adds=None):
        self.url = url
        self.body = body
        self.present = set(present or [])
        self.attrs = dict(attrs or {})
        self.adds = dict(adds or {})          # 셀렉터 클릭 → 화면에 생기는 문구
        self.clicks: list[str] = []
        self.fills: list[tuple[str, str]] = []
        self.files: list[tuple[str, str]] = []
        self.gotos: list[str] = []
        self.shots: list[str] = []

    def goto(self, url, wait_until=None):
        self.gotos.append(url)
        self.url = url

    def _check(self, selector):
        if selector in self.present:
            return
        text = str(selector).replace("text=", "")
        if text and text in self.body:
            return
        raise RuntimeError(f"not found: {selector}")

    def click(self, selector, timeout=None):
        self._check(selector)
        self.clicks.append(selector)
        if self.adds.get(selector):
            self.body += "\n" + self.adds[selector]

    def fill(self, selector, value, timeout=None):
        self._check(selector)
        self.fills.append((selector, value))
        self.body += "\n" + str(value)

    def set_input_files(self, selector, path, timeout=None):
        self._check(selector)
        self.files.append((selector, path))

    def type(self, selector, text, delay=None):
        self._check(selector)
        self.fills.append((selector, text))
        self.body += "\n" + str(text)

    def press_sequentially(self, text, delay=None):
        self.fills.append(("(keyboard)", text))
        self.body += "\n" + str(text)

    def inner_text(self, selector):
        return self.body

    def wait_for_selector(self, selector, timeout=None, state=None):
        text = str(selector).replace("text=", "")
        if selector in self.present or (text and text in self.body):
            return True
        raise RuntimeError("not found")

    def get_attribute(self, selector, name):
        if selector in self.attrs:
            return self.attrs[selector]
        raise RuntimeError("not found")

    def screenshot(self, path=None, full_page=None):
        self.shots.append(path)
        return path

    def frame(self, name=None):
        return self


def make_job(**kwargs) -> PublishJob:
    base = dict(id="p0084", video="/tmp/none.mp4", title="액체세제 리필",
                caption="액체세제 12,900원 · 2026-11-30 수집 기준",
                go_slug="cp-p0084", channels=["instagram_web"])
    base.update(kwargs)
    return PublishJob(**base)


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


class TestInstagramWebCommentPin(StateGuardMixin, unittest.TestCase):
    def _channel(self, page):
        return InstagramWebChannel(page_factory=lambda: page,
                                   session_path="/tmp/instagram.json")

    def test_comment_posted_and_pin_reported_missing_on_web(self):
        # 사실: PC 웹에는 댓글 고정 메뉴가 없다 → 댓글만 달고 no_pin_ui 로 큐에 남긴다
        page = FakePage(body="릴스 댓글", url=REEL,
                        present={IG_BOX, IG_SUBMIT, "button:has-text('댓글')"})
        channel = self._channel(page)
        info = channel.attach_comment_and_pin_reel(make_job(), REEL)
        self.assertEqual(info["comment"], "posted")
        self.assertEqual(info["pin"], "no_pin_ui")
        text = page.fills[0][1]
        self.assertIn(LINK, text)
        self.assertIn(DISCLOSURE, text)
        rows = pin_queue.open_rows("instagram_web")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "no_pin_ui")
        self.assertTrue(rows[0]["comment_posted"])
        self.assertEqual(rows[0]["url"], REEL)
        tasks = [t for t in human_tasks.load_open() if t["channel"] == "instagram_web"]
        self.assertTrue(any("앱" in t["action"] for t in tasks))

    def test_pin_confirmed_when_web_offers_it(self):
        # 플랫폼이 웹에 고정을 열면 셀렉터 그대로 'pinned' 가 된다(코드 수정 없이)
        page = FakePage(body="릴스 댓글", url=REEL,
                        present={IG_BOX, IG_SUBMIT, IG_MENU, IG_PIN},
                        adds={IG_PIN: "댓글 고정됨"})
        info = self._channel(page).attach_comment_and_pin_reel(make_job(), REEL)
        self.assertEqual(info["comment"], "posted")
        self.assertEqual(info["pin"], "pinned")
        self.assertEqual(pin_queue.open_rows("instagram_web"), [])

    def test_no_session_queues_without_opening_browser(self):
        channel = InstagramWebChannel(session_path="/tmp/definitely-missing-instagram.json")
        info = channel.attach_comment_and_pin_reel(make_job(), REEL)
        self.assertEqual(info["comment"], "no_session")
        self.assertEqual(info["pin"], "no_session")
        rows = pin_queue.open_rows("instagram_web")
        self.assertEqual(rows[0]["status"], "no_session")

    def test_no_link_does_not_write_a_comment(self):
        page = FakePage(body="릴스 댓글", url=REEL, present={IG_BOX, IG_SUBMIT})
        info = self._channel(page).attach_comment_and_pin_reel(make_job(go_slug=""), REEL)
        self.assertEqual(info["comment"], "no_link")
        self.assertEqual(page.fills, [])
        self.assertEqual(pin_queue.open_rows("instagram_web"), [])

    def test_publish_still_skipped_by_checkpoint_policy(self):
        page = FakePage(body="릴스 댓글", url=REEL, present={IG_BOX, IG_SUBMIT})
        result = self._channel(page).publish(make_job(), dry_run=False, allow_publish=True,
                                             mode="live")
        self.assertIs(result.outcome, Outcome.SKIPPED)
        self.assertEqual(page.gotos, [])
        self.assertIn("checkpoint", result.detail)
        self.assertEqual(result.human_kind, "checkpoint")


class TestNaverClipCommentPin(StateGuardMixin, unittest.TestCase):
    def _video(self):
        handle = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        handle.write(b"0" * 2048)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def _page(self, body, present, attrs=None, url="https://clipcreators.naver.com/web",
              adds=None):
        return FakePage(body=body, url=url, present=set(present) | NV_UPLOAD, attrs=attrs,
                        adds=adds)

    def test_live_comment_posted_pin_ui_missing_queues(self):
        page = self._page("등록되었습니다", {NV_BOX, NV_SUBMIT},
                          attrs={"a[href*='/v/']": CLIP})
        channel = NaverClipChannel(page_factory=lambda: page, session_path="/tmp/naver.json")
        result = channel.publish(make_job(video=self._video(), channels=["naver_clip"]),
                                 dry_run=False, allow_publish=True, mode="live")
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertEqual(result.payload["comment"], "posted")
        self.assertEqual(result.payload["pin"], "no_pin_ui")
        self.assertIn(LINK, result.payload["pinned_comment"])
        self.assertIn("고정 메뉴 없음", result.detail)
        self.assertIn(CLIP, page.gotos)          # 클립 화면으로 옮겨 댓글을 썼다
        rows = pin_queue.open_rows("naver_clip")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "no_pin_ui")

    def test_live_picks_when_menu_available(self):
        page = self._page("등록되었습니다", NV_UPLOAD | {NV_BOX, NV_SUBMIT, NV_MENU, NV_PIN},
                          attrs={"a[href*='/v/']": CLIP}, adds={NV_PIN: "PICK 고정된 댓글"})
        channel = NaverClipChannel(page_factory=lambda: page, session_path="/tmp/naver.json")
        result = channel.publish(make_job(video=self._video(), channels=["naver_clip"]),
                                 dry_run=False, allow_publish=True, mode="live")
        self.assertIs(result.outcome, Outcome.OK)
        self.assertEqual(result.payload["pin"], "pinned")
        self.assertEqual(pin_queue.open_rows("naver_clip"), [])

    def test_draft_never_comments(self):
        page = self._page("임시저장 되었습니다", {NV_BOX, NV_SUBMIT, "text=임시저장"},
                          attrs={"a[href*='/v/']": CLIP})
        channel = NaverClipChannel(page_factory=lambda: page, session_path="/tmp/naver.json")
        result = channel.publish(make_job(video=self._video(), channels=["naver_clip"]),
                                 dry_run=False, mode="draft")
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertNotIn("comment", result.payload)
        self.assertFalse(any(LINK in v for _, v in page.fills))   # 댓글은 쓰지 않았다
        self.assertEqual(pin_queue.open_rows("naver_clip"), [])

    def test_unconfirmed_register_does_not_comment(self):
        page = self._page("아무 문구", {NV_BOX, NV_SUBMIT}, attrs={"a[href*='/v/']": CLIP})
        channel = NaverClipChannel(page_factory=lambda: page, session_path="/tmp/naver.json")
        result = channel.publish(make_job(video=self._video(), channels=["naver_clip"]),
                                 dry_run=False, allow_publish=True, mode="live")
        self.assertIs(result.outcome, Outcome.UNCONFIRMED)
        self.assertEqual(pin_queue.open_rows("naver_clip"), [])

    def test_clip_url_unreadable_is_honest_not_invented(self):
        page = self._page("등록되었습니다", {NV_BOX, NV_SUBMIT})
        channel = NaverClipChannel(page_factory=lambda: page, session_path="/tmp/naver.json")
        result = channel.publish(make_job(video=self._video(), channels=["naver_clip"]),
                                 dry_run=False, allow_publish=True, mode="live")
        self.assertIs(result.outcome, Outcome.OK)
        self.assertEqual(result.payload["comment"], "no_post")
        self.assertIn("주소를 화면에서 못 읽어", result.payload["pin_detail"])
        rows = pin_queue.open_rows("naver_clip")
        self.assertEqual(rows[0]["status"], "no_post")

    def test_clip_page_login_redirect_is_queued(self):
        page = self._page("등록되었습니다", {NV_BOX, NV_SUBMIT}, attrs={"a[href*='/v/']": CLIP})

        def goto(url, wait_until=None):
            page.gotos.append(url)
            page.url = "https://nid.naver.com/nidlogin.login" if "/v/" in url else url

        page.goto = goto
        channel = NaverClipChannel(page_factory=lambda: page, session_path="/tmp/naver.json")
        result = channel.publish(make_job(video=self._video(), channels=["naver_clip"]),
                                 dry_run=False, allow_publish=True, mode="live")
        self.assertIs(result.outcome, Outcome.OK)     # 등록은 확인됨
        self.assertEqual(result.payload["comment"], "no_session")
        rows = pin_queue.open_rows("naver_clip")
        self.assertEqual(rows[0]["status"], "no_session")
        self.assertEqual(rows[0]["url"], CLIP)

    def test_linkless_job_skips_comment(self):
        channel = NaverClipChannel(page_factory=lambda: FakePage(), session_path="")
        result = channel.publish(make_job(video="/tmp/x.mp4", go_slug="", channels=["naver_clip"]),
                                 dry_run=True)
        self.assertEqual(result.payload["comment"], "no_link")
        self.assertIn("댓글을 달지 않는다", result.payload["comment_plan"])

    def test_dry_plan_contains_comment(self):
        channel = NaverClipChannel(page_factory=lambda: FakePage(), session_path="")
        result = channel.publish(make_job(video="/tmp/x.mp4", channels=["naver_clip"]),
                                 dry_run=True)
        self.assertIs(result.outcome, Outcome.DRY_RUN)
        self.assertIn(LINK, result.payload["pinned_comment"])
        self.assertIn("댓글", result.payload["comment_plan"])


class TestInstagramApiCommentPin(StateGuardMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        os.environ.update({"IG_USER_ID": "ig-1", "IG_ACCESS_TOKEN": "it"})

    def tearDown(self):
        for key in ("IG_USER_ID", "IG_ACCESS_TOKEN"):
            os.environ.pop(key, None)
        super().tearDown()

    def _routes(self, comment_resp):
        return {
            ("POST", "https://graph.facebook.com/v23.0/ig-1/media_publish"):
                Resp(200, json.dumps({"id": "M1"}).encode()),
            ("POST", "https://graph.facebook.com/v23.0/ig-1/media"):
                Resp(200, json.dumps({"id": "CN1"}).encode()),
            ("GET", "https://graph.facebook.com/v23.0/CN1"):
                Resp(200, json.dumps({"status_code": "FINISHED"}).encode()),
            ("POST", "https://graph.facebook.com/v23.0/M1/comments"):
                comment_resp,
        }

    def test_comment_posted_then_pin_reported_as_api_missing(self):
        transport = fake_http(self._routes(Resp(200, json.dumps({"id": "C9"}).encode())))
        channel = InstagramChannel(http=Http(transport=transport), sleep=lambda s: None)
        job = make_job(public_video_url="https://cdn.example/v.mp4", channels=["instagram"])
        result = channel.publish(job, dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertEqual(result.payload["comment"], "posted")
        self.assertEqual(result.payload["comment_id"], "C9")
        self.assertEqual(result.payload["pin"], "api_no_pin")
        self.assertIn(LINK, result.payload["pinned_comment"])
        # 댓글 본문에 링크·대가성 문구
        form = urllib.parse.parse_qs(transport.calls[-1]["body"].decode("utf-8"))
        self.assertIn(LINK, form["message"][0])
        self.assertIn("파트너스", form["message"][0])
        rows = pin_queue.open_rows("instagram")
        self.assertEqual(rows[0]["status"], "api_no_pin")
        self.assertTrue(rows[0]["comment_posted"])
        self.assertEqual(rows[0]["url"], "https://www.instagram.com/reel/M1/")

    def test_comment_forbidden_is_queued_not_hidden(self):
        transport = fake_http(self._routes(Resp(403, b'{"error":{"code":10}}')))
        channel = InstagramChannel(http=Http(transport=transport), sleep=lambda s: None)
        job = make_job(public_video_url="https://cdn.example/v.mp4", channels=["instagram"])
        result = channel.publish(job, dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK)      # 게시는 확인됨
        self.assertEqual(result.payload["comment"], "forbidden")
        self.assertIn("고정댓글", result.detail)
        rows = pin_queue.open_rows("instagram")
        self.assertEqual(rows[0]["status"], "forbidden")
        self.assertFalse(rows[0]["comment_posted"])


class TestRetryDoesNotDoubleComment(StateGuardMixin, unittest.TestCase):
    def test_posted_comment_only_pins(self):
        page = FakePage(body="릴스 댓글 " + LINK, url=REEL,
                        present={IG_MENU, IG_PIN}, adds={IG_PIN: "댓글 고정됨"})
        row = dict(video_id="XYZ123abc", channel="instagram_web", url=REEL,
                   text=TEXT, comment_posted=True)
        result = retry_row(row, page_factory=lambda: page, session_path="/tmp/i.json")
        self.assertEqual(result["status"], "pinned")
        self.assertEqual(page.fills, [])          # 댓글을 다시 쓰지 않았다

    def test_missing_comment_is_posted_again(self):
        page = FakePage(body="릴스 댓글", url=REEL, present={IG_BOX, IG_SUBMIT})
        row = dict(video_id="XYZ123abc", channel="instagram_web", url=REEL,
                   text=TEXT, comment_posted=False)
        result = retry_row(row, page_factory=lambda: page, session_path="/tmp/i.json")
        self.assertEqual(result["status"], "no_pin_ui")
        self.assertTrue(page.fills)               # 댓글을 새로 썼다
        self.assertIn(LINK, page.fills[0][1])

    def test_clip_row_without_url_is_not_retried(self):
        result = retry_row(dict(video_id="12345678", channel="naver_clip", url="",
                                text=TEXT, comment_posted=True),
                           page_factory=lambda: FakePage(), session_path="/tmp/n.json")
        self.assertEqual(result["status"], "no_post")

    def test_api_channel_retry_never_reposts(self):
        result = retry_row(dict(video_id="M1", channel="instagram",
                                url="https://www.instagram.com/reel/M1/",
                                text="x", comment_posted=True))
        self.assertEqual(result["status"], "api_no_pin")
        self.assertIn("앱", result["detail"])

    def test_link_in_text(self):
        self.assertEqual(link_in_text(f"확인 → {LINK} (2026-11-30 기준)"),
                         LINK)
        self.assertEqual(link_in_text("링크 없음"), "")


class TestOrchestratorCommentConsistency(StateGuardMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        from publish import log

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old = (log.LOG, log.RUNS)
        log.LOG = os.path.join(self.tmp.name, "log.jsonl")
        log.RUNS = os.path.join(self.tmp.name, "runs")
        self.addCleanup(self._restore_log)

    def _restore_log(self):
        from publish import log

        log.LOG, log.RUNS = self.old

    def test_three_channels_return_same_comment_keys(self):
        page = FakePage(body="등록되었습니다", url="https://clipcreators.naver.com/web",
                        present=NV_UPLOAD | {NV_BOX, NV_SUBMIT}, attrs={"a[href*='/v/']": CLIP})
        video = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        video.write(b"0" * 1024)
        video.close()
        self.addCleanup(os.unlink, video.name)
        payload = run_channels(make_job(video=video.name, channels=["naver_clip"]),
                               mode="live", page_factory=lambda: page,
                               session_path="/tmp/naver.json")
        self.assertEqual(payload["summary"]["comments"]["channels"], 1)
        self.assertEqual(payload["summary"]["comments"]["queued"], 1)
        row = payload["comments"][0]
        for key in ("channel", "post_id", "url", "comment", "comment_id", "pin",
                    "pin_label", "detail", "text", "queued"):
            self.assertIn(key, row)
        self.assertEqual(row["channel"], "naver_clip")

    def test_comment_rows_merges_channel_shapes(self):
        results = [
            ChannelResult("youtube", "YouTube", Outcome.OK, remote_id="V1",
                          url="https://youtu.be/V1",
                          payload={"comment": "posted", "comment_id": "c1", "pin": "pinned",
                                   "pinned_comment": f"x {LINK}"}),
            ChannelResult("instagram", "Instagram", Outcome.OK, remote_id="M1",
                          payload={"comment": "posted", "pin": "api_no_pin",
                                   "pinned_comment": f"x {LINK}"}),
            ChannelResult("naver_clip", "클립", Outcome.OK, remote_id="12345678",
                          payload={"comment": "no_post", "pin": "no_post"}),
            ChannelResult("threads", "Threads", Outcome.OK),      # 댓글 없음 → 행 없음
        ]
        rows = comment_rows(results)
        self.assertEqual([r["channel"] for r in rows], ["youtube", "instagram", "naver_clip"])
        self.assertEqual({r["pin"] for r in rows}, {"pinned", "api_no_pin", "no_post"})
        self.assertTrue(all("pin_label" in r for r in rows))

    def test_policy_skip_keeps_instagram_out_of_live(self):
        payload = run_channels(make_job(channels=["instagram_web"]), mode="live")
        self.assertEqual(payload["results"][0]["outcome"], "SKIPPED")
        self.assertEqual(payload["summary"]["comments"]["channels"], 0)

    def test_youtube_instagram_clip_run_returns_one_comment_shape(self):
        """세 채널을 live 로 연달아 — 댓글·고정 결과가 같은 키로 한 표에 나온다."""
        os.environ["GOOGLE_ACCESS_TOKEN"] = "tok"
        self.addCleanup(os.environ.pop, "GOOGLE_ACCESS_TOKEN", None)

        def transport(method, url, headers, body, timeout):
            if method == "POST" and url.startswith("https://www.googleapis.com/upload/youtube/v3/videos"):
                return Resp(200, b"{}", {"Location": "https://upload.example/s/1"})
            if method == "PUT" and url.startswith("https://upload.example/s/1"):
                return Resp(200, json.dumps({"id": "VID777"}).encode())
            if method == "POST" and url.startswith("https://www.googleapis.com/youtube/v3/commentThreads"):
                return Resp(200, json.dumps({"id": "Ugx1"}).encode())
            raise AssertionError(f"예상치 못한 호출 {method} {url}")

        page = FakePage(body="등록되었습니다", url="https://clipcreators.naver.com/web",
                        present=NV_UPLOAD | {NV_BOX, NV_SUBMIT}, attrs={"a[href*='/v/']": CLIP})
        video = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
        video.write(b"0" * 1024)
        video.close()
        self.addCleanup(os.unlink, video.name)
        job = make_job(video=video.name, privacy="public",
                       channels=["youtube", "instagram_web", "naver_clip"])
        payload = run_channels(job, mode="live", http=Http(transport=transport),
                               page_factory=lambda: page, session_path="/tmp/naver.json")

        outcomes = {r["channel"]: r["outcome"] for r in payload["results"]}
        self.assertEqual(outcomes["youtube"], "OK", payload["results"])
        self.assertEqual(outcomes["instagram_web"], "SKIPPED")     # checkpoint 정책 유지
        self.assertEqual(outcomes["naver_clip"], "OK")

        rows = {r["channel"]: r for r in payload["comments"]}
        self.assertEqual(set(rows), {"youtube", "naver_clip"})
        self.assertEqual(rows["youtube"]["comment"], "posted")
        self.assertEqual(rows["youtube"]["pin"], "no_session")      # 스튜디오 세션 없음
        self.assertEqual(rows["naver_clip"]["comment"], "posted")
        self.assertEqual(rows["naver_clip"]["pin"], "no_pin_ui")
        for row in rows.values():
            self.assertIn(LINK, row["text"])
            self.assertIn("파트너스", row["text"])
            self.assertTrue(row["queued"])
        self.assertEqual(payload["summary"]["comments"]["comment_posted"], 2)
        self.assertEqual(payload["summary"]["comments"]["queued"], 2)
        self.assertEqual({r["channel"] for r in pin_queue.open_rows()}, {"youtube", "naver_clip"})


class TestPinQueueChannels(StateGuardMixin, unittest.TestCase):
    def test_same_id_on_two_channels_stays_separate(self):
        pin_queue.record_failure("ABC", channel="instagram_web", status="no_pin_ui", url=REEL)
        pin_queue.record_failure("ABC", channel="naver_clip", status="no_pin_ui", url=CLIP)
        self.assertEqual(len(pin_queue.open_rows()), 2)
        self.assertEqual(pin_queue.summary()["by_channel"], {"instagram_web": 1, "naver_clip": 1})
        self.assertTrue(pin_queue.resolve("ABC", "사람이 앱에서 고정 확인", channel="naver_clip"))
        left = pin_queue.open_rows()
        self.assertEqual([r["channel"] for r in left], ["instagram_web"])

    def test_human_task_points_at_the_channel_screen(self):
        pin_queue.record_failure("12345678", channel="naver_clip", status="no_pin_ui",
                                 url=CLIP, detail="고정 메뉴 없음")
        tasks = [t for t in human_tasks.load_open() if t["channel"] == "naver_clip"]
        self.assertTrue(tasks)
        self.assertIn("PICK", tasks[0]["action"])
        self.assertIn("pin --resolve", tasks[0]["action"])

    def test_every_status_has_a_label(self):
        for status in ("pinned", "planned", "posted_not_pinned", "no_pin_ui", "api_no_pin",
                       "post_failed", "failed", "forbidden", "no_comment_box", "no_session",
                       "no_link", "no_post", "waiting_public", "resolved"):
            self.assertNotEqual(pin_queue.STATUS_LABEL.get(status), status, status)

    def test_youtube_rows_keep_their_url(self):
        pin_queue.record_failure("VID9", channel="youtube", status="posted_not_pinned")
        self.assertEqual(pin_queue.open_rows("youtube")[0]["url"], "https://youtu.be/VID9")


class TestStateHygiene(unittest.TestCase):
    def test_isolated_state_restores_paths(self):
        before = (pin_queue.OPEN, pin_queue.QUEUE, human_tasks.OPEN, human_tasks.QUEUE)
        with isolated_state() as tmp:
            self.assertNotEqual(pin_queue.OPEN, before[0])
            self.assertTrue(pin_queue.OPEN.startswith(tmp))
            pin_queue.record_failure("T1", channel="naver_clip", status="no_post")
            self.assertTrue(os.path.exists(pin_queue.OPEN))
        self.assertEqual((pin_queue.OPEN, pin_queue.QUEUE, human_tasks.OPEN,
                          human_tasks.QUEUE), before)


if __name__ == "__main__":
    unittest.main()
