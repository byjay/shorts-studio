"""Offline smoke test for the whole Shorts Studio delivery.

    python3 tests/test_webapp.py            # 전체
    python3 tests/test_webapp.py -v         # 자세히
    python3 -m unittest tests.test_webapp   # 같은 것

What it proves, and why each part matters:

  layout      비밀값·산출물이 저장소에 섞이지 않았고 .gitignore 가 막는다
  schema      db/schema.sql 이 D1/SQLite 양쪽에서 그대로 돌고 plan.sql 이 10편을 심는다
  presets     worker.js 의 PRESETS/BANNED 블록이 pilot/*.json 과 일치한다(임베드 검사)
  plan        스토리보드의 모든 자산이 실제 파일로 풀린다(렌더 전에 깨진 참조를 잡는다)
  worker      worker.js 를 QuickJS 로 실행해 인증·승인 게이트·디스패치·리포트·
              이미지 생성·자산 서빙·cron 을 실제 SQL 로 검증한다
  ui          HTML/JS/CSS 가 CSP 안에서 돌 수 있는 형태인지(외부 CDN·인라인 없음),
              앱이 쓰는 DOM id 가 전부 존재하는지, innerHTML 로 주입하지 않는지
  serve       로컬 HTTP 서버가 실제로 페이지와 API 를 서빙하는지
  workflow    render-shorts.yml 이 파싱되고 필요한 단계·시크릿·경로를 갖췄는지
  engine      studio/selftest.py 21/21, studio.jobs select, audio_bed, r2 가드
  upgrade     studio/test_upgrades.py 23/23, tools/apply_upgrade.py --check
"""
from __future__ import annotations

import glob
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
import urllib.request
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

TOKEN = "test-token-0123456789"


def read(*parts: str) -> str:
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def load_json(*parts: str) -> dict:
    return json.loads(read(*parts))


def have_quickjs() -> bool:
    try:
        import quickjs  # noqa: F401
        return True
    except ImportError:
        return False


NEEDS_QUICKJS = unittest.skipUnless(have_quickjs(), "quickjs 없음 (pip install -r requirements-dev.txt)")


# ─────────────────────────────────────────────────────────────────── layout
class RepoLayoutTest(unittest.TestCase):
    REQUIRED = [
        "worker.js", "wrangler.toml", "README.md", ".gitignore", ".env.example",
        "requirements.txt", "requirements-dev.txt", "ARCHITECTURE.md",
        "web/index.html", "web/app.js", "web/styles.css", "web/favicon.svg",
        ".github/workflows/render-shorts.yml",
        "db/schema.sql", "pilot/plan.json", "pilot/plan.sql", "pilot/stories.json",
        "pilot/claims.json", "pilot/presets.json",
        "studio/pipeline.py", "studio/motion.py", "studio/qa.py", "studio/plan.py",
        "studio/ledger.py", "studio/keys.py", "studio/selftest.py", "studio/jobs.py",
        "studio/r2.py", "studio/assets.py", "studio/audio_bed.py",
        "studio/presets.py", "studio/hooks.py", "studio/mixer.py", "studio/revenue.py",
        "studio/test_upgrades.py", "tools/apply_upgrade.py",
        "docs/preview_looks.py", "docs/yt_probe.py", "ANDROID_TOP10_BENCHMARK.md",
        "tools/dev_server.py", "tools/worker_runtime.py", "tools/embed_presets.py",
        "tests/test_webapp.py",
    ]

    def test_required_files_exist(self):
        missing = [p for p in self.REQUIRED if not os.path.exists(os.path.join(ROOT, p))]
        self.assertEqual(missing, [], f"누락: {missing}")

    def test_gitignore_blocks_secrets_and_artifacts(self):
        text = read(".gitignore")
        for pattern in (".env", "*.key", "keys.json", "out/", "state/", "*.db", "__pycache__/"):
            self.assertIn(pattern, text, f".gitignore 에 {pattern} 이 없다")

    def test_no_secret_material_committed(self):
        # 알려진 토큰 모양 + 자격증명 파일. .env.example 은 이름만 있고 값이 비어 있어야 한다.
        patterns = [r"ghp_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}",
                    r"sk-[A-Za-z0-9]{20,}", r"AIza[0-9A-Za-z_-]{30,}",
                    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"]
        offenders = []
        for path in glob.glob(os.path.join(ROOT, "**", "*"), recursive=True):
            if os.path.isdir(path) or "/.git/" in path:
                continue
            if path.endswith((".mp4", ".png", ".jpg")):
                continue
            try:
                text = open(path, encoding="utf-8").read()
            except (UnicodeDecodeError, OSError):
                continue
            for pat in patterns:
                if re.search(pat, text):
                    offenders.append(f"{os.path.relpath(path, ROOT)} :: {pat}")
        self.assertEqual(offenders, [], f"비밀값 의심: {offenders}")
        for name in (".env", "keys.json", "secrets.json"):
            self.assertFalse(os.path.exists(os.path.join(ROOT, name)), f"{name} 이 저장소에 있다")

    def test_env_example_is_empty_template(self):
        lines = [l for l in read(".env.example").splitlines()
                 if l and not l.strip().startswith("#")]
        for line in lines:
            key, _, value = line.partition("=")
            if key.strip() in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
                self.assertEqual(value.strip(), "", f"{key} 에 실제 값이 들어 있다")
            if key.strip() == "ADMIN_TOKEN":
                self.assertIn("change-me", value)

    def test_wrangler_bindings(self):
        cfg = tomllib.loads(read("wrangler.toml"))
        self.assertEqual(cfg["name"], "shorts-studio")
        self.assertEqual(cfg["main"], "worker.js")
        # 2026-12: 공개 API 를 workers.dev 로도 연다(모든 /api/* 는 ADMIN_TOKEN Bearer 필요,
        # wrangler.toml 주석). 값이 불리언으로 명시돼 있는지만 본다.
        self.assertIsInstance(cfg["workers_dev"], bool)
        self.assertEqual(cfg["assets"]["directory"], "./web")
        self.assertEqual(cfg["assets"]["binding"], "WEB")
        self.assertEqual(cfg["d1_databases"][0]["binding"], "DB")
        self.assertEqual(cfg["r2_buckets"][0]["binding"], "ASSETS")
        self.assertEqual(cfg["ai"]["binding"], "AI")
        self.assertTrue(cfg["triggers"]["crons"])
        vars_ = cfg["vars"]
        for secret in ("ADMIN_TOKEN", "GITHUB_PAT", "R2_SECRET_ACCESS_KEY"):
            self.assertNotIn(secret, vars_, f"{secret} 은 vars 가 아니라 secret 이어야 한다")

    def test_worker_has_guard_and_headers(self):
        src = read("worker.js")
        self.assertIn("export default", src)
        self.assertIn("Authorization", src)
        self.assertIn("constantTimeEqual", src)
        for header in ("Content-Security-Policy", "X-Frame-Options", "no-store"):
            self.assertIn(header, src)
        self.assertNotIn("console.log", src)

    IGNORED = ("out/", "state/", ".git/", "node_modules/", ".wrangler/")

    def _tracked_files(self):
        for path in glob.glob(os.path.join(ROOT, "**", "*"), recursive=True):
            rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
            if os.path.isfile(path) and not rel.startswith(self.IGNORED):
                yield path, rel

    def test_no_large_binary_in_repo(self):
        big = [(rel, os.path.getsize(path)) for path, rel in self._tracked_files()
               if os.path.getsize(path) > 5 * 1024 * 1024]
        self.assertEqual(big, [], f"5MB 초과 파일: {big}")

    def test_repo_size_is_sane(self):
        # 커밋될 파일만 센다 (out/·state/ 는 .gitignore 대상)
        total = sum(os.path.getsize(path) for path, _rel in self._tracked_files())
        self.assertLess(total, 40 * 1024 * 1024, f"저장소가 {total/1024/1024:.1f}MB")


# ─────────────────────────────────────────────────────────────────── schema
class SchemaTest(unittest.TestCase):
    def setUp(self):
        import sqlite3
        self.sqlite3 = sqlite3
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(read("db/schema.sql"))

    def tearDown(self):
        self.db.close()

    def test_tables_present(self):
        names = {r[0] for r in self.db.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
        for table in ("shows", "runs", "steps", "api_calls", "shorts", "scenes", "claims",
                      "claim_uses", "renders", "qa_checks", "publishes", "incidents",
                      "assets", "usage_counters"):
            self.assertIn(table, names)
        for view in ("v_daily_cost", "v_render_health"):
            self.assertIn(view, names)

    def test_schema_is_idempotent(self):
        self.db.executescript(read("db/schema.sql"))  # 두 번 돌아도 깨지지 않는다

    def test_show_seed(self):
        row = self.db.execute("SELECT id, name FROM shows").fetchone()
        self.assertEqual(row, ("gisa", "기사클럽"))

    def test_plan_sql_seeds_ten_pilot_episodes(self):
        self.db.executescript(read("pilot", "plan.sql"))
        shorts = self.db.execute("SELECT COUNT(*) FROM shorts").fetchone()[0]
        scenes = self.db.execute("SELECT COUNT(*) FROM scenes").fetchone()[0]
        self.assertEqual(shorts, 10)
        self.assertEqual(scenes, 46)
        first = self.db.execute(
            "SELECT hook, status, duration_s FROM shorts WHERE id='gisa-01-commute'").fetchone()
        self.assertTrue(first[0])
        self.assertEqual(first[1], "scripted")
        self.assertGreater(first[2], 15)

    def test_steps_run_id_nullable_for_human_actions(self):
        cur = self.db.execute(
            "INSERT INTO steps(agent, action, status, detail_json) VALUES('human','approve','ok','{}')")
        self.assertGreater(cur.lastrowid, 0)

    def test_usage_counter_upsert(self):
        self.db.execute("INSERT INTO usage_counters(day,provider,metric,amount) VALUES('2026-11-30','cloudflare-ai','neurons',10)")
        self.db.execute("INSERT INTO usage_counters(day,provider,metric,amount) VALUES('2026-11-30','cloudflare-ai','neurons',5)"
                        " ON CONFLICT(day,provider,metric) DO UPDATE SET amount = amount + 5")
        total = self.db.execute("SELECT amount FROM usage_counters").fetchone()[0]
        self.assertEqual(total, 15)

    def test_qa_view_aggregates_failures(self):
        self.db.executescript(read("pilot", "plan.sql"))
        self.db.execute("INSERT INTO renders(id, short_id, engine, finger_print) VALUES('r1','gisa-01-commute','pil-ffmpeg','fp')")
        self.db.execute("INSERT INTO qa_checks(render_id,check_name,passed) VALUES('r1','fps',1)")
        self.db.execute("INSERT INTO qa_checks(render_id,check_name,passed) VALUES('r1','loudness',0)")
        row = self.db.execute(
            "SELECT failed_checks, checks FROM v_render_health WHERE render_id='r1'").fetchone()
        self.assertEqual(row, (1, 2))


# ───────────────────────────────────────────────────────── presets and plan
class PresetPlanTest(unittest.TestCase):
    def test_worker_preset_block_matches_json(self):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "embed_presets.py"), "--check"],
                           cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)

    def test_presets_have_valid_shape(self):
        data = load_json("pilot", "presets.json")
        self.assertGreaterEqual(len(data["presets"]), 4)
        ids = [p["id"] for p in data["presets"]]
        self.assertEqual(len(ids), len(set(ids)), "프리셋 id 중복")
        for p in data["presets"]:
            self.assertTrue(p["label"])
            self.assertGreaterEqual(len(p["scenes"]), 3, p["id"])
            for sc in p["scenes"]:
                self.assertIn(sc["kind"], ("still", "capture", "route"), p["id"])
                self.assertTrue(sc["asset"])
                self.assertTrue(sc["line"])
            self.assertTrue(any("{topic}" in (sc["line"] + sc.get("onscreen", ""))
                                for sc in p["scenes"]), f"{p['id']}: 주제 치환 지점이 없다")

    def test_every_plan_asset_resolves(self):
        from studio import assets
        plan = load_json("pilot", "plan.json")
        missing = []
        for short in plan["shorts"]:
            for sc in short["scenes"]:
                if not assets.exists(sc["asset"]):
                    missing.append(f"{short['id']}:{sc['asset']}")
        self.assertEqual(missing, [], f"해석 불가 자산: {missing}")

    def test_every_preset_asset_resolves(self):
        from studio import assets
        data = load_json("pilot", "presets.json")
        missing = [f"{p['id']}:{s['asset']}" for p in data["presets"]
                   for s in p["scenes"] if not assets.exists(s["asset"])]
        self.assertEqual(missing, [])

    def test_plan_has_ten_shorts_with_sane_duration(self):
        plan = load_json("pilot", "plan.json")
        self.assertEqual(len(plan["shorts"]), 10)
        self.assertEqual(plan["errors"], [])
        for short in plan["shorts"]:
            self.assertGreaterEqual(short["duration_s"], 15)
            self.assertLessEqual(short["duration_s"], 59)
            self.assertGreaterEqual(len(short["scenes"]), 4)

    def test_assets_are_present_for_all_three_kinds(self):
        for sub in ("photos", "captures", "shots", "fonts"):
            files = os.listdir(os.path.join(ROOT, "assets", sub))
            self.assertTrue(files, f"assets/{sub} 이 비었다")
        for name in ("Pretendard-Black.otf", "Pretendard-Bold.otf"):
            self.assertIn(name, os.listdir(os.path.join(ROOT, "assets", "fonts")))


# ────────────────────────────────────────────────────────────── worker API
@NEEDS_QUICKJS
class WorkerApiTest(unittest.TestCase):
    def setUp(self):
        from worker_runtime import WorkerRuntime
        self.rt = WorkerRuntime(vars={"GITHUB_PAT": "fake-pat-for-tests-0001"})
        self.rt.db.executescript(read("pilot", "plan.sql"))
        self.rt.db.commit()

    def tearDown(self):
        self.rt.close()

    # ---- auth
    def test_health_is_open(self):
        code, body = self.rt.call("GET", "/api/health", token=None)
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["bindings"], {"db": True, "r2": True, "ai": True})

    def test_everything_else_needs_the_token(self):
        for path in ("/api/dashboard", "/api/episodes", "/api/presets", "/api/logs"):
            self.assertEqual(self.rt.fetch("GET", path, token=None)[0], 401, path)
        self.assertEqual(self.rt.call("POST", "/api/episodes", {"topic": "x" * 5},
                                      token="wrong-token")[0], 401)
        self.assertEqual(self.rt.fetch("GET", "/api/assets/images/x.png", token=None)[0], 401)

    def test_security_headers_on_json(self):
        _code, headers, _raw = self.rt.fetch("GET", "/api/health", token=None)
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertIn("default-src 'self'", headers.get("content-security-policy", ""))
        self.assertEqual(headers.get("x-frame-options"), "DENY")

    # ---- dashboard
    def test_dashboard_shape(self):
        code, body = self.rt.call("GET", "/api/dashboard")
        self.assertEqual(code, 200)
        self.assertEqual(body["totals"]["episodes"], 10)
        self.assertEqual(body["totals"]["by_status"]["scripted"], 10)
        for key in ("budget", "queue", "runs", "renders", "incidents", "presets", "renderer"):
            self.assertIn(key, body)
        self.assertEqual(body["budget"]["neurons"]["limit"], 10000)
        self.assertTrue(body["renderer"]["dispatch_ready"])
        self.assertEqual(len(body["queue"]), 10)

    def test_presets_endpoint(self):
        code, body = self.rt.call("GET", "/api/presets")
        self.assertEqual(code, 200)
        self.assertEqual([p["id"] for p in body["presets"]],
                         [p["id"] for p in load_json("pilot", "presets.json")["presets"]])

    # ---- create
    def test_create_episode_from_preset(self):
        code, body = self.rt.call("POST", "/api/episodes",
                                  {"preset_id": "app-ui-type", "topic": "전기기사 실기 CBT"})
        self.assertEqual(code, 201)
        ep = body["episodes"][0]
        self.assertEqual(ep["status"], "draft")
        self.assertIn("전기기사", ep["title"])
        code, detail = self.rt.call("GET", f"/api/episodes/{ep['id']}")
        self.assertEqual(code, 200)
        self.assertEqual(len(detail["episode"]["scenes"]), 5)
        self.assertGreater(detail["episode"]["duration_s"], 15)
        self.assertTrue(detail["episode"]["fingerprint"])

    def test_create_multiple_episodes_gets_unique_ids(self):
        code, body = self.rt.call("POST", "/api/episodes",
                                  {"preset_id": "real-type", "topic": "오답노트", "count": 3})
        self.assertEqual(code, 201)
        ids = [e["id"] for e in body["episodes"]]
        self.assertEqual(len(set(ids)), 3)
        code, listed = self.rt.call("GET", "/api/episodes?status=draft")
        self.assertEqual(len(listed["episodes"]), 3)

    def test_create_rejects_unknown_preset(self):
        code, body = self.rt.call("POST", "/api/episodes", {"preset_id": "nope", "topic": "테스트"})
        self.assertEqual(code, 422)
        self.assertEqual(body["error"], "unknown_preset")
        self.assertTrue(body["allowed"])

    def test_create_rejects_banned_phrase(self):
        code, body = self.rt.call("POST", "/api/episodes",
                                  {"preset_id": "real-type", "topic": "AI 튜터로 합격예측"})
        self.assertEqual(code, 422)
        self.assertEqual(body["error"], "banned_phrase")
        self.assertIn("AI 튜터", body["phrases"])

    def test_create_rejects_short_topic(self):
        code, body = self.rt.call("POST", "/api/episodes", {"preset_id": "real-type", "topic": "가"})
        self.assertEqual(code, 422)
        self.assertEqual(body["error"], "topic_required")

    def test_episode_not_found(self):
        self.assertEqual(self.rt.call("GET", "/api/episodes/nope")[0], 404)

    # ---- approval gate
    def test_approval_gate_blocks_dispatch(self):
        code, body = self.rt.call("POST", "/api/jobs/dispatch", {"episode_id": "gisa-01-commute"})
        self.assertEqual(code, 409)
        self.assertEqual(body["error"], "approval_required")
        self.assertEqual(body["status"], "scripted")
        self.assertEqual(self.rt.http_calls, [])

    def test_approve_then_dispatch_hits_github(self):
        code, _ = self.rt.call("POST", "/api/episodes/gisa-01-commute/approve", {"by": "tester"})
        self.assertEqual(code, 200)
        self.assertEqual(self.rt.call("POST", "/api/episodes/gisa-01-commute/approve", {})[0], 409)

        code, body = self.rt.call("POST", "/api/jobs/dispatch", {"episode_id": "gisa-01-commute"})
        self.assertEqual(code, 202)
        self.assertTrue(body["dispatched"])
        self.assertEqual(len(self.rt.http_calls), 1)
        call = self.rt.http_calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["url"],
                         "https://api.github.com/repos/byjay/shorts-studio/actions/workflows/"
                         "render-shorts.yml/dispatches")
        self.assertEqual(call["headers"]["Authorization"], "Bearer fake-pat-for-tests-0001")
        sent = json.loads(call["body"])
        self.assertEqual(sent["ref"], "main")
        self.assertEqual(sent["inputs"]["episode_id"], "gisa-01-commute")
        self.assertNotIn("fake-pat-for-tests", json.dumps(body), "PAT 가 응답으로 새면 안 된다")
        code, detail = self.rt.call("GET", "/api/episodes/gisa-01-commute")
        self.assertEqual(detail["episode"]["status"], "queued")

    def test_batch_dispatch_takes_approved_only(self):
        for ep in ("gisa-01-commute", "gisa-02-d7"):
            self.rt.call("POST", f"/api/episodes/{ep}/approve", {})
        code, body = self.rt.call("POST", "/api/jobs/dispatch", {"limit": 2})
        self.assertEqual(code, 202)
        self.assertEqual(sorted(body["episodes"]), ["gisa-01-commute", "gisa-02-d7"])
        self.assertEqual(json.loads(self.rt.http_calls[0]["body"])["inputs"]["batch"], "true")

    def test_dispatch_without_pat_queues_in_d1(self):
        rt = type(self.rt)(vars={})  # PAT 없는 Worker
        try:
            rt.db.executescript(read("pilot", "plan.sql"))
            rt.db.commit()
            rt.call("POST", "/api/episodes/gisa-01-commute/approve", {})
            code, body = rt.call("POST", "/api/jobs/dispatch", {"episode_id": "gisa-01-commute"})
            self.assertEqual(code, 202)
            self.assertFalse(body["dispatched"])
            self.assertIn("GITHUB_PAT", body["note"])
            self.assertEqual(rt.http_calls, [])
            self.assertEqual(rt.call("GET", "/api/dashboard")[1]["totals"]["by_status"]["queued"], 1)
        finally:
            rt.close()

    def test_failed_dispatch_reverts_episode_and_reports(self):
        self.rt.call("POST", "/api/episodes/gisa-01-commute/approve", {})
        self.rt.http_status_override = 500
        code, body = self.rt.call("POST", "/api/jobs/dispatch", {"episode_id": "gisa-01-commute"})
        self.assertEqual(code, 502)
        self.assertFalse(body["dispatched"])
        self.assertEqual(body["http"], 500)
        self.assertEqual(body["reverted"], ["gisa-01-commute"])
        detail = self.rt.call("GET", "/api/episodes/gisa-01-commute")[1]
        self.assertEqual(detail["episode"]["status"], "approved")
        dash = self.rt.call("GET", "/api/dashboard")[1]
        self.assertTrue(any(i["code"] == "dispatch_failed" for i in dash["incidents"]))
        # 실패한 런은 failed 로 남고, 큐에는 승인 상태로 다시 보인다
        self.assertEqual(dash["totals"]["by_status"]["approved"], 1)
        self.assertEqual(dash["totals"]["by_status"]["queued"], 0)

    def test_batch_dispatch_without_approved_is_409(self):
        code, body = self.rt.call("POST", "/api/jobs/dispatch", {})
        self.assertEqual(code, 409)
        self.assertEqual(body["error"], "nothing_to_render")

    # ---- report
    def test_report_success_updates_episode_and_qa(self):
        checks = [{"check": n, "passed": True, "observed": 1} for n in
                  ("resolution", "fps", "vcodec", "pix_fmt", "acodec", "sample_rate",
                   "channels", "duration", "loudness", "true_peak")]
        code, body = self.rt.call("POST", "/api/jobs/report", {
            "short_id": "gisa-01-commute", "status": "rendered", "duration_s": 15.6,
            "size_bytes": 2_400_000, "r2_key": "renders/gisa-01-commute/gisa-01-commute.mp4",
            "fingerprint": "abc12345", "tts_chars": 233, "checks": checks,
        })
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "rendered")
        self.assertEqual(body["failed"], 0)
        code, detail = self.rt.call("GET", "/api/episodes/gisa-01-commute")
        self.assertEqual(detail["episode"]["status"], "rendered")
        self.assertEqual(detail["episode"]["r2_key"], "renders/gisa-01-commute/gisa-01-commute.mp4")
        self.assertEqual(len(detail["qa"]), 10)
        dash = self.rt.call("GET", "/api/dashboard")[1]
        self.assertEqual(dash["totals"]["qa_pass_rate"], 100.0)
        self.assertEqual(dash["totals"]["assets"], 1)
        self.assertEqual(dash["budget"]["tts_chars"]["used"], 233)

    def test_report_failure_raises_incident(self):
        code, body = self.rt.call("POST", "/api/jobs/report", {
            "short_id": "gisa-01-commute", "status": "failed",
            "checks": [{"check": "loudness", "passed": False, "observed": -8.9}],
        })
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "failed")
        dash = self.rt.call("GET", "/api/dashboard")[1]
        self.assertEqual(dash["totals"]["incidents_open"], 1)
        self.assertEqual(dash["incidents"][0]["code"], "qa_failed")
        self.assertIn("loudness", dash["incidents"][0]["message"])
        self.assertEqual(dash["totals"]["by_status"]["failed"], 1)

    def test_report_unknown_episode(self):
        self.assertEqual(self.rt.call("POST", "/api/jobs/report", {"short_id": "nope"})[0], 404)

    def test_incident_resolve(self):
        self.rt.call("POST", "/api/jobs/report", {"short_id": "gisa-01-commute", "status": "failed"})
        incident_id = self.rt.call("GET", "/api/dashboard")[1]["incidents"][0]["id"]
        code, body = self.rt.call("POST", f"/api/incidents/{incident_id}/resolve")
        self.assertEqual(code, 200)
        self.assertEqual(self.rt.call("GET", "/api/dashboard")[1]["totals"]["incidents_open"], 0)

    # ---- images
    def test_image_generate_stores_png_and_counts_neurons(self):
        code, body = self.rt.call("POST", "/api/images/generate", {
            "prompt": "조용한 밤의 책상, 세로 쇼츠 배경", "width": 768, "height": 1344, "steps": 4})
        self.assertEqual(code, 200)
        self.assertTrue(body["key"].startswith("images/"))
        self.assertEqual(body["neurons"], 67.2)
        self.assertIn(body["key"], self.rt.r2)
        self.assertEqual(self.rt.ai_calls[0]["model"], "@cf/black-forest-labs/flux-1-schnell")
        self.assertEqual(self.rt.ai_calls[0]["inputs"]["steps"], 4)
        dash = self.rt.call("GET", "/api/dashboard")[1]
        self.assertEqual(dash["budget"]["neurons"]["used"], 68)  # ceil
        self.assertEqual(dash["totals"]["assets"], 1)
        status, headers, raw = self.rt.fetch("GET", f"/api/assets/{body['key']}")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "image/png")
        self.assertTrue(raw.startswith(b"\x89PNG"))

    def test_image_budget_refusal_and_force(self):
        rt = type(self.rt)(vars={"FREE_NEURONS_PER_DAY": "50"})
        try:
            code, body = rt.call("POST", "/api/images/generate", {"prompt": "테스트 이미지"})
            self.assertEqual(code, 429)
            self.assertEqual(body["error"], "neuron_budget")
            self.assertGreater(body["request"], 50)
            code, body = rt.call("POST", "/api/images/generate",
                                 {"prompt": "테스트 이미지", "force": True})
            self.assertEqual(code, 200)
        finally:
            rt.close()

    def test_image_validation(self):
        self.assertEqual(self.rt.call("POST", "/api/images/generate", {"prompt": "x"})[0], 422)
        self.assertEqual(self.rt.call("POST", "/api/images/generate",
                                      {"prompt": "정상 프롬프트", "width": 777})[0], 422)

    # ---- assets
    def test_asset_guards(self):
        self.rt.r2["renders/a/b.mp4"] = (b"0123456789", "video/mp4")
        code, headers, raw = self.rt.fetch("GET", "/api/assets/renders/a/b.mp4")
        self.assertEqual((code, raw), (200, b"0123456789"))
        self.assertEqual(headers["accept-ranges"], "bytes")

        code, headers, raw = self.rt.fetch("GET", "/api/assets/renders/a/b.mp4",
                                          headers={"Range": "bytes=2-5"})
        self.assertEqual(code, 206)
        self.assertEqual(raw, b"2345")
        self.assertEqual(headers["content-range"], "bytes 2-5/10")

        for bad in ("/api/assets/renders/../secret.mp4", "/api/assets/conf/x.png",
                    "/api/assets/", "/api/assets/images/%2e%2e/x.png"):
            self.assertIn(self.rt.call("GET", bad)[0], (400, 404), bad)
        self.assertEqual(self.rt.call("GET", "/api/assets/renders/missing.mp4")[0], 404)

    # ---- logs & misc
    def test_logs_endpoint_records_human_and_api_actions(self):
        self.rt.call("POST", "/api/episodes/gisa-01-commute/approve", {"by": "tester"})
        self.rt.call("POST", "/api/images/generate", {"prompt": "로그 확인용 이미지"})
        code, body = self.rt.call("GET", "/api/logs?limit=10")
        self.assertEqual(code, 200)
        actions = [s["action"] for s in body["steps"]]
        self.assertIn("approve", actions)
        self.assertIn("image_generate", actions)
        self.assertTrue(body["api_calls"])

    def test_unknown_route_and_bad_json(self):
        self.assertEqual(self.rt.call("GET", "/api/nope")[0], 404)
        status, _headers, raw = self.rt.fetch("POST", "/api/episodes", None,
                                              headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)

    def test_missing_admin_token_is_503(self):
        rt = type(self.rt)(vars={"ADMIN_TOKEN": ""})
        try:
            code, body = rt.call("GET", "/api/dashboard")
            self.assertEqual(code, 503)
            self.assertEqual(body["error"], "admin_token_not_configured")
        finally:
            rt.close()

    # ---- cron
    def test_cron_flags_stale_runs(self):
        self.rt.db.execute(
            "INSERT INTO runs(id, show_id, purpose, status, started_at)"
            " VALUES('run-stale','gisa','render','running', datetime('now','-3 hours'))")
        self.rt.db.commit()
        self.assertEqual(self.rt.run_cron(), "ok")
        dash = self.rt.call("GET", "/api/dashboard")[1]
        self.assertTrue(any(i["code"] == "run_stale" for i in dash["incidents"]))
        status = self.rt.db.execute("SELECT status FROM runs WHERE id='run-stale'").fetchone()[0]
        self.assertEqual(status, "failed")

    def test_cron_auto_dispatch_when_enabled(self):
        rt = type(self.rt)(vars={"GITHUB_PAT": "fake-pat-auto", "AUTO_DISPATCH": "true",
                                 "BATCH_LIMIT": "2"})
        try:
            rt.db.executescript(read("pilot", "plan.sql"))
            rt.db.commit()
            rt.call("POST", "/api/episodes/gisa-01-commute/approve", {})
            rt.run_cron()
            self.assertEqual(len(rt.http_calls), 1)
            self.assertIn("render-shorts.yml", rt.http_calls[0]["url"])
        finally:
            rt.close()


# ──────────────────────────────────────────────────────────────────── web UI
class WebUiTest(unittest.TestCase):
    def setUp(self):
        self.html = read("web", "index.html")
        self.js = read("web", "app.js")
        self.css = read("web", "styles.css")

    def test_no_external_resources(self):
        self.assertNotIn("http://", self.html.replace("http://www.w3.org", ""))
        self.assertNotIn("https://", self.html)
        self.assertNotIn("//cdn.", self.html)
        for src in re.findall(r'(?:src|href)="([^"]+)"', self.html):
            self.assertTrue(src.startswith("/") or src.startswith("#"), f"상대경로 아님: {src}")

    def test_no_inline_script_style_or_handlers(self):
        self.assertFalse(re.search(r"<style\b", self.html), "인라인 <style> 은 CSP 가 막는다")
        self.assertFalse(re.search(r"<script(?![^>]*\bsrc=)", self.html), "인라인 <script> 금지")
        self.assertFalse(re.search(r"\sstyle=\"", self.html), "style 속성 금지(CSP)")
        self.assertFalse(re.search(r"\son(click|load|error|submit)=\"", self.html), "인라인 핸들러 금지")

    def test_html_parses_and_has_required_sections(self):
        class P(HTMLParser):
            def __init__(self):
                super().__init__()
                self.ids, self.tags = set(), []

            def handle_starttag(self, tag, attrs):
                self.tags.append(tag)
                for k, v in attrs:
                    if k == "id":
                        self.ids.add(v)

        p = P()
        p.feed(self.html)
        for required in ("conn", "queueList", "presetList", "imagePrompt", "btnPhoto",
                         "btnApprove", "btnReject", "btnRender", "btnImage"):
            self.assertIn(required, p.ids, f"#{required} 없음")
        self.assertIn("html", p.tags)
        self.assertNotIn("iframe", p.tags)

    def test_app_js_ids_exist_in_html(self):
        used = set(re.findall(r'\$\("([A-Za-z0-9_-]+)"\)', self.js))
        self.assertGreater(len(used), 20)
        missing = sorted(i for i in used if f'id="{i}"' not in self.html)
        self.assertEqual(missing, [], f"HTML 에 없는 id: {missing}")

    def test_app_js_is_xss_safe_and_uses_session_storage(self):
        self.assertNotIn(".innerHTML", self.js)
        self.assertNotIn("document.write", self.js)
        self.assertNotIn("eval(", self.js)
        self.assertIn("sessionStorage.setItem", self.js)
        self.assertIn("sessionStorage.getItem", self.js)
        self.assertNotIn("localStorage", self.js)
        self.assertNotIn("document.cookie", self.js)
        self.assertIn("Authorization", self.js)

    def test_css_has_dark_theme_and_responsive_rules(self):
        self.assertIn("--bg:", self.css)
        self.assertIn("@media (max-width:", self.css)
        self.assertIn("prefers-reduced-motion", self.css)
        self.assertNotIn("@import", self.css)
        self.assertNotIn("url(http", self.css)

    @NEEDS_QUICKJS
    def test_app_js_syntax(self):
        import quickjs
        ctx = quickjs.Context()
        # new Function(src) 는 파싱만 하고 실행하지 않는다(DOM 없이 구문검사)
        ctx.eval("new Function(" + json.dumps(self.js) + ")")


# ─────────────────────────────────────────────────────────── local serving
@NEEDS_QUICKJS
class DevServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from http.server import HTTPServer
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import dev_server
        from worker_runtime import WorkerRuntime

        cls.tmp = tempfile.TemporaryDirectory()
        db = os.path.join(cls.tmp.name, "dev.db")
        cls.runtime = WorkerRuntime(db_path=db, vars={"ADMIN_TOKEN": TOKEN})
        with open(os.path.join(ROOT, "pilot", "plan.sql"), encoding="utf-8") as f:
            cls.runtime.db.executescript(f.read())
        cls.runtime.db.commit()
        dev_server.Handler.runtime = cls.runtime
        cls.httpd = HTTPServer(("127.0.0.1", 0), dev_server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.runtime.close()
        cls.tmp.cleanup()

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def get(self, path, token=None):
        req = urllib.request.Request(self.url(path))
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_serves_index_and_assets(self):
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn("Shorts Studio", body.decode("utf-8"))
        for path, ctype in (("/app.js", "javascript"), ("/styles.css", "text/css"),
                            ("/favicon.svg", "svg")):
            status, headers, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertIn(ctype, headers["Content-Type"])
            self.assertTrue(body)

    def test_api_requires_token(self):
        self.assertEqual(self.get("/api/health")[0], 200)
        self.assertEqual(self.get("/api/dashboard")[0], 401)
        status, _h, body = self.get("/api/dashboard", token=TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["totals"]["episodes"], 10)

    def test_unknown_path_is_404(self):
        self.assertEqual(self.get("/nope.html")[0], 404)
        # 인증 전에는 없는 경로도 401 이다(라우트 열거를 막는다), 토큰이 있으면 404
        self.assertEqual(self.get("/api/nope")[0], 401)
        self.assertEqual(self.get("/api/nope", token=TOKEN)[0], 404)


# ──────────────────────────────────────────────────────────────── workflow
class WorkflowTest(unittest.TestCase):
    def setUp(self):
        import yaml
        self.doc = yaml.safe_load(read(".github", "workflows", "render-shorts.yml"))
        # YAML 1.1 은 `on:` 을 True 로 읽는다
        self.triggers = self.doc.get("on") or self.doc.get(True)

    def test_triggers(self):
        self.assertIn("workflow_dispatch", self.triggers)
        inputs = self.triggers["workflow_dispatch"]["inputs"]
        self.assertIn("episode_id", inputs)
        self.assertIn("batch", inputs)
        # 2026-12-02: 월 2,000분 한도 소진으로 cron 제거 — 수동 실행만 허용(워크플로 주석).
        self.assertNotIn("schedule", self.triggers)

    def test_job_runs_engine_and_reports(self):
        job = self.doc["jobs"]["render"]
        self.assertEqual(job["runs-on"], "ubuntu-latest")
        self.assertLessEqual(job["timeout-minutes"], 60)
        script = json.dumps(job, ensure_ascii=False)
        for needle in ("apt-get install", "ffmpeg", "pip install -r requirements.txt",
                       "studio/selftest.py", "studio.jobs select", "studio.jobs run",
                       "actions/upload-artifact", "out/**/*.mp4"):
            self.assertIn(needle, script, needle)

    def test_uses_secrets_not_hardcoded_tokens(self):
        script = json.dumps(self.doc, ensure_ascii=False)
        self.assertIn("secrets.STUDIO_ADMIN_TOKEN", script)
        self.assertIn("secrets.R2_SECRET_ACCESS_KEY", script)
        self.assertNotRegex(script, r"ghp_[A-Za-z0-9]{20,}")
        self.assertEqual(self.doc["permissions"], {"contents": "read"})

    def test_referenced_files_exist(self):
        for path in ("requirements.txt", "studio/selftest.py", "studio/jobs.py"):
            self.assertTrue(os.path.exists(os.path.join(ROOT, path)), path)


# ─────────────────────────────────────────────────────────── python engine
class EngineTest(unittest.TestCase):
    @staticmethod
    def _run_suite(path_args):
        r = subprocess.run([sys.executable, *path_args], cwd=ROOT,
                           capture_output=True, text=True, timeout=300)
        return r

    @staticmethod
    def _passed(out: str):
        """'21/21 passed' → (21, 21). 검사 개수는 늘어날 수 있으므로 총계를 고정하지 않는다."""
        m = re.findall(r"(\d+)/(\d+) passed", out)
        return tuple(int(x) for x in m[-1]) if m else (0, -1)

    def test_selftest_passes(self):
        # 하한만 고정한다: 엔진 검사가 14개 미만으로 줄면 회귀다.
        r = self._run_suite([os.path.join("studio", "selftest.py")])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ok, total = self._passed(r.stdout)
        self.assertGreaterEqual(total, 14, r.stdout)
        self.assertEqual(ok, total, r.stdout)

    def test_upgrade_suite_passes(self):
        r = self._run_suite(["-m", "studio.test_upgrades"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ok, total = self._passed(r.stdout)
        self.assertEqual(total, 23, r.stdout)
        self.assertEqual(ok, 23, r.stdout)

    def test_upgrade_wiring_applied(self):
        # 렌더러(pipeline/motion/selftest)에 룩·전환·자막·믹서 배선이 남아 있는지.
        r = self._run_suite([os.path.join("tools", "apply_upgrade.py"), "--check"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("applied", r.stdout)

    def test_jobs_select_from_plan(self):
        # --from-plan 의 기본 소스는 상품 공장(factory)이다. 파일럿 순서는 SHORTS_SOURCE=pilot.
        env = dict(os.environ, SHORTS_SOURCE="pilot")
        r = subprocess.run([sys.executable, "-m", "studio.jobs", "select", "--from-plan",
                            "--limit", "2"], cwd=ROOT, capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        body = json.loads(r.stdout)
        self.assertEqual(body["episodes"], ["gisa-01-commute", "gisa-02-d7"])
        self.assertEqual(body["errors"], [])

    def test_jobs_select_manual_unknown_id_fails(self):
        r = subprocess.run([sys.executable, "-m", "studio.jobs", "select",
                            "--manual", "does-not-exist"], cwd=ROOT,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        body = json.loads(r.stdout)
        self.assertEqual(body["episodes"], [])
        self.assertIn("not in pilot/plan.json", " ".join(body["errors"]))

    def test_pipeline_accepts_episode_file(self):
        r = subprocess.run([sys.executable, "-m", "studio.pipeline", "--help"],
                           cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        for flag in ("--episode", "--out-dir", "--report-url", "--upload-r2"):
            self.assertIn(flag, r.stdout)

    def test_audio_bed_is_self_contained(self):
        from studio import audio_bed
        bed = audio_bed.make_bed(2.0, seed=1, bpm=96)
        self.assertEqual(len(bed), int(2.0 * audio_bed.SR))
        self.assertLess(float(abs(bed).max()), 1.0)

    def test_r2_is_optional(self):
        from studio import r2
        for key in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
            os.environ.pop(key, None)
        self.assertFalse(r2.configured())
        self.assertIsNone(r2.client())
        self.assertIsNone(r2.upload_file(__file__, "test/x.txt"))

    def test_asset_resolution_reports_missing(self):
        from studio import assets
        self.assertFalse(assets.exists("photo:definitely_missing.png"))
        self.assertTrue(assets.exists("photo:exam_room.png"))  # .png 참조 → .jpg 로 해석
        with self.assertRaises(FileNotFoundError):
            assets.resolve("")
        with self.assertRaises(FileNotFoundError):
            assets.resolve("weird:thing.png")


if __name__ == "__main__":
    unittest.main(verbosity=2)
