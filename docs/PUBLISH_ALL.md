# publish_all.py — 브라우저 없이 한 번에 여러 채널로

한 입력(`video.mp4` + `caption` + `go_slug`)으로 지원 채널 전체를 **순차** 발행하고,
채널마다 "무엇을 근거로 성공이라 했는지"를 원장에 남긴다.

```bash
publish_all.py channels                     # 채널별 준비 상태(토큰·세션)
publish_all.py run --manifest ... --id ...  # 기본 = dry-run
publish_all.py run --mode draft             # 네이버: 업로드 후 임시저장
publish_all.py run --mode live              # 실제 게시(사람이 명시)
publish_all.py auth google                  # YouTube 1회 OAuth
publish_all.py session check --session ...  # 네이버 로그인 상태 확인
publish_all.py log -n 20                    # 발행 원장
publish_all.py pin --all                    # 고정만 못 한 건 재시도(채널별 세션)
publish_all.py comment --channel instagram_web --url <릴스 주소> --go-slug cp-p0084
```

## 채널별 수단과 한계

| 채널 | 수단 | 성공 판정 | 필요한 것 | 한계 |
|---|---|---|---|---|
| YouTube 쇼츠 | Data API v3 `videos.insert`(resumable) | 응답 `id` | OAuth(client_id/secret/refresh_token) | 기본 **100편/일**(자체 쿼터 버킷, 2026-06-01~). 동의화면 '테스트'면 refresh token 7일 만료 |
| Threads | `POST /{user}/threads` → `threads_publish` | 게시 응답 `id` | threads_basic·threads_content_publish | 글 500자·링크 5개·24h 250개. **영상은 공개 URL 필요**(Meta가 내려받음) |
| Instagram 릴스 | `POST /{ig}/media`(REELS) → `media_publish` → `POST /{media}/comments` | 게시 응답 `id` | 프로페셔널 계정+페이지, instagram_content_publish(+instagram_manage_comments) | **영상은 공개 URL 필요**. 24h 50게시. **고정은 API·PC 웹 없음 → 앱** |
| 네이버 클립 | Playwright 저장 세션 + clipcreators.naver.com | 화면 성공 문구 | NAVER_SESSION, 클립 프로필 | **공식 업로드 API 없음**. 기본 임시저장. **댓글 고정(PICK)은 앱 전용** |
| 네이버 블로그 | Playwright 저장 세션 + postwrite | 화면 성공 문구 | NAVER_SESSION, 블로그 ID | 글쓰기 API **2020-05-06 종료**. 자동 발행은 약관·제재 위험 → 기본 임시저장 |

> 2026-11-02부터 **미검수(unverified) API 프로젝트의 업로드도 비공개로 잠기지 않는다**(2020-07-28 정책 폐기).
> 2025-12 이전 문서의 "1600 units"·"미검수는 비공개 고정"은 지금 사실이 아니다.

## 상태 어휘

`OK`(플랫폼 id 확보) · `DRY_RUN`(전송 없음) · `NEEDS_CONFIG` · `NEEDS_SESSION` ·
`NEEDS_PUBLIC_URL` · `UNCONFIRMED`(보냈지만 성공 신호 없음 → 사람 확인) ·
`FAILED` · `SKIPPED` · `NOT_SUPPORTED`

**UNCONFIRMED를 OK로 바꾸지 않는다.** 성공 신호가 없으면 스크린샷 경로와 함께 그대로 보고한다.

## 게이트 (발행 전)

- 제휴 링크(`/go/…`, `link.coupang.com`, `s.click.aliexpress.com` 등)에 **대가성 문구가 없으면 차단**
- 문구가 뒤쪽에 있으면 경고 + `--hoist-disclosure`로 맨 위로 올린다(문장은 그대로)
- 가격 숫자가 있는데 기준일이 없으면 경고
- 채널별 글자수 한도 초과는 차단(Threads 500, IG 2200, YouTube 제목 100)
- `--verify-slug`면 go 링크가 실제로 열리는지 확인(실패 시 차단)

## 원장

- `state/publish_log.jsonl` — 채널 1건당 1줄(outcome·id·url·mode)
- `state/publish_runs/<run>.json` — 실행 전체(게이트·입력·결과)
- 같은 job.id·channel이 `OK`로 남아 있으면 `--mode live`에서 자동 건너뛴다(중복 게시는 되돌릴 수 없다)
- `state/publish_shots/` — 실패·미확인 화면 캡처(네이버 채널)

## 네이버 세션 만들기

1회만:
```python
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(headless=False)
    ctx = b.new_context()
    page = ctx.new_page()
    page.goto("https://nid.naver.com/nidlogin.login")
    input("로그인 완료 후 Enter")
    ctx.storage_state(path="state/naver.json")
    b.close()
```
이후 `export NAVER_SESSION=state/naver.json`.
`publish_all.py session check`가 blog·clip 두 곳의 로그인 상태를 확인한다.

## 설명란·고정댓글 제품 링크 (2026-12-03)

존 님 지시: "고정댓글에 무조건제품링크달아 상세내용도 자동링크안돼".

- **설명란**: 채널 직전(`publish/affiliate.py` · `PublishJob.description_for`)에서
  `▶ 상품 링크: https://go.codeb.app/<slug>` 와 대가성 문구를 **보장**한다. 호출자가
  링크를 빠뜨린 캡션이 와도 들어가고, 이미 있으면 중복하지 않는다. 길이를 넘으면
  본문만 줄이고 링크는 자르지 않는다. 링크가 없는 job 에는 링크도 대가성 문구도
  새로 넣지 않는다(없는 제휴를 주장하지 않는다).
- **고정댓글**: 업로드 성공 직후 ① API `commentThreads.insert`(권한 `youtube.force-ssl`)로
  링크 댓글을 달고 ② 고정은 Data API 에 없으므로 저장된 스튜디오 세션으로 시청 화면에서
  누른다. '고정 해제/고정됨' 신호를 봐야 성공이다.
- **실패는 숨기지 않는다**: 고정이 확인되지 않으면 `state/pin_queue.json` +
  `state/human_tasks.json` 에 남기고 결과 문구에 `고정 미확인` 이라고 쓴다.
  재시도: `python publish_all.py pin --all` (세션 1회 필요).
- **live 데드링크 차단**: `--mode live` 에서 `go.codeb.app` 링크의 첫 응답이 404 면
  업로드 전에 막는다(강행은 `--allow-dead-link`).

- **비공개·예약 영상은 댓글이 안 된다**: YouTube 정책상 비공개(private) 영상은 댓글
  작성이 불가하다(공개·미공개만 가능). 예약 업로드는 공개 전까지 비공개이므로
  업로드 시점에는 댓글을 달지 않고 `waiting_public` 으로 큐에 넣는다 → 공개 후
  `python publish_all.py pin --all`. (2026-12 확인: YouTube 고객센터 댓글·공개범위 문서)
- **할당량**: `commentThreads.insert` 는 호출당 50 units(기본 10,000/일 → 댓글 200건/일).
  그래서 비공개 영상에 미리 시도해 실패를 쌓게 하지 않는다.
- **채널 조건**: 고정은 채널의 '고급 기능'이 켜져 있어야 된다(없으면 큐로).

## 인스타그램·네이버 클립 고정댓글 (2026-12-03)

김뽕 님 측 요청: 멀티채널 자동 발행 + 고정댓글에 쿠팡 링크.
YouTube 와 **같은 문장**(`publish/affiliate.py` 의 `comment_text`)을 쓴다 — 제품 단축
링크 + 대가성 문구. 채널별 댓글 한도(youtube 10,000 · instagram 2,200 · naver_clip 500
보수값)에 맞춰 본문만 줄이고 링크는 자르지 않는다.

| 채널 | 댓글 | 고정 | 2026-12 확인한 사실 |
|---|---|---|---|
| `instagram` (Graph API) | `POST /{ig-media-id}/comments` (권한 `instagram_manage_comments`) | **API 없음** → `api_no_pin` 큐 | 게시 직후 media id 로만 단다 |
| `instagram_web` (웹 화면) | 저장 세션으로 릴스 화면에서 작성 | **PC 웹 메뉴 없음** → `no_pin_ui` 큐 | 고정은 모바일 앱에만 있다 |
| `naver_clip` (웹 화면) | 등록 확인 뒤 클립 화면에서 작성 | **PC 웹 메뉴 없음(PICK 은 앱)** → `no_pin_ui` 큐 | 클립 주소는 화면에서 읽는다 |
| `youtube` | `commentThreads.insert` | 스튜디오 세션 화면 조작 | Data API 에 고정 없음 |

- **게시가 확인된 뒤에만** 댓글을 단다. 임시저장(draft)·미확인(UNCONFIRMED)에는 달지 않는다.
  네이버 클립 live 판정은 `live_markers`(`등록되었습니다`)만 본다 — 편집기의 '임시저장'
  버튼 이름을 성공으로 오해하지 않는다.
- **고정이 안 되는 화면은 실패로 죽이지 않는다.** 상태로 돌려주고 큐에 남긴다:
  `pinned` / `posted_not_pinned` / `no_pin_ui` / `api_no_pin` / `no_comment_box` /
  `no_session` / `no_link` / `no_post` / `waiting_public`.
- **한 번의 댓글**: 재시도는 `comment_posted` 를 보고, 이미 달렸으면 고정만 한다(중복 방지).
- **checkpoint 정책은 그대로**: 인스타 `@gisaclub` 은 live 에서도 `SKIPPED`(자동 로그인·게시 금지).
  댓글·고정만 아래 명령으로 따로 실행한다.

```bash
# 이미 올린 릴스·클립에 링크 댓글 + 고정 1회 시도(세션 필요)
python publish_all.py comment --channel instagram_web --url https://www.instagram.com/reel/XXXX/ --go-slug cp-p0084
python publish_all.py comment --channel naver_clip --url https://tv.naver.com/v/12345678 --go-slug cp-p0084

# 고정 대기 건 재시도(채널별 저장 세션으로)
python publish_all.py pin --all
python publish_all.py pin --channel instagram_web --post-id XXXX
```

남은 한계(정직하게): 인스타·클립의 고정은 **웹 화면에 없어서 자동으로 끝낼 수 없다**.
큐에 쌓인 건은 사람이 앱에서 한 번 눌러야 닫힌다 — 자동화가 안 된 것이지 성공이 아니다.

## 테스트

```bash
python -m unittest tests.test_publish_all tests.test_pin_and_links -v    # 실제 게시 없음
python -m pytest tests/test_comment_pin_channels.py -q                    # 인스타·클립 댓글·고정
dry-run 무전송, 서명·본문 구성, 컨테이너 폴링, 화면 신호 판정, 실패 격리, 중복 건너뛰기,
설명란·고정댓글 링크 보장(본문 누락·중복·길이·고정 미확인 재시도 큐), 인스타·클립의
게시 후 댓글·고정(임시저장 미실행·세션 없음·고정 메뉴 없음·중복 댓글 금지)을 검증한다.
테스트는 `tests/state_guard.py` 로 실제 `state/` 큐를 건드리지 않는다.
```
