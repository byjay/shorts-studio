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

## 2026-12-01 첫 실행 실측
- 이미지: 검색 2장(세제·무선청소기)에서 상품 96건 수집 → **R2 95건(17.6MB, 1000×1000 실측)**.
- 대표 렌더: 상품 4286076 → `사진 crawled:1000x1000` 로 사진 게이트 통과(사진 없음 skip 아님).
- 리뷰: 0건 — 상품 페이지 본문에서만 얻을 수 있는데(리뷰 API `/vp/product/reviews` 조차 403),
  한국 IP 러너의 페이지 방문이 필요하다. 수집 러너 예약 작업이 이 일을 맡는다.
