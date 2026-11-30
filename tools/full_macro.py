#!/usr/bin/env python3
"""원샷 무인 매크로 — 상품 → 대본 → 단축링크 → 발행 → J-Hub → 검수 → 푸시.

`autopilot_pipeline.py` 의 6단계를 **한 명령**으로 돌리고, 그 앞뒤에 크롤링·세션 점검·
커밋·푸시를 붙인다. 밤에 사람 없이 도는 것이 목적이므로:

- 모르는 값을 만들지 않는다: 렌더가 없으면 발행하지 않고 계획만 남긴다.
- 실패를 성공으로 덮지 않는다: 막힌 단계는 `mode=semi|blocked` 로 남고 종료코드 1.
- 되돌릴 수 없는 것은 기본으로 막는다: 인스타 checkpoint 채널은 skip + human_tasks,
  실제 게시는 `--publish-mode live` 를 사람이 명시했을 때만.

    python3 tools/full_macro.py --dry                       # 전체 계획(외부 전송 0)
    python3 tools/full_macro.py --limit 3 --publish-mode dry   # 기본: 계획 + 링크 반영
    python3 tools/full_macro.py --limit 3 --publish-mode draft  # 임시저장까지(세션 필요)
    python3 tools/full_macro.py --limit 3 --publish-mode live   # 실제 게시(사람 명시)
    python3 tools/full_macro.py --crawl --push                  # 크롤링 + 커밋·푸시
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import autopilot_pipeline as A  # noqa: E402
from publish import human_tasks, links_sync, sessions  # noqa: E402
from publish.channels import NAMES as CHANNEL_NAMES, build  # noqa: E402
from publish.policy import checkpoint  # noqa: E402
from studio import tiers  # noqa: E402

STATE = Path(os.environ.get("FULL_MACRO_STATE") or (REPO / "state" / "full_macro"))


def readiness() -> dict:
    stub = type("J", (), {"video": "", "caption": "", "caption_by_channel": {},
                          "go_slug": "", "channels": [], "tistory_blog": "", "extra": {}})()
    channels = []
    for name in CHANNEL_NAMES:
        channel = build(name)
        outcome, why = channel.preflight(stub)
        channels.append(dict(channel=name, state=getattr(outcome, "value", str(outcome)),
                             label=channel.label, why=why, checkpoint=bool(checkpoint(name))))
    render_dirs = [str(p) for p in A.RENDER_DIRS if p.exists()]
    return dict(engine_tiers=tiers.status(),
                channels=channels,
                sessions=[sessions.inspect(ch) for ch in sessions.SESSION_ENV],
                links=dict(api=bool(os.environ.get("DASH_URL") and os.environ.get("DASH_PIN")),
                           snapshot=str(links_sync.SNAPSHOT),
                           snapshot_exists=links_sync.SNAPSHOT.exists()),
                products=str(A.DEFAULT_PRODUCTS), products_exists=A.DEFAULT_PRODUCTS.exists(),
                render_dirs=render_dirs,
                human_tasks=human_tasks.summary(limit=10))


def _git_publish(rid: str, message: str) -> str:
    """shorts-studio 런타임 상태 파일만 커밋·푸시한다(코드 변경은 사람이 검토 후)."""
    paths = ["docs/autopilot_status.json"]
    try:
        subprocess.run(["git", "add", *paths], cwd=REPO, check=True,
                       capture_output=True, text=True, timeout=120)
        if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=REPO).returncode == 0:
            return "shorts-studio: 커밋할 변경 없음"
        subprocess.run(["git", "commit", "-m", message], cwd=REPO, check=True,
                       capture_output=True, text=True, timeout=120)
        subprocess.run(["git", "push", "origin", "HEAD"], cwd=REPO, check=True,
                       capture_output=True, text=True, timeout=300)
        return f"shorts-studio: 커밋·푸시 완료({rid})"
    except subprocess.CalledProcessError as exc:
        return f"shorts-studio: git 실패 {(exc.stderr or str(exc))[:160]}"


def _ns(args) -> Namespace:
    return Namespace(
        products=str(A.DEFAULT_PRODUCTS), limit=args.limit, dry=args.dry,
        crawl=args.crawl, web=True, votes=0, no_review=args.no_review,
        push=(args.push and not args.dry), ultra=args.ultra, no_ultra=False,
        pause_for_web=False, finalize="", json=True,
        render=args.render,
        publish_mode=args.publish_mode, publish_channels=args.publish_channels or None,
        render_dir=args.render_dir or None, headed=args.headed,
        allow_checkpoint=args.allow_checkpoint, _products_count=0,
    )


def run(args) -> dict:
    STATE.mkdir(parents=True, exist_ok=True)
    pre = readiness()
    if not pre["products_exists"]:
        return dict(ok=False, error=f"상품 DB 없음: {pre['products']}", preflight=pre)
    ns = _ns(args)
    status = A.run(ns)
    out = dict(ok=bool(status.get("ok")), run_id=status.get("run_id"), dry=args.dry,
               publish_mode=args.publish_mode, engine_tiers=status.get("engine_tiers") or tiers.status(),
               preflight=pre, status=status)
    if args.push and not args.dry:
        out["shorts_push"] = _git_publish(
            status.get("run_id", ""), f"chore(macro): 무인 매크로 상태 동기화 {status.get('run_id', '')}")
        out["gisablog_push"] = status.get("push", "")
    out["human_tasks"] = human_tasks.summary(limit=20)
    out["links"] = next((s.get("applied") for s in status.get("stages", [])
                         if s.get("stage") == "links"), {})
    out["published"] = next((s.get("results") for s in status.get("stages", [])
                             if s.get("stage") == "publish"), [])
    (STATE / "last.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="full_macro", description="무인 원샷 매크로")
    ap.add_argument("--limit", type=int, default=3)
    ap.add_argument("--dry", action="store_true", help="파일 기록·외부 전송 없이 계획만")
    ap.add_argument("--crawl", action="store_true", help="크롤러 키가 있으면 상품 DB 갱신")
    ap.add_argument("--render", action="store_true",
                    help="원고를 세로 영상으로 렌더(--publish-mode draft/live 와 함께 쓰면 원샷 완성)")
    ap.add_argument("--publish-mode", choices=["dry", "draft", "live"], default="dry")
    ap.add_argument("--publish-channels", action="append", default=None)
    ap.add_argument("--render-dir", action="append", default=None)
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--allow-checkpoint", action="store_true")
    ap.add_argument("--no-review", action="store_true")
    ap.add_argument("--ultra", action="store_true", help="Claude Ultra 최종 검증까지")
    ap.add_argument("--push", action="store_true", help="J-Hub·상태 파일 커밋·푸시")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    result = run(args)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(f"무인 매크로 {result.get('run_id') or '-'} · "
              f"{'통과' if result.get('ok') else '일부 막힘'} (publish={args.publish_mode})")
        for stage in (result.get("status", {}).get("stages") or []):
            print(f"  {stage['stage']:9s} {stage['label']:4s} {'O' if stage['ok'] else 'X'}  "
                  f"{stage['detail'][:150]}")
        t = result.get("engine_tiers") or {}
        print(f"  엔진: 기본 {t.get('primary', {}).get('label')} "
              f"{'설정' if t.get('primary', {}).get('configured') else '미설정'} · "
              f"검증 {t.get('verify', {}).get('label')} {len(t.get('verify', {}).get('ready') or [])} · "
              f"대량 {t.get('bulk', {}).get('label')} {len(t.get('bulk', {}).get('ready') or [])}")
        tasks = result.get("human_tasks", {}).get("open", 0)
        print(f"  → 사람이 할 일 {tasks}건 · 링크 {result.get('links', {}).get('method', '-')}")
        if result.get("shorts_push"):
            print("  →", result.get("shorts_push"))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
