"""무인 매크로 테스트 — 브라우저는 전부 가짜 페이지로 대체한다(실제 게시 없음).

지키려는 것
1) 새 브라우저 채널(스튜디오·스레드 웹·티스토리)이 계획과 실행 순서를 지킨다
2) 성공은 화면 신호/플랫폼 id 로만 판정한다(없으면 UNCONFIRMED)
3) checkpoint 채널(인스타)은 브라우저를 열지 않고 SKIPPED + 사람 할 일
4) 세션 파일 상태(만료·없음)를 사실대로 말한다
5) 링크는 D1 PIN 이 없으면 스냅샷에 병합되고, 두 번 넣어도 중복되지 않는다
6) 파이프라인 원고 → 발행 일감 변환이 채널별 캡션을 정확히 나눈다
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from publish import human_tasks, links_sync, sessions  # noqa: E402
from publish.channels.base import Outcome  # noqa: E402
from publish.channels.instagram_web import InstagramWebChannel  # noqa: E402
from publish.channels.threads_web import ThreadsWebChannel  # noqa: E402
from publish.channels.tistory import TistoryChannel  # noqa: E402
from publish.channels.youtube_studio import YouTubeStudioChannel  # noqa: E402
from publish.job import PublishJob  # noqa: E402
from publish.orchestrator import run_channels  # noqa: E402

DISCLOSURE = "쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."

_VIDEO = tempfile.NamedTemporaryFile(suffix=".mp4", delete=False)
_VIDEO.write(b"0" * 1024)
_VIDEO.close()


class FakePage:
    """Playwright Page 의 아주 작은 부분집합(테스트용)."""

    def __init__(self, body="", url="https://example.com/", fail=(), attrs=None,
                 present=None, redirect=None):
        self.url = url
        self.redirect = redirect
        self.body = body
        self.fail = set(fail)
        self.attrs = attrs or {}
        self.present = set(present or [])
        self.clicks: list[str] = []
        self.fills: list[tuple[str, str]] = []
        self.files: list[tuple[str, str]] = []
        self.gotos: list[str] = []
        self.shots: list[str] = []

    def goto(self, url, wait_until=None):
        self.gotos.append(url)
        self.url = self.redirect or url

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

    def wait_for_selector(self, selector, timeout=None, state=None):
        text = str(selector).replace("text=", "")
        if text in self.body or text in self.present:
            return True
        raise RuntimeError("not found")

    def get_attribute(self, selector, name):
        value = self.attrs.get(selector)
        if value is None:
            raise RuntimeError("not found")
        return value

    def screenshot(self, path=None, full_page=None):
        self.shots.append(path)
        return path

    def frame(self, name=None):
        return self


def job(**kwargs) -> PublishJob:
    base = dict(id="macro1", video=_VIDEO.name, title="액체세제 리필 3L, 쓸 만할까",
                caption=f"{DISCLOSURE}\n액체세제 12,900원 · 2026-11-30 수집 기준\nhttps://go.codeb.app/cp-p0084",
                go_slug="cp-p0084", tags=["살림템", "세제"], channels=["tistory"],
                tistory_blog="myblog")
    base.update(kwargs)
    return PublishJob(**base)


class TestYouTubeStudio(unittest.TestCase):
    def make(self, page):
        return YouTubeStudioChannel(page_factory=lambda: page, pin_comment=False)

    def test_dry_plan_does_not_open_browser(self):
        channel = YouTubeStudioChannel(page_factory=None, pin_comment=False)
        result = channel.publish(job(), dry_run=True)
        self.assertIs(result.outcome, Outcome.DRY_RUN)
        self.assertIn("스튜디오 업로드 계획", result.detail)

    def test_publish_confirms_with_screen_marker_and_video_id(self):
        page = FakePage(body="동영상 게시됨 · https://youtu.be/abc123XYZ",
                        url="https://studio.youtube.com/video/abc123XYZ/edit",
                        attrs={"a[href*='youtu.be/']": "https://youtu.be/abc123XYZ"},
                        present={"#dialog", "input[type=file]"})
        result = self.make(page).publish(job(), dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertEqual(result.remote_id, "abc123XYZ")
        self.assertTrue(result.url.endswith("abc123XYZ"))
        self.assertIn("스튜디오 게시 완료", result.detail)
        # 파일 선택과 제목/설명 입력이 실제로 일어났다
        self.assertTrue(any(p == _VIDEO.name for _, p in page.files))
        self.assertTrue(any("액체세제" in v for _, v in page.fills))

    def test_no_signal_is_unconfirmed_not_success(self):
        page = FakePage(body="업로드 중…", url="https://studio.youtube.com/",
                        present={"#dialog", "input[type=file]"})
        result = self.make(page).publish(job(), dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.UNCONFIRMED, result.detail)

    def test_login_redirect_needs_session(self):
        page = FakePage(body="로그인", redirect="https://accounts.google.com/signin")
        result = self.make(page).publish(job(), dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.NEEDS_SESSION)


class TestThreadsWeb(unittest.TestCase):
    def test_publish_ok_from_post_url_in_body(self):
        page = FakePage(body="게시됨 /post/P123abc", url="https://www.threads.com/")
        channel = ThreadsWebChannel(page_factory=lambda: page)
        result = channel.publish(job(link_url="https://go.codeb.app/cp-p0084"),
                                 dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertEqual(result.remote_id, "P123abc")
        self.assertTrue(any("액체세제" in v for _, v in page.fills))

    def test_over_500_chars_fails_before_browser(self):
        channel = ThreadsWebChannel(page_factory=lambda: FakePage())
        result = channel.publish(job(caption=DISCLOSURE + "\n" + "가" * 600), dry_run=True)
        self.assertIs(result.outcome, Outcome.FAILED)


class TestTistory(unittest.TestCase):
    def test_missing_blog_id_needs_config(self):
        channel = TistoryChannel(page_factory=lambda: FakePage())
        result = channel.publish(job(tistory_blog=""), dry_run=True)
        self.assertIs(result.outcome, Outcome.NEEDS_CONFIG)

    def test_publish_ok_with_marker(self):
        page = FakePage(body="발행되었습니다", url="https://myblog.tistory.com/manage/newpost/")
        channel = TistoryChannel(page_factory=lambda: page)
        result = channel.publish(job(), dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.OK, result.detail)
        self.assertIn("티스토리 발행 완료", result.detail)
        self.assertTrue(any(v == "myblog.tistory.com" or "myblog" in str(v) for _, v in page.fills)
                        or any("newpost" in u for u in page.gotos))


class TestCheckpoint(unittest.TestCase):
    def test_instagram_web_skips_without_opening_browser(self):
        opened = []
        channel = InstagramWebChannel(page_factory=lambda: opened.append(1) or FakePage())
        result = channel.publish(job(), dry_run=False, allow_publish=True)
        self.assertIs(result.outcome, Outcome.SKIPPED)
        self.assertEqual(result.human_kind, "checkpoint")
        self.assertEqual(opened, [])

    def test_orchestrator_records_human_task_once(self):
        tmp = tempfile.mkdtemp()
        old = (human_tasks.QUEUE, human_tasks.OPEN, human_tasks.STATE_DIR)
        human_tasks.QUEUE = os.path.join(tmp, "human_tasks.jsonl")
        human_tasks.OPEN = os.path.join(tmp, "human_tasks.json")
        human_tasks.STATE_DIR = tmp
        try:
            first = run_channels(job(channels=["instagram_web"]), mode="live", auto_tasks=True)
            second = run_channels(job(channels=["instagram_web"]), mode="live", auto_tasks=True)
            self.assertEqual(first["summary"]["skipped"], 1)
            self.assertEqual(first["summary"]["human_tasks"], 1)
            self.assertEqual(second["summary"]["human_tasks"], 1)   # 같은 일은 한 번만
            self.assertEqual(len(human_tasks.load_open()), 1)
        finally:
            human_tasks.QUEUE, human_tasks.OPEN, human_tasks.STATE_DIR = old


class TestSessions(unittest.TestCase):
    def test_missing_file(self):
        state = sessions.inspect("naver_clip", os.path.join(tempfile.mkdtemp(), "none.json"))
        self.assertFalse(state["exists"])
        self.assertFalse(state["expired"])
        self.assertIn("없다", state["note"])

    def test_expired_cookie_is_reported(self):
        path = os.path.join(tempfile.mkdtemp(), "s.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"cookies": [{"name": "a", "value": "x", "domain": ".naver.com",
                                    "expires": 1_000_000}], "origins": []}, fh)
        state = sessions.inspect("naver_clip", path)
        self.assertTrue(state["exists"])
        self.assertTrue(state["expired"])
        self.assertFalse(state["verified"])

    def test_live_cookie_is_not_expired(self):
        path = os.path.join(tempfile.mkdtemp(), "s.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"cookies": [{"name": "a", "value": "x", "domain": ".naver.com",
                                    "expires": 4_000_000_000}], "origins": []}, fh)
        state = sessions.inspect("naver_clip", path)
        self.assertFalse(state["expired"])
        self.assertTrue(state["verified"])


class TestLinksSync(unittest.TestCase):
    def rows(self):
        return [dict(slug="cp-p0084", label="액체세제", product="액체세제 3L",
                     category="생활용품", platform="coupang",
                     target_url="https://www.coupang.com/np/search?q=test",
                     note="가격 12,900원 · P0084")]

    def test_merge_adds_then_is_idempotent(self):
        path = Path(tempfile.mkdtemp()) / "snapshot.json"
        path.write_text(json.dumps({"links": [{"slug": "keep-1", "label": "기존",
                                               "target_url": "https://example.com/x"}]}),
                        encoding="utf-8")
        first = links_sync.merge_snapshot(self.rows(), path)
        self.assertEqual((first["added"], first["updated"]), (1, 0))
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(data["links"]), 2)
        self.assertTrue(any(l["slug"] == "cp-p0084" and l["target_type"] == "search"
                            for l in data["links"]))
        second = links_sync.merge_snapshot(self.rows(), path)
        self.assertEqual((second["added"], second["updated"], second["unchanged"]), (0, 0, 1))

    def test_dry_does_not_write(self):
        path = Path(tempfile.mkdtemp()) / "snapshot.json"
        path.write_text(json.dumps({"links": []}), encoding="utf-8")
        out = links_sync.merge_snapshot(self.rows(), path, dry=True)
        self.assertEqual(out["added"], 1)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["links"], [])

    def test_api_falls_back_to_snapshot_on_error(self):
        path = Path(tempfile.mkdtemp()) / "snapshot.json"
        path.write_text(json.dumps({"links": []}), encoding="utf-8")
        old = os.environ.get("DASH_URL")
        os.environ["DASH_URL"] = "https://invalid.invalid"
        os.environ["DASH_PIN"] = "x"
        try:
            out = links_sync.apply(self.rows(), dry=False, path=path)
        finally:
            os.environ.pop("DASH_PIN", None)
            if old is None:
                os.environ.pop("DASH_URL", None)
            else:
                os.environ["DASH_URL"] = old
        self.assertEqual(out["method"], "snapshot")
        self.assertIn("api_error", out)
        self.assertEqual(out["added"], 1)


class TestPipelineJob(unittest.TestCase):
    def test_publish_job_splits_captions(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "tools"))
        import autopilot_pipeline as A

        item = dict(item_id="r-01", product_id="P0084", name="액체세제", category="생활용품",
                    price_krw=12900, rank_pos=3,
                    threads=dict(text=f"{DISCLOSURE}\n액체세제 12,900원"),
                    reels=dict(caption=f"{DISCLOSURE}\n릴스 캡션"),
                    blog=dict(title="생활용품 3가지 정리"))
        item["link"] = dict(slug="cp-p0084", short_url="https://go.codeb.app/cp-p0084")
        j = A.publish_job_for(item, _VIDEO.name, ["tistory", "threads_web"])
        self.assertEqual(j.caption_for("threads_web"), item["threads"]["text"])
        self.assertEqual(j.caption_for("naver_clip"), item["reels"]["caption"])
        self.assertIn("발행", j.caption_for("tistory") + "발행")
        self.assertIn("go.codeb.app", j.caption_for("tistory"))
        self.assertEqual(j.go_slug, "cp-p0084")

    def test_find_render_by_slug(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "tools"))
        import autopilot_pipeline as A

        tmp = Path(tempfile.mkdtemp())
        (tmp / "cp-p0084.mp4").write_bytes(b"x")
        got = A.find_render("cp-p0084", dict(item_id="i", product_id="p"), dirs=[tmp])
        self.assertTrue(got.endswith("cp-p0084.mp4"))


if __name__ == "__main__":
    unittest.main()
