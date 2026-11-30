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
```

## 채널별 수단과 한계

| 채널 | 수단 | 성공 판정 | 필요한 것 | 한계 |
|---|---|---|---|---|
| YouTube 쇼츠 | Data API v3 `videos.insert`(resumable) | 응답 `id` | OAuth(client_id/secret/refresh_token) | 기본 **100편/일**(자체 쿼터 버킷, 2026-06-01~). 동의화면 '테스트'면 refresh token 7일 만료 |
| Threads | `POST /{user}/threads` → `threads_publish` | 게시 응답 `id` | threads_basic·threads_content_publish | 글 500자·링크 5개·24h 250개. **영상은 공개 URL 필요**(Meta가 내려받음) |
| Instagram 릴스 | `POST /{ig}/media`(REELS) → `media_publish` | 게시 응답 `id` | 프로페셔널 계정+페이지, instagram_content_publish | **영상은 공개 URL 필요**. 24h 50게시 |
| 네이버 클립 | Playwright 저장 세션 + clipcreators.naver.com | 화면 성공 문구 | NAVER_SESSION, 클립 프로필 | **공식 업로드 API 없음**. 기본 임시저장 |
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

## 테스트

```bash
python -m unittest tests.test_publish_all -v    # 23건, 실제 게시 없음
```
dry-run 무전송, 서명·본문 구성, 컨테이너 폴링, 화면 신호 판정, 실패 격리, 중복 건너뛰기를 검증한다.
