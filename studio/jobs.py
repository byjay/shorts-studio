"""The GitHub Actions render job: pick approved episodes, render, upload, report.

One command does a whole batch, which keeps the workflow file small and makes
the same logic runnable on a laptop:

    python3 -m studio.jobs run --manual gisa-01-commute,gisa-03-cbt
    STUDIO_API=https://shorts.example.workers.dev ADMIN_TOKEN=… \
        python3 -m studio.jobs run --limit 2

Source of episodes, in order:
  1. `--manual`  comma-separated ids from `workflow_dispatch` (still checked
     against the approval gate unless `--skip-approval`).
  2. `--api`     GET /api/episodes?status=approved  (the Worker; production path).
  3. `--from-plan` `pilot/plan.json` in pilot order (offline smoke / first run).

Every episode ends with one JSON summary in `state/runs/<batch>/`, and, when an
API is configured, a POST to /api/jobs/report so the dashboard sees the result.
Exit code is non-zero if any episode failed QA — the Actions job then shows a
red run, and the Worker raises an incident.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from studio import pipeline  # noqa: E402

STATE = os.path.join(HERE, "state")


# --------------------------------------------------------------------- worker
def _api(method: str, url: str, token: str, payload: dict | None = None,
         timeout: int = 60) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(body)
        except ValueError:
            return e.code, {"error": "http_error", "body": body[:400]}
    except urllib.error.URLError as e:
        return 0, {"error": "network", "detail": str(e)}


def report(result: dict, api: str, token: str) -> dict:
    """POST one render result to the Worker (best effort, never raises)."""
    url = api.rstrip("/") + "/api/jobs/report"
    payload = {
        "run_id": result.get("run_id"),
        "short_id": result["short_id"],
        "status": "rendered" if result.get("passed") else "failed",
        "duration_s": result.get("duration_s"),
        "size_bytes": result.get("size_bytes"),
        "r2_key": result.get("r2_key"),
        "fingerprint": result.get("fingerprint"),
        "checks": result.get("checks", []),
    }
    try:
        code, body = _api("POST", url, token, payload)
        return {"http": code, "body": body}
    except Exception as exc:  # noqa: BLE001 - reporting must not kill a render
        return {"http": 0, "error": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------- select
def select(args) -> tuple[list[dict], list[str]]:
    episodes: list[dict] = []

    if args.manual:
        ids = [x.strip() for x in args.manual.split(",") if x.strip()]
        if args.api and args.token:
            for short_id in ids:
                code, body = _api("GET", f"{args.api.rstrip('/')}/api/episodes/{short_id}",
                                  args.token)
                if code != 200:
                    return [], [f"{short_id}: fetch failed ({code}) {body.get('error', '')}"]
                short = body.get("episode") or {}
                if (short.get("status") != "approved") and not args.skip_approval:
                    return [], [f"{short_id}: not approved (status={short.get('status')})"]
                episodes.append(short)
            return episodes, []
        # no API: fall back to the plan, but keep the approval gate meaningful
        plan = _plan()
        for short_id in ids:
            hit = next((s for s in plan if s["id"] == short_id), None)
            if hit is None:
                return [], [f"{short_id}: not in pilot/plan.json"]
            episodes.append(hit)
        return episodes, []

    if args.api and args.token:
        code, body = _api("GET", f"{args.api.rstrip('/')}/api/episodes"
                                  f"?status=approved&limit={args.limit}", args.token)
        if code != 200:
            return [], [f"api: {code} {body.get('error', '')}"]
        return (body.get("episodes") or [])[: args.limit], []

    if args.from_plan:
        # 2026-12-01: 무인 생산 우선 — 사진이 있는 상품이 있으면 상품 편을 먼저 고른다.
        # (기존 pilot/plan.json 은 샘플·스모크용이라 매일 같은 데모만 나왔다.)
        source = os.environ.get("SHORTS_SOURCE", "factory").lower()
        if source != "pilot":
            picked = _factory_picks(args.limit)
            if picked:
                return picked, []
        picked = []
        for short in _plan():
            picked.append(short)
            if len(picked) >= args.limit:
                break
        return picked, []

    return [], ["nothing selected: pass --manual, --from-plan, or --api with --token"]


def _factory_picks(limit: int) -> list[dict]:
    """상품 DB + 사진 창고에서 이번에 렌더할 편을 고른다(factory_auto --dry 와 같은 규칙).

    사진이 없는 상품은 빠진다(검은 화면 금지). 후보가 0건이면 빈 목록 — 호출자가 pilot 플랜으로 간다.
    """
    out = _run([sys.executable, os.path.join(HERE, "tools", "factory_auto.py"),
                "--dry", "--limit", str(max(1, limit)), "--json"], timeout=180)
    if not out:
        return []
    rows = []
    for item in out.get("items") or []:
        if not item.get("photo_ready"):
            continue
        rows.append(dict(id=f"factory-{item.get('id')}", product_id=str(item.get("id")),
                         title=item.get("name") or "", name=item.get("name") or "",
                         topic=item.get("category") or "", factory=True))
    return rows[:limit]


def _run(cmd: list[str], timeout: int = 2400) -> dict | None:
    """하위 도구를 JSON 모드로 실행하고 마지막 JSON 객체를 돌려준다(실패는 None)."""
    env = dict(os.environ, FACTORY_STATE_DIR=os.environ.get("FACTORY_STATE_DIR")
               or os.path.join(STATE, "factory"))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env,
                              cwd=HERE)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"factory: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None
    text = proc.stdout or ""
    tail = "\n".join([*(proc.stderr or "").strip().splitlines()[-12:]])
    if tail:
        print("factory(stderr): " + tail.replace("\n", " | ")[:1200], file=sys.stderr, flush=True)
    if proc.returncode != 0:
        print(f"factory: rc={proc.returncode}", file=sys.stderr)
    start = text.find("{")
    if start < 0:
        print(f"factory: 출력에 JSON 이 없다 rc={proc.returncode} {(proc.stderr or '')[-300:]}",
              file=sys.stderr)
        return None
    try:
        return json.loads(text[start:])
    except ValueError:
        print(f"factory: JSON 해석 실패 rc={proc.returncode} {(proc.stderr or '')[-300:]}",
              file=sys.stderr)
        return None


def _plan() -> list[dict]:
    with open(os.path.join(HERE, "pilot", "plan.json"), encoding="utf-8") as f:
        return json.load(f)["shorts"]


# ----------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m studio.jobs")
    ap.add_argument("command", choices=["run", "select"], nargs="?", default="run")
    ap.add_argument("--api", default=os.environ.get("STUDIO_API", ""))
    ap.add_argument("--token", default=os.environ.get("ADMIN_TOKEN", ""))
    ap.add_argument("--manual", default="", help="comma separated episode ids")
    ap.add_argument("--from-plan", action="store_true")
    ap.add_argument("--skip-approval", action="store_true")
    ap.add_argument("--limit", type=int, default=2)
    ap.add_argument("--upload-r2", action="store_true")
    args = ap.parse_args(argv)

    episodes, errors = select(args)
    if args.command == "select":
        print(json.dumps({"episodes": [e["id"] for e in episodes], "errors": errors}))
        return 0 if episodes else 2
    if errors:
        for e in errors:
            print(f"select: {e}", file=sys.stderr)
        return 2

    batch = f"batch-{time.strftime('%Y%m%d-%H%M%S')}"
    out_root = os.path.join(STATE, "runs", batch)
    os.makedirs(out_root, exist_ok=True)

    failures = 0
    factory_eps = [e for e in episodes if e.get("factory")]
    if factory_eps:
        ids = ",".join(e["product_id"] for e in factory_eps)
        payload = _run([sys.executable, os.path.join(HERE, "tools", "factory_auto.py"),
                        "--limit", str(len(factory_eps)), "--ids", ids,
                        "--publish-mode", "none", "--json"]) or {}
        done = {str((r.get("product_id") or r.get("id"))) for r in payload.get("items") or []}
        by_pid = {str(e["product_id"]): e["id"] for e in factory_eps}
        for e in factory_eps:
            short_id = e["id"]
            rows = [r for r in payload.get("items") or [] if str(r.get("product_id")) == e["product_id"]]
            if rows:
                r = rows[0]
                result = dict(short_id=short_id, passed=bool(r.get("qa")), out=r.get("video"),
                              duration_s=None, r2_key=(r.get("storage") or {}).get("key"),
                              photo=r.get("photo"), script=r.get("script"), voice=r.get("voice"),
                              error=r.get("error") or "", seconds=r.get("seconds"),
                              publish=r.get("publish") or {})
            else:
                # 왜 안 나왔는지 로그에 그대로 남긴다(추정 금지).
                brief = {k: payload.get(k) for k in ("ok", "run_id", "planned", "rendered",
                                                     "partial", "pending", "skipped_photo")}
                result = dict(short_id=short_id, passed=False,
                              error=("factory: 이 편이 결과에 없다 — "
                                     + json.dumps(brief, ensure_ascii=False)[:600]))
                print(result["error"], file=sys.stderr)
            if not result.get("passed"):
                failures += 1
            if args.api and args.token:
                result["reported"] = report({**result, "status": "passed" if result.get("passed") else "failed"},
                                            args.api, args.token)
            with open(os.path.join(out_root, f"{short_id}.json"), "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            print(json.dumps({"short_id": short_id, "passed": result.get("passed"),
                              "out": result.get("out"), "r2_key": result.get("r2_key")},
                             ensure_ascii=False))
        skipped = payload.get("skipped_photo") or []
        if skipped:
            print(json.dumps({"factory_skipped_photo": skipped[:8]}, ensure_ascii=False))
        episodes = [e for e in episodes if not e.get("factory")]
    for short in episodes:
        short_id = short["id"]
        try:
            result = pipeline.render_episode(short, os.path.join(pipeline.OUT, short_id))
            if args.upload_r2:
                from studio import r2
                key = r2.upload_video(result["out"], short_id, result.get("fingerprint"))
                if key:
                    result["r2_key"] = key
            if args.api and args.token:
                result["reported"] = report(result, args.api, args.token)
            if not result.get("passed"):
                failures += 1
        except Exception as exc:  # noqa: BLE001 - one bad episode must not stop the batch
            failures += 1
            result = {"short_id": short_id, "passed": False,
                      "error": f"{type(exc).__name__}: {exc}", "checks": []}
            if args.api and args.token:
                result["reported"] = report({**result, "status": "failed"}, args.api, args.token)
            print(f"render: {short_id} failed: {result['error']}", file=sys.stderr)
        with open(os.path.join(out_root, f"{short_id}.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(json.dumps({"short_id": short_id, "passed": result.get("passed"),
                          "out": result.get("out"), "r2_key": result.get("r2_key")},
                         ensure_ascii=False))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
