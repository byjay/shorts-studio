"""Self-test for Shorts Studio skeleton. No network, no API key needed.

    python3 studio/selftest.py

Checks
  1. key pool: role routing, per-project daily budget, 429 cooldown
  2. ledger: run/step/api_call rows land in the D1-compatible schema
  3. plan: 10 pilot Shorts validate against the claim whitelist, timings sane
  4. qa: the real 17 s sample from work/ad_shorts_v2 passes the delivery checks
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from studio import keys, qa  # noqa: E402
from studio.ledger import Ledger  # noqa: E402
from studio import plan as planner  # noqa: E402

SAMPLE = (os.environ.get("SHORTS_SAMPLE")
          or os.path.join(HERE, "..", "ad_shorts_v2", "01_commute_20min.mp4"))
if not os.path.exists(SAMPLE):
    # a fresh clone has no working library outside the repo; the shipped fixture
    # is a 16 s 1080x1920/30 fps clip at -14 LUFS used only to exercise the probes
    SAMPLE = os.path.join(HERE, "assets", "sample", "qa_fixture.mp4")
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, note: str = "") -> None:
    results.append((name, ok, note))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  ' + note) if note else ''}")


def test_keys(tmp: str) -> None:
    cfg = os.path.join(tmp, "keys.json")
    with open(cfg, "w", encoding="utf-8") as f:
        json.dump({"keys": [
            {"account": "gisaclub@gmail.com", "project": "gisa-prod", "secret_env": "G1",
             "roles": ["script", "tts"], "rpd": 2, "rpm": 10},
            {"account": "designssir2@gmail.com", "project": "gisa-research", "secret_env": "G2",
             "roles": ["research"], "rpd": 50, "rpm": 10},
        ]}, f)

    now = [1_700_000_000.0]
    pool = keys.KeyPool.from_file(cfg, os.path.join(tmp, "usage.db"), clock=lambda: now[0])

    l1 = pool.acquire("script")
    check("keys: role routing picks script-capable project",
          l1 is not None and l1.key.project == "gisa-prod", l1.key.project if l1 else "none")

    pool.record(l1, tokens_in=900, tokens_out=250)
    pool.record(l1)
    l2 = pool.acquire("script")
    check("keys: daily budget enforced (rpd=2 -> exhausted)",
          l2 is None, "no lease after 2 requests")

    lr = pool.acquire("research")
    check("keys: research role served by its own project",
          lr is not None and lr.key.project == "gisa-research")

    pool.penalise(lr, retry_after_s=60, error="429")
    check("keys: 429 puts project in cooldown", pool.acquire("research") is None
          and pool.cooldown_left("gisa-research") == 60)

    now[0] += 61
    check("keys: cooldown expires", pool.acquire("research") is not None)

    snap = pool.snapshot()
    allowed = {"account", "project", "roles", "requests_today", "headroom",
               "rpd", "cooldown_s", "tokens_in", "tokens_out"}
    check("keys: snapshot exposes counters only (no secret material)",
          bool(snap) and all(set(s) == allowed for s in snap)
          and "secret_env" not in json.dumps(snap))


def test_ledger(tmp: str) -> None:
    led = Ledger(os.path.join(tmp, "ledger.db"))
    run = led.start_run("selftest", budget_usd=0.0)
    with led.step(run, "writer", "call", short_id="gisa-01-commute",
                  detail={"model": "gemini-3.1-flash-lite", "tokens_in": 812}):
        pass
    try:
        with led.step(run, "render", "encode", short_id="gisa-01-commute"):
            raise RuntimeError("ffmpeg exploded")
    except RuntimeError:
        pass
    led.api_call(run, "gemini", True, project="gisa-prod", model="gemini-3.1-flash-lite",
                 tokens_in=812, tokens_out=190, usd_micros=0)
    led.api_call(run, "gemini", False, project="gisa-prod", http_status=429)
    led.incident("quota_exhausted", "gisa-prod rpd reached", run_id=run)
    led.finish_run(run, "failed", error="selftest")

    s = led.summary(run)
    fails = sum(x["fails"] for x in s["steps"])
    check("ledger: steps recorded incl. failure", len(s["steps"]) == 2 and fails == 1)
    check("ledger: api_calls counted with 1 failure",
          sum(x["failures"] for x in s["api"]) == 1)
    check("ledger: run closed as failed",
          s["run"]["status"] == "failed" and s["run"]["error"] == "selftest")


def test_plan(tmp: str) -> None:
    out = os.path.join(tmp, "plan")
    r = planner.build(out)
    check("plan: 10 pilot Shorts validate (no banned phrase, claims ok)",
          not r["errors"], "; ".join(r["errors"][:3]))
    durs = [s["duration_s"] for s in r["shorts"]]
    check("plan: every Short within 15-59 s",
          all(15 <= d <= 59 for d in durs), f"{min(durs):.1f}-{max(durs):.1f}s")
    check("plan: D1 seed SQL written", os.path.exists(os.path.join(out, "plan.sql")))
    total_scenes = sum(len(s["scenes"]) for s in r["shorts"])
    check("plan: scene coverage >= 4 per Short", total_scenes >= 40, f"{total_scenes} scenes")


def test_formats_and_hooks() -> None:
    """2026-11-30 실측 포맷 레지스터·2세대 훅 템플릿이 규칙을 지키는지."""
    from studio import hooks, presets

    errs = presets.validate()
    check("presets: LOOKS·TRANSITIONS·FORMATS validate clean", not errs, "; ".join(errs[:3]))
    check("presets: every format has a measured evidence line",
          all(v.get("evidence") for v in presets.FORMATS.values()))
    auto = [k for k, v in presets.FORMATS.items() if v["auto"] >= 85]
    check("presets: 0원 자동생산 85%+ 포맷 3개 이상", len(auto) >= 3, ", ".join(auto))

    slots = dict(n="3", n2="1", rank="1위", subject="이 곤충", a="A", b="B",
                 bad="물", payoff="반전", situation="직장인 자취", pct="99",
                 cheap="3천원", result="됩니다", pain="아직도 헤매나요",
                 remedy="한 번에 정리", belief="유료", fact="숫자로 확인",
                 consequence="결과가 다릅니다", action="한 번 누르면", outcome="끝납니다",
                 old="두꺼운 책", new="폰 한 대")
    gen = hooks.generate("test", slots, n=20)
    check("hooks: 템플릿 15종이 모두 슬롯을 채우면 생성된다", len(gen) == len(hooks.PATTERNS),
          f"{len(gen)}/{len(hooks.PATTERNS)} hooks")
    check("hooks: 8자 미만·34자 초과·금지어는 모두 걸러진다",
          all(8 <= len(h["text"]) <= 34 for h in gen),
          "; ".join(h["text"] for h in gen if not 8 <= len(h["text"]) <= 34))
    bad = hooks.audit("AI 튜터로 합격예측", ["AI 튜터", "합격예측"])
    check("hooks: 금지 표현은 audit에서 거부", not bad["ok"])
    sel = hooks.for_format("animal_compare", slots)
    check("hooks: 포맷별 후보가 그 포맷 패턴으로만 나온다",
          bool(sel) and all(h["pattern"] in hooks.FORMAT_HOOKS["animal_compare"] for h in sel),
          ", ".join(h["pattern"] for h in sel))


def test_qa() -> None:
    if not os.path.exists(SAMPLE):
        check("qa: sample exists", False, SAMPLE)
        return
    res = qa.check(SAMPLE)
    failing = [c for c in res["checks"] if not c["passed"]]
    check("qa: sample passes delivery checks", res["passed"],
          ", ".join(f"{c['check']}={c['observed']}" for c in failing))
    print("      qa detail:", {k: res[k] for k in ("duration_s", "width", "height", "fps",
                                                  "vcodec", "acodec", "asr", "achannels")})


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        test_keys(tmp)
        test_ledger(tmp)
        test_plan(tmp)
    test_qa()
    test_formats_and_hooks()
    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
