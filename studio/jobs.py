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
  3. `--from-plan` 상품 공장(`tools/factory_auto.py`)이 고른 상품 편. 후보가 없으면
     `SHORTS_SOURCE=pilot` 일 때만 `pilot/plan.json` 데모를 쓴다 — 무인 라인이
     매일 같은 데모를 '생산'으로 올리지 않게.

Every episode ends with one JSON summary in `state/runs/<batch>/`, and, when an
API is configured, a POST to /api/jobs/report so the dashboard sees the result.
Exit code: 0 all good (보류 포함), 1 품질 실패, 2 하네스 오류(선택 실패·계약 불일치).

2026-12-01 수리 (render-shorts 6cdd948 실패):
  공장(`factory_auto`)의 `items[]` 에 `product_id` 가 없었고, 이 파일은 그 키로만
  편을 찾았다. 렌더·QA 는 2편 모두 성공했는데(ok=true, rendered=2) 결과를 못 찾아
  전부 '결과에 없다'로 실패 처리되고 exit 1 — 워크플로가 빨간불이 됐다. 다시는 같은
  이유로 죽지 않도록 여기서 세 가지를 지킨다:
    1. 신원은 product_id/slug/id/short_id 중 **어느 것으로 와도** 찾는다.
    2. 계약(`ITEMS_SCHEMA`)을 `studio/selftest.py`·`tests/test_jobs.py` 가 매 실행 검사한다.
    3. 산출물은 `out/<short_id>/` 로 복사해 아티팩트 업로드에 반드시 걸리게 하고,
       QA 실패 영상도 남긴다(고칠 수 없는 실패는 없다).
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from studio import pipeline  # noqa: E402

STATE = os.path.join(HERE, "state")
FACTORY_TOOL = os.path.join(HERE, "tools", "factory_auto.py")

#: 공장 출력 계약. tools/factory_auto.py 의 ITEMS_SCHEMA 와 같아야 하고,
#: selftest 가 두 값을 직접 비교한다(문서가 아니라 코드로 강제).
FACTORY_SCHEMA = "factory_result@2"
#: items[] 한 건에서 이 소비자가 필요로 하는 키.
ITEM_KEYS = ("product_id", "slug", "short_id", "qa", "video", "error")
#: 신원을 찾을 때 보는 키들 — 어느 하나만 와도 같은 편으로 본다.
ID_KEYS = ("product_id", "slug", "id", "short_id")

#: 한 실행이 쓸 수 있는 전체 시간(초). 워크플로 timeout(45분)보다 짧게 잡아
#: 러너가 중간에 죽어 산출물을 통째로 잃는 일이 없게 한다. 남은 시간은 공장의
#: FACTORY_TIME_BUDGET 으로 넘겨 '체크포인트 저장하고 다음 실행으로' 넘긴다.
JOBS_TIME_BUDGET = float(os.environ.get("JOBS_TIME_BUDGET") or 2100.0)
#: 재시도에 쓸 최소 잔여 시간(초). 이보다 적으면 재시도하지 않고 사실대로 보고한다.
RETRY_MIN_BUDGET = float(os.environ.get("JOBS_RETRY_MIN_BUDGET") or 600.0)
#: 일시적 오류로 보이는 표시 — 이것만 1회 재시도한다.
TRANSIENT = ("timeout", "timed out", "network", "connection", "urlerror", "edge",
             "tts", "download_failed", "temporarily", "502", "503", "504", "reset")


def _say(msg: str) -> None:
    """진행 상황을 로그에 즉시 남긴다(Actions 로그가 실행 중에 읽히게)."""
    print(f"[jobs {time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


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
        source = os.environ.get("SHORTS_SOURCE", "factory").lower()
        if source != "pilot":
            picked = _factory_picks(args.limit)
            if picked:
                return picked, []
            # 후보 0건: 데모를 '생산'으로 올리지 않는다. 파일럿은 명시했을 때만.
            return [], ["factory: 사진 있는 상품 후보가 0건 — 이번 실행은 건너뜁니다 "
                        "(SHORTS_SOURCE=pilot 이면 데모로 렌더)"]
        picked = []
        for short in _plan():
            picked.append(short)
            if len(picked) >= args.limit:
                break
        return picked, []

    return [], ["nothing selected: pass --manual, --from-plan, or --api with --token"]


def _factory_picks(limit: int) -> list[dict]:
    """상품 DB + 사진 창고에서 이번에 렌더할 편을 고른다(factory_auto --dry 와 같은 규칙).

    사진이 없는 상품은 빠진다(검은 화면 금지). 후보가 0건이면 빈 목록.
    """
    payload, diag = _run([sys.executable, FACTORY_TOOL, "--dry", "--limit",
                          str(max(1, limit)), "--json"], timeout=300)
    if not payload:
        _say(f"후보 조회 실패: {diag.get('error') or diag.get('stderr_tail') or diag.get('rc')}")
        return []
    rows = []
    for item in payload.get("items") or []:
        if not item.get("photo_ready"):
            continue
        pid = str(item.get("product_id") or item.get("id") or "")
        if not pid:
            continue
        rows.append(dict(id=f"factory-{pid}", product_id=pid,
                         title=item.get("name") or "", name=item.get("name") or "",
                         topic=item.get("category") or "", factory=True))
    return rows[:limit]


# ------------------------------------------------------------------ subprocess
def _factory_state_dir() -> str:
    """공장 상태 폴더 — 워크플로 아티팩트(`state/runs/**`) 안에 둔다.

    예전 기본값(`state/factory`)은 업로드 경로 밖이라, 러너가 사라지면 렌더된
    mp4·창고 사본·체크포인트가 함께 사라졌다. state/runs 아래로 옮기면 워크플로
    YAML 을 고치지 않고도 영상이 14일 보관된다(검수 가능).
    """
    return os.environ.get("FACTORY_STATE_DIR") or os.path.join(STATE, "runs", "factory")


def _run(cmd: list[str], timeout: float = 2400, stream: bool = True,
         env_extra: dict | None = None) -> tuple[dict | None, dict]:
    """하위 도구를 JSON 모드로 실행한다 — stderr 는 실행 중에 그대로 흘린다.

    반환: (마지막 JSON 객체 또는 None, 진단 정보 dict).
    타임아웃은 실제로 프로세스를 죽인다(예전에는 subprocess.run timeout 에 맡겼고,
    그 전에는 출력이 끝까지 버퍼에 갇혀 27분 동안 로그가 비어 있었다).
    """
    env = dict(os.environ)
    env.setdefault("FACTORY_STATE_DIR", _factory_state_dir())
    if env_extra:
        env.update({k: str(v) for k, v in env_extra.items()})
    started = time.time()
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, bufsize=1, env=env, cwd=HERE)
    except OSError as exc:
        return None, {"rc": None, "error": f"{type(exc).__name__}: {exc}", "secs": 0.0,
                      "cmd": cmd}
    out_chunks: list[str] = []
    tail: collections.deque[str] = collections.deque(maxlen=40)

    def pump_out() -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                out_chunks.append(line)
        except Exception:  # noqa: BLE001 - 파이프가 닫혀도 수집된 것은 쓴다
            pass

    def pump_err() -> None:
        try:
            for line in proc.stderr:  # type: ignore[union-attr]
                line = line.rstrip()
                if not line:
                    continue
                tail.append(line)
                if stream:
                    print(f"   {line}", file=sys.stderr, flush=True)
        except Exception:  # noqa: BLE001
            pass

    threads = [threading.Thread(target=pump_out, daemon=True),
               threading.Thread(target=pump_err, daemon=True)]
    for t in threads:
        t.start()
    timed_out = False
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        try:
            rc = proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            rc = -9
    for t in threads:
        t.join(timeout=5)
    secs = round(time.time() - started, 1)
    text = "".join(out_chunks)
    diag = {"rc": rc, "timed_out": timed_out, "secs": secs, "cmd": cmd,
            "stderr_tail": " | ".join(list(tail)[-8:])[:1200]}
    if timed_out:
        diag["error"] = f"timeout after {int(timeout)}s"
        _say(f"하위 작업 시간 초과({int(timeout)}s)로 중단: {' '.join(cmd[-6:])}")
        return None, diag
    start = text.find("{")
    if start < 0:
        diag["error"] = f"출력에 JSON 없음 rc={rc} {diag['stderr_tail'][-300:]}"
        _say(f"하위 작업이 JSON 을 내지 않았다 rc={rc}")
        return None, diag
    try:
        return json.loads(text[start:]), diag
    except ValueError:
        diag["error"] = f"JSON 해석 실패 rc={rc} {diag['stderr_tail'][-300:]}"
        _say(f"하위 작업 JSON 해석 실패 rc={rc}")
        return None, diag


# ------------------------------------------------------- factory result contract
def _identities(row: dict) -> set[str]:
    """한 편을 가리킬 수 있는 모든 표기 — product_id/slug/id/short_id + 안에 든 상품ID.

    표기가 통째로 같은 경우(factory-123 ≡ 123)와, 슬러그 안에 상품ID 가 박혀 있는
    경우(`cp-7232503577-블랙`)를 모두 잡는다. 숫자 다섯 자리 이상만 토큰으로 보므로
    엉뚱한 조각이 다른 상품과 겹치지 않는다(2026-12-01 재발 방지선).
    """
    out: set[str] = set()
    for key in ID_KEYS:
        raw = row.get(key)
        if raw in (None, ""):
            continue
        val = str(raw).strip()
        if not val:
            continue
        out.add(val)
        if val.startswith("factory-"):
            out.add(val.split("-", 1)[1])
        if val.startswith("factory_"):
            out.add(val.split("_", 1)[1])
        out.update(re.findall(r"\d{5,}", val))
    return out


def match_item(episode: dict, items: list[dict]) -> dict | None:
    """선택한 편을 공장 결과에서 찾는다. 같은 편이 여러 건이면 마지막(=최근) 것을 쓴다."""
    want = _identities(episode)
    hit = None
    for item in items:
        if want & _identities(item):
            hit = item
    return hit


def _missing_note(episode: dict, payload: dict | None, diag: dict | None) -> str:
    """왜 이 편이 결과에 없는지 — 추정이 아니라 공장이 낸 값과 stderr 로 적는다."""
    payload = payload or {}
    diag = diag or {}
    items = payload.get("items") or []
    shown = ", ".join(str(i.get("short_id") or i.get("product_id") or i.get("slug")
                           or i.get("id") or "?")
                      for i in items[:8]) or "없음"
    brief = {k: payload.get(k) for k in ("ok", "schema", "run_id", "planned", "rendered",
                                         "partial", "pending", "skipped_photo")}
    note = (f"factory: 이 편이 결과에 없다 (찾은 표기 {sorted(_identities(episode))}) — "
            f"공장 요약 {json.dumps(brief, ensure_ascii=False)[:400]} · items {len(items)}건 [{shown}]")
    if payload.get("schema") and payload.get("schema") != FACTORY_SCHEMA:
        note += f" · 계약 불일치: 공장 schema={payload.get('schema')} ≠ 소비자 {FACTORY_SCHEMA}"
    err = diag.get("error") or ""
    if err:
        note += f" · 하위 오류: {err[:300]}"
    pending = [p for p in (payload.get("pending") or [])
               if str(p.get("product_id")) in _identities(episode)]
    if pending:
        note += f" · 시간 예산으로 보류(stage={pending[0].get('stage')}) — 다음 실행이 이어감"
    return note


def _srt_span(srt: str) -> dict:
    """자막 파일의 첫 시작·끝 시각 — 영상 길이와 맞는지 재기 위해(음성/자막 싱글 체크)."""
    if not srt or not os.path.exists(srt):
        return {}
    spans: list[tuple[float, float]] = []
    stamp = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
    try:
        with open(srt, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = stamp.search(line)
                if not m:
                    continue
                a = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4)) / 1000
                b = int(m.group(5)) * 3600 + int(m.group(6)) * 60 + int(m.group(7)) + int(m.group(8)) / 1000
                spans.append((a, b))
    except OSError:
        return {}
    if not spans:
        return {}
    return {"cues": len(spans), "first_start_s": round(spans[0][0], 2),
            "last_end_s": round(spans[-1][1], 2)}


def quality_card(result: dict) -> dict:
    """이 편이 무엇으로 만들어졌고 어디가 미달인지 — 사실값만 적는다(추정 금지)."""
    checks = result.get("checks") or []
    failing = [f"{c.get('check')}={c.get('observed')}" for c in checks if not c.get("passed")]
    card = {"photo": result.get("photo") or "", "voice": result.get("voice") or "",
            "script": result.get("script") or "",
            "duration_s": result.get("duration_s"), "size_mb": round((result.get("size_bytes") or 0) / 1e6, 2),
            "checks_total": len(checks), "checks_failed": failing}
    span = _srt_span(result.get("srt") or "")
    if span:
        card["subtitles"] = span
        if result.get("duration_s"):
            card["sync_delta_s"] = round(abs(span["last_end_s"] - float(result["duration_s"])), 2)
    return card


def _prune_ci_duplicates(result: dict, keep: dict) -> dict:
    """CI 러너에서는 한 편에 한 벌만 남긴다 — 아티팩트 크기 한도(2026-12-01: HTTP 413).

    out/<short_id>/ 로 복사한 뒤 원본 mp4·구간 파일·창고 사본을 지운다. 정보 손실은
    없다(같은 영상이다). 2편 배치가 구간·창고·원본까지 다 남겨 400MB 를 넘겨,
    `gh run download` 조차 안 되는 상태를 실측으로 확인했다.
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return {"pruned": []}
    keep_abs = {os.path.abspath(p) for p in keep.values() if p}
    src = result.get("video") or ""
    cands = [src] if src else []
    if src:
        cands += glob.glob(os.path.join(os.path.dirname(src), "seg_*.mp4"))
    wh = (result.get("storage") or {}).get("key") or ""
    if wh.lower().endswith(".mp4"):
        cands.append(wh)
    pruned = []
    for path in cands:
        if not path or not os.path.exists(path):
            continue
        if os.path.abspath(path) in keep_abs:
            continue
        try:
            os.remove(path)
            pruned.append(os.path.basename(path))
        except OSError:
            pass
    return {"pruned": pruned}


def collect_artifacts(result: dict, short_id: str) -> dict:
    """렌더 산출물을 `out/<short_id>/` 로 모은다 — 아티팩트 업로드가 이 경로를 집는다.

    워크플로 YAML(`out/**/*.mp4`)을 고치지 않고도 영상이 남게 하는 방법이고,
    QA 실패 영상도 같이 남겨 '무엇이 잘못됐는지' 눈으로 볼 수 있게 한다.
    """
    dst_dir = os.path.join(pipeline.OUT, short_id)
    out: dict = {}
    for key, ext in (("video", ".mp4"), ("srt", ".srt")):
        src = result.get(key) or ""
        if not src or not os.path.exists(src):
            continue
        try:
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, f"{short_id}{ext}")
            if os.path.abspath(src) != os.path.abspath(dst):
                shutil.copy2(src, dst)
            out[key] = dst
        except OSError as exc:
            _say(f"산출물 복사 실패 {short_id}{ext}: {type(exc).__name__}: {exc}")
    if out:
        try:
            with open(os.path.join(dst_dir, "quality.json"), "w", encoding="utf-8") as fh:
                json.dump({"short_id": short_id, **quality_card(result)}, fh,
                          ensure_ascii=False, indent=2)
        except OSError:
            pass
        pruned = _prune_ci_duplicates(result, out)
        if pruned.get("pruned"):
            _say(f"중복 사본 정리 {short_id}: {', '.join(pruned['pruned'][:6])}")
    return out


def _factory_result(episode: dict, item: dict | None, payload: dict | None,
                    diag: dict | None) -> dict:
    """공장 items[] 한 건 → 이 배치의 결과 레코드(신원·산출물·품질 카드 포함)."""
    short_id = episode["id"]
    if item is None:
        pending = any(str(p.get("product_id")) in _identities(episode)
                      for p in ((payload or {}).get("pending") or []))
        return dict(short_id=short_id, product_id=episode.get("product_id"),
                    passed=False, status="pending" if pending else "failed",
                    out=None, video="", srt="", r2_key=None, checks=[],
                    error=_missing_note(episode, payload, diag))
    checks = item.get("checks") or []
    result = dict(short_id=short_id, product_id=item.get("product_id") or episode.get("product_id"),
                  slug=item.get("slug") or item.get("id"),
                  passed=bool(item.get("qa")), status="rendered" if item.get("qa") else "failed",
                  video=item.get("video") or "", srt=item.get("srt") or "",
                  duration_s=item.get("duration_s"), size_bytes=item.get("size_bytes") or 0,
                  r2_key=(item.get("storage") or {}).get("key") if
                  (item.get("storage") or {}).get("store") == "r2" else None,
                  storage=item.get("storage") or {},
                  checks=checks, error=item.get("error") or "",
                  photo=item.get("photo"), voice=item.get("voice"),
                  script=item.get("script"),
                  publish=item.get("publish") or {}, seconds=item.get("seconds"))
    if result["status"] == "rendered" and not result["video"]:
        result.update(passed=False, status="failed",
                      error="factory: QA 통과라는데 mp4 경로가 비었다(계약 위반)")
    return result


def _factory_call(episodes: list[dict], deadline: float | None,
                  extra_env: dict | None = None) -> tuple[dict | None, dict]:
    """공장을 한 번 돌린다 — 남은 시간을 FACTORY_TIME_BUDGET 으로 넘긴다."""
    ids = ",".join(str(e["product_id"]) for e in episodes)
    remaining = (deadline - time.time()) if deadline else None
    env = {"FACTORY_TIME_BUDGET": str(int(max(120, remaining))) if remaining else "0"}
    if extra_env:
        env.update(extra_env)
    cmd = [sys.executable, FACTORY_TOOL, "--limit", str(len(episodes)), "--ids", ids,
           "--publish-mode", "none", "--json"]
    _say(f"공장 호출: {len(episodes)}편 ids={ids} 시간예산={env['FACTORY_TIME_BUDGET']}s")
    timeout = (remaining + 300) if remaining else 2700
    return _run(cmd, timeout=max(300, timeout), env_extra=env)


def _transient(result: dict) -> bool:
    if result.get("passed") or result.get("status") == "pending":
        return False
    err = (result.get("error") or "").lower()
    if err.startswith("factory: 이 편이 결과에 없다"):
        return True               # 렌더 쪽 문제가 아니라 결과 전달 문제 — 다시 물어볼 가치가 있다
    return any(tok in err for tok in TRANSIENT)


def run_factory_batch(episodes: list[dict], args, out_root: str,
                      deadline: float | None) -> tuple[list[dict], int, int]:
    """상품 편들을 공장으로 렌더한다 — 결과 정리·재시도·아티팩트 수집까지.

    반환: (결과 목록, 품질 실패 수, 보류 수)
    """
    payload, diag = _factory_call(episodes, deadline)
    items = (payload or {}).get("items") or []
    results = [_factory_result(e, match_item(e, items), payload, diag) for e in episodes]
    for r in results:
        if payload and payload.get("schema") and payload["schema"] != FACTORY_SCHEMA:
            _say(f"계약 경고: 공장 schema={payload['schema']} (소비자 {FACTORY_SCHEMA}) — 신원 매칭으로 계속")

    # 일시적 실패만 1회 재시도(품질 실패는 재시도해도 같다 — 시간만 쓴다).
    retry = [r for r in results if _transient(r)]
    if retry:
        left = (deadline - time.time()) if deadline else None
        if left is not None and left < RETRY_MIN_BUDGET:
            _say(f"재시도 생략 — 남은 시간 {int(left)}s < {int(RETRY_MIN_BUDGET)}s")
        else:
            ids = {r["short_id"] for r in retry}
            eps = [e for e in episodes if e["id"] in ids]
            _say(f"재시도 1회: {', '.join(sorted(ids))}")
            payload2, diag2 = _factory_call(eps, deadline)
            items2 = (payload2 or {}).get("items") or []
            for i, r in enumerate(results):
                if r["short_id"] not in ids:
                    continue
                fixed = _factory_result(episodes[i], match_item(episodes[i], items2), payload2, diag2)
                results[i] = fixed

    failures = pending = 0
    for result in results:
        short_id = result["short_id"]
        artifacts = collect_artifacts(result, short_id)
        result["out"] = artifacts.get("video")
        result["srt"] = artifacts.get("srt") or result.get("srt") or ""
        result["quality"] = quality_card(result)
        if result.get("passed") and args.upload_r2 and not result.get("r2_key"):
            try:
                from studio import r2

                result["r2_key"] = r2.upload_video(artifacts.get("video") or result.get("video"),
                                                   short_id, None)
            except Exception as exc:  # noqa: BLE001 — 업로드 실패가 배치를 죽이지 않는다
                _say(f"R2 업로드 실패 {short_id}: {type(exc).__name__}")
        if args.api and args.token:
            result["reported"] = report(result, args.api, args.token)
        if result.get("status") == "pending":
            pending += 1
            _say(f"보류 {short_id} — {result.get('error', '')[:200]}")
        elif not result.get("passed"):
            failures += 1
            _say(f"실패 {short_id} — {result.get('error', '')[:300]}")
        else:
            q = result.get("quality") or {}
            _say(f"완료 {short_id} — {result.get('duration_s')}s · "
                 f"{q.get('size_mb')}MB · 자막 {q.get('subtitles', {}).get('cues', 0)}개 · "
                 f"싱크 Δ{q.get('sync_delta_s', '?')}s · 사진 {q.get('photo')} · 목소리 {q.get('voice')}"
                 + (f" · QA 미달 {q['checks_failed']}" if q.get("checks_failed") else ""))
        with open(os.path.join(out_root, f"{short_id}.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(json.dumps({"short_id": short_id, "status": result.get("status"),
                          "passed": result.get("passed"), "out": result.get("out"),
                          "r2_key": result.get("r2_key")}, ensure_ascii=False))
    skipped = (payload or {}).get("skipped_photo") or []
    if skipped:
        print(json.dumps({"factory_skipped_photo": skipped[:8]}, ensure_ascii=False))
    return results, failures, pending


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
        print(json.dumps({"episodes": [e["id"] for e in episodes],
                          "errors": errors}, ensure_ascii=False))
        return 0 if episodes else 2
    if errors:
        for e in errors:
            print(f"select: {e}", file=sys.stderr)
        return 2

    started = time.time()
    deadline = started + JOBS_TIME_BUDGET if JOBS_TIME_BUDGET else None
    batch = f"batch-{time.strftime('%Y%m%d-%H%M%S')}"
    out_root = os.path.join(STATE, "runs", batch)
    os.makedirs(out_root, exist_ok=True)
    _say(f"배치 시작 {batch} · {len(episodes)}편 · 시간예산 {int(JOBS_TIME_BUDGET)}s")

    failures = 0
    pending = 0
    factory_eps = [e for e in episodes if e.get("factory")]
    if factory_eps:
        _, failures, pending = run_factory_batch(factory_eps, args, out_root, deadline)
        episodes = [e for e in episodes if not e.get("factory")]

    for short in episodes:
        short_id = short["id"]
        try:
            result = pipeline.render_episode(short, os.path.join(pipeline.OUT, short_id))
            result["status"] = "rendered" if result.get("passed") else "failed"
            result["quality"] = quality_card(result)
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
            result = {"short_id": short_id, "passed": False, "status": "failed",
                      "error": f"{type(exc).__name__}: {exc}", "checks": []}
            if args.api and args.token:
                result["reported"] = report({**result, "status": "failed"}, args.api, args.token)
            print(f"render: {short_id} failed: {result['error']}", file=sys.stderr)
        with open(os.path.join(out_root, f"{short_id}.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(json.dumps({"short_id": short_id, "passed": result.get("passed"),
                          "out": result.get("out"), "r2_key": result.get("r2_key")},
                         ensure_ascii=False))

    _say(f"배치 끝 {batch} — 실패 {failures} · 보류 {pending} · "
         f"{round(time.time() - started, 1)}s")
    if failures:
        return 1
    if pending:
        print("::warning::시간 예산으로 보류된 편이 있습니다 — 체크포인트가 남아 다음 실행이 이어서 렌더합니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
