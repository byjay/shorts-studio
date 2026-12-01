# 🏭 무한 생산 — Cloudflare 안에서 도는 공장 (2026-12-01 배치)

외부 예약 호출(GitHub Actions·cron-job.org·사람) 없이 **Cloudflare Worker 자신의 크론**이
글 초안·쇼츠 대본·쿠팡 링크를 계속 만들어 쌓는다. 생산 코드는 `lib/factory.js`,
스키마는 `db/factory.sql`, 상품 원장은 `db/factory_products.sql`(+실제 제휴 15건
`db/factory_affiliate_20261201.sql`).

## 배포된 실체

| 항목 | 값 |
|---|---|
| Worker | `shorts-studio` · https://shorts-studio.designssir.workers.dev |
| 크론 | `*/15 * * * *` (15분마다) |
| D1(본체) | `shorts-studio`  `7c3c643c-2654-481b-a7dc-683b9d4f5955` |
| D1(공유) | `HUB_DB` = `gisablog-dash` `4b14eaa6-25cf-4604-859b-93215548b3bc` |
| R2 | `ASSETS` = `shorts-media` (기존 버킷 재사용) |
| 관제·설정 페이지 | `/factory` (ADMIN_TOKEN 입력) |
| J-Hub 관제 카드 | https://go.codeb.app/dash/ 홈 → "무한 생산 (Worker 크론)" |

## 매 틱(15분) 하는 일

1. `factory_products` 에서 상품을 고른다.
   - `target_url`(실제 제휴 링크) 있는 상품 우선 → 2시간 내 쓴 상품 제외 → 가장 오래 안 쓴 순.
2. 고른 상품마다
   - **글 초안**(`factory_posts.kind='blog'`): 수집된 메타데이터(이름·브랜드·가격·할인·가격대·
     비교 포인트·수집시점)만으로 본문을 만든다. 성능·효능 주장은 넣지 않는다.
     상품 이미지가 있으면 마크다운 이미지로 붙인다. 쿠팡파트너스 고지 문구 포함.
   - **쇼츠 대본**(`factory_posts.kind='short'` + `shorts`/`scenes`): 훅·문제·포인트·CTA 4장면.
   - **단축링크**(`factory_posts.kind='link'`): `go.codeb.app/f-<상품id>-<hash>` 슬러그를 만들고
     J-Hub D1 `links` 에 바로 넣는다 → Pages 재배포 없이 즉시 302.
   - `queue_hub=1` 이면 J-Hub `shorts_queue` 에도 넣어 로컬 렌더러가 가져가게 한다.
3. 결과를 `factory_runs` 에 남기고, J-Hub `settings.autopilot_status` 에 최근 상태를 쓴다.

## 설정 (`factory_settings`, J-Hub 카드·`/factory`·API 어디서 바꿔도 같은 값)

| 키 | 기본값 | 뜻 |
|---|---|---|
| `enabled` | 1 | 크론 생산 on/off |
| `per_tick_posts` | 2 | 틱당 글 초안 |
| `per_tick_shorts` | 2 | 틱당 쇼츠 대본 |
| `per_tick_links` | 2 | 틱당 단축링크 |
| `category` | (빈값) | 특정 카테고리만 |
| `min_conversion_fit` | 40 | 상품 전환적합도 하한 |
| `queue_hub` | 1 | J-Hub shorts_queue 적재 |
| `dispatch_github` | 0 | GitHub Actions factory.yml 디스패치(보조 경로) |
| `max_products_per_day` | 200 | 하루 틱 상한 |

## API

- `GET /api/health` (공개) — 바인딩 상태
- `GET /api/factory/status` · `GET|POST /api/factory/settings` · `POST /api/factory/tick` — Bearer `ADMIN_TOKEN`
- `GET /api/public/status` (공개·읽기 전용, CORS: gisablog.pages.dev·go.codeb.app·shorts.codeb.app)
- J-Hub 쪽: `GET /api/dash/autopilot` (현황), `POST /api/dash/autopilot` (PIN 필요, 설정 저장/1틱)

## 정직하게 남은 것

- **쿠팡파트너스 Open API 키 미발급**: `partners.coupang.com` 이 "API키는 최종 승인된 회원만" 상태라
  상품별 제휴 링크를 API로 자동 발급하지 못한다. 현재는 (a) 사람이 발급한 실제 제휴 링크 15건
  (`AF0001`~`AF0015`, `link.coupang.com/a/...`)을 최우선으로 쓰고, (b) 나머지 상품은
  "검색 링크"로 표시(`note` 에 명시)한다. `factory_products.target_url` 만 채우면 같은 슬러그가
  즉시 제휴 링크로 바뀐다.
- 글은 **초안**이다. 네이버·티스토리 실제 발행은 채널 세션·API 승인이 필요해 별도 단계다
  (`factory_posts.status` 가 `scripted` 인 동안은 발행된 것이 아니다).
- `shorts.codeb.app` 은 기존 Pages(정적 UI)가 쓰고 있어 Worker 커스텀 도메인을 겹치지 않게 두었다.
