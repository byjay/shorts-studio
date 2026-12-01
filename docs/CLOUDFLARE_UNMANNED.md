# ☁️ Cloudflare 무인 가동 — 배포된 워커 3종 (2026-12-01)

"깃허브에 푸시했다"가 아니라 **Cloudflare 에 배포되어 크론이 등록된 상태**를 기록한다.
배포·크론·첫 실행을 REST API 로 실측한 값만 적는다.

| 워커 | 하는 일 | 크론 | 저장소 | URL |
|---|---|---|---|---|
| `shorts-crawler` | 상품 이미지 CDN 다운로드→R2, D1 매핑/카운트, 리뷰 적재, 차단 카운트 | `*/10 * * * *` | D1 `shorts-studio` · R2 `shorts-media` | https://shorts-crawler.designssir.workers.dev |
| `shorts-factory` | 오늘 목표(14편) 대비 부족분 큐 생성, 작업 배정/회수, 창고 적재, **평가 게이트 호출**, 발행 대기열 | `*/30 * * * *` | 위와 동일 | https://shorts-factory.designssir.workers.dev |
| `shorts-ops` | 블로그 발행 큐, 유튜브/댓글 감시 작업, 자사블로그 발행 확인, 일일 집계 | `5 * * * *` | 위와 동일 | https://shorts-ops.designssir.workers.dev |

## 정직한 제약 (실측 근거)
1. **쿠팡 상품 페이지는 Cloudflare 에서 열리지 않는다.**
   Worker egress 로 `GET https://www.coupang.com/vp/products/7869821820` → **403 Access Denied (Akamai)**.
   `m.coupang.com` 도 403, Google/Bing/DDG/archive.org 프록시도 429/522 등으로 실패.
   반면 **이미지 CDN `thumbnail.coupangcdn.com` 은 200** → 이미지 다운로드·R2 적재는 Workers 가 직접 한다.
   그래서 "페이지를 여는 수집"만 한국 IP 러너(브라우저 세션)가 하고, 큐·저장·카운트는 Cloudflare 가 맡는다.
2. **ffmpeg 렌더는 Workers 런타임에서 돌지 않는다**(CPU·바이너리 제약). 렌더는 러너가 한다.
   `tools/render_runner.py` 가 `/api/jobs/next → claim → factory_auto → /api/jobs/complete` 로 붙는다.
3. **평가 게이트는 자리만 비워 두고 배선**했다. `eval_runs`·`eval_items` 테이블과 `complete()` 안의
   `askGate()` 가 호출 지점이다. 게이트 서비스(`GATE_URL`)가 없으면 verdict=`pending` 으로 남고
   발행 대기열 상태는 `awaiting_gate` — **게이트 없이는 아무것도 발행되지 않는다**.
   게이트 결과는 `POST /api/gate/result` 로 들어오면 `pass` 인 항목만 `ready` 로 바뀐다.

## API (모두 `Authorization: Bearer <ADMIN_TOKEN>`)
```
GET  /api/stats                  카운트(상품/이미지/리뷰/오늘 실적)
GET  /api/plan?n=8               러너가 다음에 열 상품
POST /api/ingest                 {products:[…], reviews:[…]}  ← 이미지 R2 적재까지 수행
POST /api/direct-crawl?n=3       Worker 가 직접 페이지 시도(차단 카운트)
POST /api/retry-images?n=60      실패 이미지 재시도
GET  /api/jobs/next | POST /api/jobs/claim | POST /api/jobs/complete
GET  /api/publish/next | POST /api/publish/done
POST /api/gate/result            평가 게이트 점수·항목 적재
```

## 배포 방법 (node/wrangler 없이 REST 로)
`workers/deploy_cf.py put <name> <script.js> <metadata.json>` → `cron <name> "*/10 * * * *"` →
`secret <name> ADMIN_TOKEN <값>` → 스크립트 하위도메인 활성화(POST `/workers/scripts/<name>/subdomain`).

## 2026-12-01 첫 실행 실측 (KST)
- **크론 자동 실행 확인**: `crawl_runs` 20:30:17 `cron` 행(이미지 재시도 1건·직접 수집 1건·403 1건 기록), `render_jobs` 20:31:01 4건 생성.
- 이미지: 검색 2장(세제·무선청소기) + 상품 페이지 1장 → 상품 **96건**, **R2 96건 17.8MB, 전부 1000×1000**(실측 픽셀).
- 리뷰: 상품 1건(305732568 탐사 파워워시) **원문 6건 D1 적재** → `product_intel` 이 `review_basis="reviews"` 로 전환(실수집 인용만).
- 대표 렌더: 상품 4286076 → `사진 crawled:1000x1000` 로 사진 게이트 통과(사진 없음 skip 아님).
- 목소리: 복제 엔진이 없어 `건너뜀 — 목소리 복제 엔진 없음(no_voice_clone)` 으로 **정직하게 멈춤**(edge-tts 대체 금지).

## 목소리(존 님 실명 복제) 경로
- 샘플·프로필을 R2 에 올렸다: `voice/john_sample_01.m4a`, `voice/profile/{hook,explain,cta}.{wav,txt}`, `profile.json`.
- 엔진 선택(`studio/voice/engines.py`): `SHORTS_TTS_URL`(OpenAI 호환 복제 서버 = 김뽕 GPU 서버) →
  `ELEVENLABS_API_KEY`+`ELEVENLABS_VOICE_ID` → `FISH_AUDIO_API_KEY`+`FISH_AUDIO_REFERENCE_ID` → 로컬 CrispASR → (금지) edge-tts.
- `SHORTS_VOICE_REQUIRED=1` 이면 복제 엔진이 없을 때 **렌더를 만들지 않는다**(잘못된 "존 님 목소리" 보고 방지).
- 필요한 것: 위 키 3종 중 하나 또는 김뽕 보이스 엔드포인트 주소.

## 배포 전 품질 게이트 (`tools/quality_gate.py`)
- 검사: 1080×1920 강제(ffprobe, 없으면 `ffmpeg -i` 파싱) · 길이 15~60초 · 중앙 휘도(빈 화면) · prep.json 의 `photo_source` 가 실사진인지 · (선택) Gemini 채점.
- 95점 미만 또는 치명(fatal) 1개면 `verdict=fail` → `POST /api/gate/result` 로 보내면 발행 대기열이 blocked 로 남는다.
- 실측 예: 기존 창고 `cp-p0075` → ratio 1080×1920 pass, duration 30.0s pass, photo/prep 없음 fatal → FAIL 20점.

## J-Hub 연결
- `gisablog` Worker 가 `CLOUD_OVERVIEW_URL`(shorts-factory `/api/overview`)을 60초 캐시로 읽어 `/api/dash/cloud` 로 제공.
- 대시보드 '작업' 탭 '☁️ Cloudflare 무인 가동' 카드: 오늘 수집 이미지/R2 용량 · 리뷰 붙은 상품 · 차단 수 · 창고 적재/목표 · review_basis 편수 · 발행 대기/차단 · 최근 게이트 점수.
