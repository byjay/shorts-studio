# 멀티 어필리에이트 동시 수집 엔진 (`crawlers/`)

한 번 실행으로 **쿠팡 · 올리브영 · 알리익스프레스 · 트립닷컴**을 동시에 조회하고,
받은 값만 모아 `products_multi.json` + J-Hub D1 `/go/` 링크 SQL로 낸다.

```
python -m crawlers status
python -m crawlers run --keyword 선크림 --keyword 캡슐세제
python -m crawlers d1 --out crawlers/out/d1_links.sql
python -m crawlers history
```

## 이 엔진이 지키는 것

| 원칙 | 코드에서 |
|---|---|
| 공식 경로만 | 쿠팡 Open API(HMAC/CEA), 알리 Open Platform(MD5 서명), 트립 파트너 API 2.0 |
| 못 받으면 못 받았다고 | `NO_KEY` · `NO_PUBLIC_API` · `BLOCKED` · `ERROR` 상태만 기록, **가격을 만들지 않음** |
| 약관 우선 | 쿠팡·올리브영·트립 상품 페이지 자동 수집은 시도조차 하지 않음 |
| 환율 추정 금지 | 응답 통화가 KRW가 아니면 `price_krw=null`, 비교표에서 제외(이유 기록) |
| 요율은 추정 | 요율 근거(`config/affiliates.json` + checked_at)를 값과 함께 저장 |
| 동일성 확인 전 비교 금지 | GTIN이 일치할 때만 '같은 상품' 비교, 아니면 `same_item=false` |

## 상태 어휘

| 상태 | 뜻 | 다음에 할 일 |
|---|---|---|
| `OK` | 공식 경로로 수집(0건일 수 있음) | 없음 |
| `NO_KEY` | 공식 API가 있으나 키·승인 없음 | 키 발급(`MULTI_AFFILIATE_SETUP.md`) |
| `NO_PUBLIC_API` | 공식 상품 API 없음 | 대시보드 내보내기 → `crawlers/inbox/` |
| `BLOCKED` | 약관·robots 금지 | 사람이 화면에서 확인 |
| `ERROR` | 호출 실패 | 원문 확인(우회하지 않음) |

## 동시 실행

네트워크마다 호스트가 달라 `ThreadPoolExecutor`로 병렬 실행한다. 같은 호스트
호출은 `RateLimiter`가 최소 간격(쿠팡 1.1s · 알리 1.0s · 트립 1.5s)으로 직렬화한다.
한 네트워크가 예외로 죽어도 나머지는 결과를 남긴다(그 실패는 `ERROR`로 기록).

## 산출물

- `crawlers/out/products_multi.json` — 통합 카탈로그(네트워크 상태·오퍼·비교·요율표)
- `crawlers/out/d1_links.sql` / `.json` — J-Hub `links` 표 적재용
- `crawlers/state/affiliate_multi.db` — 실행 이력·오퍼 조회용 SQLite

## 설정

- 요율·엔드포인트: `crawlers/config/affiliates.json`(값 + 확인일 + 근거)
- 키: 환경변수만 (`COUPANG_*`, `ALIEXPRESS_*`, `TRIP_*`)
- 올리브영 내보내기: `crawlers/inbox/oliveyoung/*.json|*.csv` (`OLIVEYOUNG_EXPORT_DIR`로 변경)

## 테스트

```bash
python -m unittest tests.test_crawlers -v     # 20건, 네트워크 없음 · 발행은 24건
```
서명 계산, 무키 시 무호출, 동시 실행 시간, 실패 격리, 비KRW 미환산, 슬러그 규칙, SQL 인용을 검증한다.
