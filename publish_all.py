#!/usr/bin/env python3
"""publish_all.py — 브라우저 없이(가능한 채널은) 한 번에 여러 채널로 발행한다.

    # 준비 상태
    python publish_all.py channels

    # 계획만(외부 전송 0)
    python publish_all.py run --manifest work/shorts_v3/batch_week1.json --id v3-clean-drop

    # 네이버 초안 저장(실제 업로드, 등록은 안 함)
    NAVER_SESSION=state/naver.json python publish_all.py run --manifest ... --id ... --mode draft

    # 실제 게시(사람이 명시)
    python publish_all.py run --video out/v.mp4 --caption-file cap.txt --go-slug v3-x --mode live

    # 1회 OAuth
    python publish_all.py auth google --client-id ... --client-secret ...
    python publish_all.py auth google-code --code ...

    # 네이버 저장 세션 확인
    python publish_all.py session check --session state/naver.json

설계: 채널별 성공 판정은 '플랫폼이 준 id' 또는 '화면의 성공 신호'만 인정한다.
둘 다 없으면 UNCONFIRMED다 — 올린 것 같다는 보고를 하지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from publish import CHANNELS, __version__  # noqa: E402
from publish.channels import NAMES, build  # noqa: E402
from publish.gate import check as gate_check  # noqa: E402
from publish.gate import hoist_disclosure  # noqa: E402
from publish.job import load_job  # noqa: E402
from publish.orchestrator import run_channels  # noqa: E402

COMMANDS = ("run", "channels", "auth", "session", "log")


def _print_results(payload: dict) -> None:
    summary = payload["summary"]
    print(f'\n실행 {summary["run_id"]} · mode={summary["mode"]}')
    for row in payload["results"]:
        print(f'  {row["channel"]:12s} {row["outcome"]:17s} {row["outcome_label"]}')
        if row["detail"]:
            print(f'  {"":12s} └ {row["detail"]}')
        if row["url"]:
            print(f'  {"":12s}    {row["url"]}')
        if row["screenshot"]:
            print(f'  {"":12s}    화면: {row["screenshot"]}')
    print(f'\n요약: 게시 {summary["ok"]} · 드라이런 {summary["dry_run"]} · '
          f'설정/세션 필요 {summary["needs_action"]} · 확인 필요 {summary["unconfirmed"]} · '
          f'실패 {summary["failed"]} · 건너뜀 {summary["skipped"]}')
    print(f'원장: {payload["path"]}')


def _cmd_channels() -> int:
    print(f"publish_all {__version__} — 채널 준비 상태")
    for name in NAMES:
        channel = build(name)
        job_stub = type("J", (), {"video": "", "caption": "", "caption_by_channel": {},
                                  "go_slug": "", "channels": []})()
        outcome, why = channel.preflight(job_stub)
        print(f"  {name:12s} {outcome.value:15s} {channel.label}")
        if why:
            print(f"  {'':12s} └ {why}")
    print("\n공식 API 없음: naver_clip · naver_blog — 저장 세션(NAVER_SESSION) + mode=draft 권장")
    return 0


def _cmd_auth(args) -> int:
    from publish import tokens

    if args.provider == "google":
        client_id = args.client_id or os.environ.get("GOOGLE_CLIENT_ID", "")
        if not client_id:
            print("--client-id 또는 GOOGLE_CLIENT_ID 필요", file=sys.stderr)
            return 2
        print("아래 주소를 브라우저에서 열어 승인하고, 나온 코드를 붙여 넣는다:\n")
        print(tokens.google_auth_url(client_id))
        print("\n승인 후: python publish_all.py auth google-code --code <코드>")
        return 0
    if args.provider == "google-code":
        client_id = args.client_id or os.environ.get("GOOGLE_CLIENT_ID", "")
        client_secret = args.client_secret or os.environ.get("GOOGLE_CLIENT_SECRET", "")
        if not (args.code and client_id and client_secret):
            print("--code · --client-id · --client-secret 이 모두 필요", file=sys.stderr)
            return 2
        data = tokens.google_exchange(args.code, client_id, client_secret)
        path = tokens.write_secret(tokens.GOOGLE_TOKEN, {
            "client_id": client_id, "client_secret": client_secret,
            "refresh_token": data["refresh_token"],
            "scope": data.get("scope", tokens.SCOPE),
        })
        print(f"저장: {path} (0600). refresh_token은 다시 보여주지 않는다.")
        print("※ 동의화면이 '테스트' 상태면 refresh token이 7일 뒤 만료된다 → 앱 게시 또는 내부 사용자 유형.")
        return 0
    if args.provider == "threads-refresh":
        from publish import tokens

        data = tokens.threads_refresh()
        print(f"Threads 토큰 갱신 완료 — {data.get('expires_in', '?')}초 유효")
        return 0
    print("provider: google | google-code | threads-refresh", file=sys.stderr)
    return 2


def _cmd_session(args) -> int:
    session = args.session or os.environ.get("NAVER_SESSION", "")
    if not session or not os.path.exists(session):
        print(f"세션 파일이 없다: {session or '(미지정)'}", file=sys.stderr)
        print("네이버 로그인 상태를 Playwright storage_state 로 export 해 경로를 준다.", file=sys.stderr)
        return 2
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("playwright 미설치: pip install playwright && playwright install chromium", file=sys.stderr)
        return 2
    targets = {"blog": "https://blog.naver.com/", "clip": "https://clipcreators.naver.com/web"}
    result = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not args.headed)
        ctx = browser.new_context(storage_state=session, locale="ko-KR",
                                  timezone_id="Asia/Seoul")
        page = ctx.new_page()
        for name, url in targets.items():
            page.goto(url, wait_until="domcontentloaded")
            logged = not any(t in (page.url or "") for t in ("nidlogin", "login.naver.com"))
            result[name] = {"url": page.url, "logged_in": logged}
        ctx.close()
        browser.close()
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if all(v["logged_in"] for v in result.values()) else 1


def _cmd_log(args) -> int:
    from publish import log

    for row in log.records(args.n):
        print(f'{row.get("at")} {row.get("job", "")[:24]:24s} {row.get("channel", ""):12s} '
              f'{row.get("outcome", ""):17s} {row.get("detail", "")[:80]}')
    return 0


def _verify_link(link: str) -> tuple[bool, str]:
    from publish.http import Http

    try:
        resp = Http(timeout=20).request("GET", link)
    except Exception as exc:  # noqa: BLE001
        return False, f"링크 확인 실패: {exc}"
    if 200 <= resp.status < 400:
        return True, f"HTTP {resp.status}"
    return False, f"HTTP {resp.status} — 링크가 열리지 않는다"


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in COMMANDS:
        argv.insert(0, "run")

    ap = argparse.ArgumentParser(prog="publish_all", description="원샷 크로스포스팅")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("channels", help="채널 준비 상태")

    run = sub.add_parser("run", help="발행(기본 dry-run)")
    run.add_argument("--manifest", default="")
    run.add_argument("--id", default="")
    run.add_argument("--video", default="")
    run.add_argument("--caption", default="")
    run.add_argument("--caption-file", default="")
    run.add_argument("--title", default="")
    run.add_argument("--go-slug", default="")
    run.add_argument("--link", default="", help="go_slug 대신 직접 링크")
    run.add_argument("--tag", action="append")
    run.add_argument("--channel", action="append", choices=list(CHANNELS))
    run.add_argument("--mode", choices=["dry", "draft", "live"], default="dry")
    run.add_argument("--public-video-url", default="")
    run.add_argument("--image-url", default="")
    run.add_argument("--scheduled-at", default="")
    run.add_argument("--privacy", default="", choices=["", "public", "unlisted", "private"])
    run.add_argument("--synthetic", action="store_true", help="AI 생성 장면 포함 고지")
    run.add_argument("--text-only", action="store_true", help="Threads는 영상 없이 글만")
    run.add_argument("--naver-blog-id", default=os.environ.get("NAVER_BLOG_ID", ""))
    run.add_argument("--naver-clip-category", default="")
    run.add_argument("--session", default=os.environ.get("NAVER_SESSION", ""))
    run.add_argument("--allow-no-disclosure", action="store_true")
    run.add_argument("--hoist-disclosure", action="store_true",
                     help="대가성 문구를 캡션 맨 위로 올린다(문장은 그대로)")
    run.add_argument("--verify-slug", action="store_true", help="go 링크가 실제로 열리는지 확인")
    run.add_argument("--no-skip", action="store_true", help="이미 게시된 채널도 다시 시도")
    run.add_argument("--headed", action="store_true", help="네이버 채널 브라우저를 화면에 띄운다")
    run.add_argument("--json", action="store_true")

    auth = sub.add_parser("auth", help="1회 인증")
    auth.add_argument("provider", choices=["google", "google-code", "threads-refresh"])
    auth.add_argument("--client-id", default="")
    auth.add_argument("--client-secret", default="")
    auth.add_argument("--code", default="")

    session = sub.add_parser("session", help="네이버 저장 세션 확인")
    session.add_argument("action", choices=["check"])
    session.add_argument("--session", default="")
    session.add_argument("--headed", action="store_true")

    log = sub.add_parser("log", help="발행 원장")
    log.add_argument("-n", type=int, default=20)

    args = ap.parse_args(argv)

    if args.cmd == "channels":
        return _cmd_channels()
    if args.cmd == "auth":
        return _cmd_auth(args)
    if args.cmd == "session":
        return _cmd_session(args)
    if args.cmd == "log":
        return _cmd_log(args)

    job = load_job(args)
    if getattr(args, "link", ""):
        job.link_url = args.link
    if getattr(args, "public_video_url", ""):
        job.public_video_url = args.public_video_url
    if not job.channels:
        job.channels = list(CHANNELS)

    if args.hoist_disclosure:
        moved = hoist_disclosure(job)
        print("대가성 문구 맨 위로 이동:", ", ".join(moved) if moved else "이미 맨 위/없음")
    gate = gate_check(job, allow_no_disclosure=args.allow_no_disclosure)
    if args.verify_slug and job.link:
        ok, why = _verify_link(job.link)
        (gate["blockers"] if not ok else gate["warnings"]).append(
            f"go 링크 확인: {why}" if not ok else f"go 링크 확인: {why}")
        gate["ok"] = not gate["blockers"]
    if args.json:
        print(json.dumps(gate, ensure_ascii=False, indent=1))
    else:
        print("게이트:", "통과" if gate["ok"] else "막힘")
        for message in gate["warnings"]:
            print("  경고:", message)
        for message in gate["blockers"]:
            print("  차단:", message)
    if not gate["ok"]:
        return 2

    payload = run_channels(job, channels=job.channels, mode=args.mode,
                           session_path=args.session,
                           skip_published=not args.no_skip)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    else:
        _print_results(payload)
    failed = payload["summary"]["failed"]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
