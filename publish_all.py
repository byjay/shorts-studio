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

COMMANDS = ("run", "channels", "auth", "session", "log", "pin", "comment")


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
    if summary.get("human_tasks"):
        print(f'사람이 할 일 {summary["human_tasks"]}건 → state/human_tasks.json')
    print(f'원장: {payload["path"]}')


def _stub_job():
    return type("J", (), {"video": "", "caption": "", "caption_by_channel": {}, "go_slug": "",
                          "channels": [], "tistory_blog": "", "extra": {}})()


def _cmd_channels() -> int:
    from publish import human_tasks  # noqa: F401  (사람 할 일 파일 위치 확인)
    from publish import sessions
    from publish.channels import KIND

    print(f"publish_all {__version__} — 채널 준비 상태")
    for name in NAMES:
        channel = build(name)
        outcome, why = channel.preflight(_stub_job())
        kind = KIND.get(name, "api")
        extra = ""
        if kind == "browser":
            state = sessions.inspect(name)
            extra = (f" · 세션 {'만료' if state['expired'] else ('있음' if state['exists'] else '없음')}"
                     + (f"({state['days_left']}일)" if state.get("days_left") is not None else ""))
        print(f"  {name:14s} {kind:6s} {outcome.value:15s} {channel.label}{extra}")
        if why:
            print(f"  {'':14s} └ {why}")
    print("\n브라우저 채널: 1회 로그인 → `python publish_all.py session export --channel <이름>`")
    print("checkpoint 채널(인스타 @gisaclub)은 자동 발행하지 않고 human_tasks 로 넘긴다.")
    from publish import pin_queue

    pending = pin_queue.summary()
    if pending["open"]:
        by_channel = " · ".join(f"{name} {count}" for name, count in
                                (pending.get("by_channel") or {}).items())
        print(f"고정댓글 대기 {pending['open']}건({by_channel}) → `python publish_all.py pin --all`")
    return 0


def _cmd_pin(args) -> int:
    """고정만 못 한 건을 채널에 맞는 방법으로 다시 시도한다."""
    from publish import pin_queue, sessions
    from publish.pin_retry import retry_row

    resolve = getattr(args, "resolve", "") or ""
    if resolve:
        # 앱에서 사람이 직접 고정한 것을 확인하고 큐만 닫는다(자동 확인이 불가능한 채널).
        hit = pin_queue.resolve(resolve, "사람이 앱에서 고정 확인(pin --resolve)",
                                channel=getattr(args, "channel", "") or "")
        print(("고정 확인으로 닫았다: " if hit else "대기 건에 없다: ") + resolve)
        return 0 if hit else 1
    rows = pin_queue.open_rows(getattr(args, "channel", "") or "")
    post_id = getattr(args, "post_id", "") or getattr(args, "video_id", "")
    if post_id:
        rows = [r for r in rows if r.get("video_id") == post_id]
    if not rows:
        print("고정 대기 건이 없다." if not post_id else f"대기 없음: {post_id}")
        return 0

    # 세션이 아예 없으면 시도하지 않고 그대로 남긴다(채널별로 사정이 다르다).
    ready = []
    for row in rows:
        channel = row.get("channel") or "youtube"
        if channel == "instagram":
            print(f'  {row.get("video_id", ""):16s} 앱에서 고정해야 한다(API 고정 없음) · '
                  f'{row.get("url", "")}')
            continue
        key = "youtube_studio" if channel in ("youtube", "youtube_studio") else (
            "instagram" if channel == "instagram_web" else "naver_clip")
        if not (getattr(args, "session", "") or sessions.session_path(key)):
            print(f'  {row.get("video_id", ""):16s} 세션 없음({key}) — '
                  f'python publish_all.py session export --channel {key}')
            continue
        ready.append(row)
    if not ready:
        print("\n시도 가능한 건이 없다 · 남은 건은 state/pin_queue.json")
        return 2

    done = 0
    for row in ready:
        result = retry_row(row, headless=not getattr(args, "headed", False),
                           session_path=getattr(args, "session", ""))
        status = str(result.get("status") or "posted_not_pinned")
        channel = row.get("channel") or "youtube"
        print(f'  {str(row.get("video_id", "")):16s} {channel:14s} '
              f'{pin_queue.STATUS_LABEL.get(status, status):26s} '
              f'{str(result.get("detail") or "")[:100]}')
        if status == "pinned":
            pin_queue.resolve(row.get("video_id", ""), str(result.get("detail") or ""),
                              channel=channel)
            done += 1
        else:
            pin_queue.mark_attempt(row.get("video_id", ""), status,
                                   str(result.get("detail") or ""), channel=channel,
                                   comment_posted=bool(result.get("comment_posted")))
    print(f"\n고정 확인 {done}/{len(ready)} · 남은 건은 state/pin_queue.json")
    return 0 if done == len(ready) else 1


def _cmd_comment(args) -> int:
    """이미 올라간 영상·릴스·클립에 링크 댓글·고정을 한 번 시도한다."""
    import json as _json

    from publish.affiliate import comment_text, missing_link_note
    from publish.job import PublishJob
    from publish.pin_retry import post_comment_and_pin
    from publish.pin_queue import STATUS_LABEL

    channel = getattr(args, "channel", "")
    if channel not in ("instagram_web", "naver_clip"):
        print("지원 채널: instagram_web · naver_clip (API 경로는 게시할 때 자동으로 단다)",
              file=sys.stderr)
        return 2
    caption = ""
    if getattr(args, "caption_file", ""):
        with open(args.caption_file, encoding="utf-8") as fh:
            caption = fh.read().strip()
    elif getattr(args, "caption", ""):
        caption = args.caption
    job = PublishJob(id=getattr(args, "id", "") or "manual", caption=caption,
                     go_slug=getattr(args, "go_slug", ""), link_url=getattr(args, "link", ""),
                     extra={"pinned_comment": getattr(args, "text", "")})
    if not job.link:
        print(missing_link_note(job), file=sys.stderr)
        return 2
    text = comment_text(job, channel)
    info = post_comment_and_pin(channel, getattr(args, "url", ""), text, link=job.link,
                                headless=not getattr(args, "headed", False),
                                session_path=getattr(args, "session", ""), job_id=job.id)
    if getattr(args, "json", False):
        print(_json.dumps(info, ensure_ascii=False, indent=1))
        return 0 if info.get("pin") == "pinned" else 1
    print(f"댓글: {info.get('comment')} · 고정: {STATUS_LABEL.get(info.get('pin'), info.get('pin'))}")
    print(f"본문: {text}")
    if info.get("detail"):
        print(f"상세: {info['detail']}")
    if info.get("pin") != "pinned":
        print("→ state/pin_queue.json 과 human_tasks 에 남겼다(성공이라고 쓰지 않는다).")
    return 0 if info.get("pin") == "pinned" else 1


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
            "scope": data.get("scope", " ".join(tokens.AUTH_SCOPES)),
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


LOGIN_URLS = {
    "naver_blog": "https://blog.naver.com/",
    "naver_clip": "https://clipcreators.naver.com/web",
    "youtube_studio": "https://studio.youtube.com",
    "threads": "https://www.threads.com/",
    "tistory": "https://www.tistory.com/auth/login",
    "instagram": "https://www.instagram.com/",
}


def _cmd_session(args) -> int:
    from publish import sessions
    from publish.channels.browser import LOGIN_HINTS

    action = getattr(args, "action", "check")
    channel = getattr(args, "channel", "") or "naver_clip"

    if action == "list":
        for state in sessions.all_sessions():
            print(f"  {state['channel']:14s} {'있음' if state['exists'] else '없음':4s} "
                  f"{state['note']}")
        return 0

    if action == "export":
        out = getattr(args, "out", "") or sessions.session_path(channel) or (
            os.path.join(sessions.SESSION_DIR, sessions.spec(channel)["file"]))
        url = LOGIN_URLS.get(channel)
        if not url:
            print(f"로그인 주소를 모르는 채널: {channel}", file=sys.stderr)
            return 2
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            print("playwright 미설치: pip install playwright && playwright install chromium",
                  file=sys.stderr)
            return 2
        wait_s = int(getattr(args, "wait", 300) or 300)
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        print(f"[{channel}] 브라우저를 엽니다. 창에서 로그인을 끝내 주세요(최대 {wait_s}초).")
        print(f"  → {url}")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=False)
            ctx = browser.new_context(locale="ko-KR", timezone_id="Asia/Seoul",
                                      viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded")
            deadline = __import__("time").time() + wait_s
            logged = False
            while __import__("time").time() < deadline:
                current = (page.url or "").lower()
                if not any(hint in current for hint in LOGIN_HINTS):
                    logged = True
                    break
                page.wait_for_timeout(2_000)
            if not logged:
                print("로그인이 확인되지 않았습니다 — 시간 안에 끝내지 못했습니다.", file=sys.stderr)
                ctx.close()
                browser.close()
                return 1
            page.wait_for_timeout(2_000)
            ctx.storage_state(path=out)
            ctx.close()
            browser.close()
        try:
            os.chmod(out, 0o600)
        except OSError:
            pass
        print(f"저장: {out} (0600) · 쿠키 값은 출력하지 않습니다.")
        return 0

    # check
    target = getattr(args, "session", "") or sessions.session_path(channel)
    state = sessions.inspect(channel, target or None)
    print(json.dumps(state, ensure_ascii=False, indent=1))
    if not state["exists"] or state["expired"]:
        return 2
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("playwright 미설치 — 파일 상태만 확인했습니다.", file=sys.stderr)
        return 1
    url = LOGIN_URLS.get(channel, sessions.spec(channel).get("url", "")) or LOGIN_URLS["naver_clip"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not args.headed)
        ctx = browser.new_context(storage_state=target, locale="ko-KR", timezone_id="Asia/Seoul")
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded")
        logged = not any(hint in (page.url or "").lower() for hint in LOGIN_HINTS)
        result = {"channel": channel, "url": page.url, "logged_in": logged}
        ctx.close()
        browser.close()
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result["logged_in"] else 1


def _cmd_log(args) -> int:
    from publish import log

    for row in log.records(args.n):
        print(f'{row.get("at")} {row.get("job", "")[:24]:24s} {row.get("channel", ""):12s} '
              f'{row.get("outcome", ""):17s} {row.get("detail", "")[:80]}')
    return 0


def _verify_link(link: str) -> tuple[bool, str]:
    """go 링크가 살아있는지 **첫 응답**으로 본다(리다이렉트를 따라가지 않는다).

    go.codeb.app 은 등록된 슬러그면 302+Location, 없으면 404 다. 목적지(쿠팡)가
    봇을 막아도 '등록 여부'는 첫 응답으로 판정할 수 있다.
    """
    import urllib.error
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):  # noqa: D401 — 리다이렉트 금지
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(link, method="GET",
                                     headers={"User-Agent": "ShortsStudioPublisher/1.0"})
    try:
        with opener.open(request, timeout=20) as resp:
            if 200 <= resp.status < 400:
                return True, f"HTTP {resp.status}"
            return False, f"HTTP {resp.status} — 링크가 열리지 않는다"
    except urllib.error.HTTPError as exc:
        if exc.code in (301, 302, 303, 307, 308):
            target = (exc.headers or {}).get("Location", "")
            return True, f"HTTP {exc.code} → {target[:80]}"
        return False, f"HTTP {exc.code} — 링크가 열리지 않는다(등록 전이거나 만료)"
    except Exception as exc:  # noqa: BLE001
        return False, f"링크 확인 실패: {type(exc).__name__}: {exc}"[:200]


def _is_go_link(link: str) -> bool:
    return "go.codeb.app/" in str(link or "")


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
    run.add_argument("--tistory-blog", default=os.environ.get("TISTORY_BLOG", ""))
    run.add_argument("--session", default=os.environ.get("NAVER_SESSION", ""))
    run.add_argument("--allow-no-disclosure", action="store_true")
    run.add_argument("--hoist-disclosure", action="store_true",
                     help="대가성 문구를 캡션 맨 위로 올린다(문장은 그대로)")
    run.add_argument("--verify-slug", action="store_true", help="go 링크가 실제로 열리는지 확인")
    run.add_argument("--allow-dead-link", action="store_true",
                     help="live 에서 go 링크가 404 여도 강행(기본: 막음)")
    # [elicit] live(되돌릴 수 없는 공개 발행)에서 대상 이름을 직접 입력받는 확인 게이트.
    # 대화형이면 물어보고, 비대화형(자동화·CI)은 경고만 남기고 그대로 진행한다(기존 동작 보존).
    run.add_argument("--confirm", default="", metavar="TARGET",
                     help="live 발행 시 대상을 그대로 적는다(go-slug 또는 job id)")
    run.add_argument("--confirm-target", default="",
                     help="확인 대상을 직접 지정(기본: go_slug → job.id → 영상 파일명)")
    run.add_argument("--no-skip", action="store_true", help="이미 게시된 채널도 다시 시도")
    run.add_argument("--headed", action="store_true", help="네이버 채널 브라우저를 화면에 띄운다")
    run.add_argument("--json", action="store_true")
    run.add_argument("--keep", action="store_true",
                     help="업로드가 전부 확인돼도 원본 MP4·렌더 폴더를 지우지 않는다")
    run.add_argument("--cleanup-dry", action="store_true",
                     help="자동 삭제 판정만 하고 실제로 지우지 않는다")

    auth = sub.add_parser("auth", help="1회 인증")
    auth.add_argument("provider", choices=["google", "google-code", "threads-refresh"])
    auth.add_argument("--client-id", default="")
    auth.add_argument("--client-secret", default="")
    auth.add_argument("--code", default="")

    session = sub.add_parser("session", help="브라우저 저장 세션 확인·저장")
    session.add_argument("action", choices=["check", "export", "list"])
    session.add_argument("--channel", default="naver_clip",
                         help="naver_clip|naver_blog|youtube_studio|threads|tistory|instagram")
    session.add_argument("--session", default="")
    session.add_argument("--out", default="", help="export 저장 경로(기본 state/sessions/<채널>.json)")
    session.add_argument("--wait", type=int, default=300, help="export 로그인 대기 초")
    session.add_argument("--headed", action="store_true")

    log = sub.add_parser("log", help="발행 원장")
    log.add_argument("-n", type=int, default=20)

    pin = sub.add_parser("pin", help="고정댓글 재시도(채널별 저장 세션)")
    pin.add_argument("--post-id", "--video-id", dest="post_id", default="", help="한 건만")
    pin.add_argument("--channel", default="", help="instagram_web|naver_clip|youtube|instagram")
    pin.add_argument("--all", action="store_true", help="대기 전부(기본)")
    pin.add_argument("--resolve", default="", metavar="ID",
                     help="앱에서 직접 고정한 건을 확인 처리(자동 확인 불가 채널)")
    pin.add_argument("--session", default="", help="세션 파일(기본: state/sessions/<채널>.json)")
    pin.add_argument("--headed", action="store_true")

    comment = sub.add_parser("comment", help="올린 게시물에 링크 댓글·고정 1회 시도")
    comment.add_argument("--channel", required=True, help="instagram_web|naver_clip")
    comment.add_argument("--url", default="", help="릴스·클립 주소")
    comment.add_argument("--go-slug", default="", help="제품 단축링크 slug(예: cp-p0084)")
    comment.add_argument("--link", default="", help="제품 링크 직접 지정")
    comment.add_argument("--text", default="", help="댓글 본문(없으면 링크·대가성 문구로 만든다)")
    comment.add_argument("--id", default="", help="job id(기록용)")
    comment.add_argument("--caption-file", default="")
    comment.add_argument("--caption", default="")
    comment.add_argument("--session", default="")
    comment.add_argument("--headed", action="store_true")
    comment.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)

    if args.cmd == "channels":
        return _cmd_channels()
    if args.cmd == "auth":
        return _cmd_auth(args)
    if args.cmd == "session":
        return _cmd_session(args)
    if args.cmd == "log":
        return _cmd_log(args)
    if args.cmd == "pin":
        return _cmd_pin(args)
    if args.cmd == "comment":
        return _cmd_comment(args)

    job = load_job(args)

    # [elicit] 되돌릴 수 없는 작업(live 공개 발행)은 대상 이름을 그대로 입력받아 확인한다.
    # 실수로 다른 편을 공개하지 않도록 이름이 정확히 같아야 통과한다.
    if getattr(args, "mode", "dry") == "live":
        from studio.elicit import Declined, Gate
        target = (args.confirm_target or getattr(job, "go_slug", "")
                  or getattr(job, "id", "")
                  or os.path.splitext(os.path.basename(getattr(job, "video", "") or ""))[0])
        if target:
            _egate = Gate(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                       "state", "elicit.jsonl"))
            _why = f"live 공개 발행: {target}"
            try:
                if args.confirm:
                    _egate.confirm("publish", target, args.confirm, _why, interactive=False)
                elif sys.stdin.isatty():
                    _egate.confirm("publish", target, None, _why, interactive=True)
                else:
                    print(f"경고: 비대화형 live 발행 — 확인 입력 없이 진행(대상 {target})")
            except Declined as e:
                print("막힘:", e)
                return 2
    if getattr(args, "tistory_blog", ""):
        job.tistory_blog = args.tistory_blog
    if getattr(args, "link", ""):
        job.link_url = args.link
    if getattr(args, "public_video_url", ""):
        job.public_video_url = args.public_video_url
    if not job.channels:
        job.channels = list(CHANNELS)

    if args.hoist_disclosure:
        moved = hoist_disclosure(job)
        print("대가성 문구 맨 위로 이동:", ", ".join(moved) if moved else "이미 맨 위/없음")
    # 설명란 링크·대가성 문구 보장(게이트도 같은 문장을 본다) — 존 님 2026-12-03 지시
    from publish.affiliate import apply_description_guarantee

    guaranteed = apply_description_guarantee(job, job.channels)
    if guaranteed["channels"]:
        print("설명란 링크 보장:", ", ".join(guaranteed["channels"]), "→", job.link)
    gate = gate_check(job, allow_no_disclosure=args.allow_no_disclosure)
    if args.verify_slug and job.link:
        ok, why = _verify_link(job.link)
        (gate["blockers"] if not ok else gate["warnings"]).append(
            f"go 링크 확인: {why}" if not ok else f"go 링크 확인: {why}")
        gate["ok"] = not gate["blockers"]
    # live 업로드 전에는 go 단축링크가 실제로 열리는지 본다 — 404 링크를 달고 올리지 않는다.
    if args.mode == "live" and job.link and _is_go_link(job.link) and not args.allow_dead_link:
        ok, why = _verify_link(job.link)
        if ok:
            gate["warnings"].append(f"go 링크 확인: {why}")
        else:
            gate["blockers"].append(
                f"go 링크가 살아있지 않다({why}) — D1 등록(tools/links_push.py) 후 다시. "
                "일부러 진행하려면 --allow-dead-link")
            gate["ok"] = False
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
                           session_path=args.session or None,
                           headless=not getattr(args, "headed", False),
                           skip_published=not args.no_skip)
    # 순차 업로드가 **전부 확인(OK + 영상 ID/URL)** 됐을 때만 원본·중간 산출물을 지운다.
    # 한 채널이라도 SKIPPED/UNCONFIRMED/FAILED 면 그대로 보존하고 이유를 남긴다.
    cleanup_report = None
    if args.mode == "live":
        from publish import cleanup as cleanup_mod
        from publish.channels.base import ChannelResult, Outcome

        results = [ChannelResult(r["channel"], r.get("label", r["channel"]),
                                 Outcome(r["outcome"]), detail=r.get("detail", ""),
                                 remote_id=r.get("remote_id", ""), url=r.get("url", ""))
                   for r in payload["results"]]
        cleanup_report = cleanup_mod.run(job, results, keep=args.keep, dry=args.cleanup_dry)
        payload["cleanup"] = cleanup_report
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    else:
        _print_results(payload)
        if cleanup_report is not None:
            if cleanup_report["deletable"]:
                print(f'  정리: 삭제 {len(cleanup_report["deleted"])}건 '
                      f'(보존 {len(cleanup_report["blocked"])} 사유)')
            else:
                blocked = ", ".join(f'{b["channel"]}={b["outcome"]}' for b in cleanup_report["blocked"])
                print(f'  정리: 보존 — {blocked or "keep 옵션"}')
    failed = payload["summary"]["failed"]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
