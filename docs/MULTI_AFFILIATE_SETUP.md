<!-- 이 파일은 work/affiliate_ops/MULTI_AFFILIATE_SETUP.md 의 사본이다. 원본을 고치면 여기도 같이 맞춘다. -->

# 멀티 어필리에이트 가입·연결 절차 (쿠팡 · 올리브영 · 알리 · 트립닷컴)

확인일: **2026-11-30**. 요율·정산 조건은 플랫폼이 예고 없이 바꾸므로, 실제 결정 전에 각 사 화면에서 다시 확인한다.
이 문서는 "무엇을 가입해야 코드가 실제로 값을 받는지"와 "가입해도 코드가 받을 수 없는 것"을 구분해 적는다.

```
가입·키 → 환경변수 → multi_affiliate.py run → data/products_multi.json
                                          → out/MULTI_AFFILIATE_REPORT.md
                                          → out/d1_links.sql (J-Hub /go/ 적재)
```

---

## 0. 한눈에

| 네트워크 | 지금 상태 | 코드가 받는 경로 | 필요한 것 | 요율(확인값) |
|---|---|---|---|---|
| 쿠팡파트너스 | 가입 완료(ID `AF5341256`) · **최종 승인 전** | 공식 Open API(검색·베스트·딥링크) | 오픈 API 액세스 키 2개 | 카테고리별(대표 3%) |
| 올리브영 쇼핑 큐레이터 | 미가입 | **공식 상품 API 없음** → 대시보드 내보내기 | 큐레이터 가입 + 상품 링크 발급 | 직접 7% · 간접 3% |
| 알리익스프레스 어필리에이트 | 미가입 | 공식 Open Platform API | 앱 키·시크릿·Tracking ID | 카테고리 5~9% |
| 트립닷컴 제휴 | 미가입 | **제휴 계약 후 파트너 API 2.0만** | aid·sid·token·icode | 호텔 3~5% · 항공 0.9~1.5% |
| (참고) 아고다 파트너스 | 미가입 | 공식 가격 API 없음(링크만) | 파트너 승인 + Link Builder | 약 4~7% |

> 표의 "지금 상태"는 이 작업장에서 확인한 사실이다. 코드는 키가 없으면 **호출하지 않고 `NO_KEY`/`NO_PUBLIC_API`로 끝난다** — 빈 값을 가격처럼 만들지 않는다.

---

## 1. 쿠팡파트너스 — 공식 Open API

### 지금 상태
- 가입 완료: ID `AF5341256`. 등록 채널 7개(gisablog.pages.dev, blog.naver.com/secms, mrbjkim.tistory.com, bo09.tistory.com, youtube.com/@firstcstar, youtube.com/@gisaclub, instagram.com/gisaclub).
- **최종 승인 전**(누적 판매 15만 원 기준). 승인 전에는 링크 발급을 사람이 파트너스 화면에서만 한다는 원칙을 유지한다.
- **2026-11-30 쇼핑 단축 도메인 분리**: 발행 링크 기본 베이스를 `gisablog`가 아니라 **`https://go.blogreet.com/`** 로 바꿨다(`publish/job.py` 의 `SHOP_LINK_ORIGIN`). 위 등록 채널 목록에는 아직 `go.blogreet.com` 이 없으므로, 파트너스 **채널 관리**에 이 도메인을 추가해야 한다(미등록 채널의 실적 집계·심사 기준은 파트너스 약관에 따른다). 추가 전까지는 필요하면 `SHOP_LINK_ORIGIN=https://gisablog.pages.dev/go` 로 되돌려 발행할 수 있다.

### Open API 키 발급
1. https://partners.coupang.com 로그인 → **오픈 API 신청**(계정 메뉴).
2. `Access Key` / `Secret Key` 발급. Secret은 발급 화면에서만 보인다.
3. 초기 계정은 **시간당 호출이 매우 적다**(문서·사례 기준 10회 수준). 코드는 카테고리 1개·키워드 1개씩만 부르고, 호스트당 1.1초 간격을 지킨다.

### 연결
```bash
export COUPANG_ACCESS_KEY=...
export COUPANG_SECRET_KEY=...
export COUPANG_SUB_ID=AF5341256          # 정산 추적용(기본값으로 들어 있음)
python3 work/affiliate_ops/multi_affiliate.py run --network coupang --keyword 선크림
```

### 코드가 부르는 것 / 안 부르는 것
- 부름: `/v2/providers/affiliate_open_api/apis/openapi/v1/products/search`, `.../bestcategories/{categoryId}`, `.../deeplink`
- 안 부름: `coupang.com` 상품·검색 페이지(이용약관이 로봇·스크레이퍼 접근을 금지). 상품 페이지가 필요하면 딥링크 API로 만든 주소만 쓴다.
- 인증: `Authorization: CEA algorithm=HmacSHA256, access-key=…, signed-date=YYMMDDTHHMMSSZ, signature=HMAC-SHA256(secret, signed-date+METHOD+path+query)`

---

## 2. 올리브영 쇼핑 큐레이터 — 공식 API 없음

### 사실
- 프로그램: **올리브영 쇼핑 큐레이터**(2025-08-22 론칭). 고객 참여형 어필리에이트.
- 요율: 링크로 들어와 **추천 상품 구매 7%**, **다른 상품 구매 3%**. 클릭 후 **24시간 내** 구매만 인정(마지막 클릭 기준).
- 부스트 상품: 기본 7% + 상품별 추가 리워드(매월 변경).
- 정산: 첫 정산 누적 **5,000원** 이상, 이후 월 **1만 원** 이상. 신청은 매월 21일~말일, 지급은 **활동 월의 다음다음 달 15일**.
- **공식 상품/링크 API는 없다.** 링크는 앱/모바일웹 큐레이터 대시보드에서 상품별로 사람이 발급한다.
- 상품·랭킹 페이지 자동 수집은 약관이 금지한다 → 코드는 `oliveyoung.co.kr`을 호출하지 않는다.

### 가입
1. 올리브영 앱 설치·로그인.
2. **마이페이지 → 참여/리서치 → '큐레이터 활동으로 수익 얻기'** (또는 https://m.oliveyoung.co.kr/m/mtn/affiliate/apply → '큐레이터 활동 시작하기').
3. 약관 동의. 심사·팔로워 조건 없음. 가입 후 10일 내 카카오 알림톡 안내.
4. 대시보드 **상품 링크 생성** → 상품 검색 → 링크 생성/복사. 생성된 링크를 임의 수정하면 추적이 깨진다.
5. 첫 정산 때 활동 채널 목록·게시물 캡처를 요구하므로, 링크를 올린 글 주소를 따로 모아 둔다.

### 코드에 넣는 방법(내보내기)
`crawlers/inbox/oliveyoung/` 에 JSON 또는 CSV를 둔다(경로 변경: `OLIVEYOUNG_EXPORT_DIR`).

```json
{
  "schema": "oliveyoung.curator.export/1",
  "exported_at": "2026-12-01",
  "items": [
    {"product_id": "A0000000001", "name": "상품명", "price_krw": 18900,
     "category": "선케어", "affiliate_url": "https://...", "checked_at": "2026-12-01",
     "note": "부스트 7%+2%"}
  ]
}
```
CSV 헤더도 같다(`product_id,name,price_krw,category,affiliate_url,checked_at,note`).
`product_id·name·price_krw·affiliate_url·checked_at` 중 하나라도 비면 그 행은 **제외**하고 이유를 리포트에 남긴다.

### 표시 의무
게시물 서두에 다음 문구를 넣는다:
`이 포스팅은 올리브영 쇼핑 큐레이터 활동의 일환으로, 구매 시 일정 금액의 수수료를 제공받습니다.`

---

## 3. 알리익스프레스 어필리에이트 — 공식 API

### 사실
- 가입: **AliExpress Portals**(https://portals.aliexpress.com) → 어필리에이트 가입 → **Open Platform**(https://open.aliexpress.com)에서 앱 생성.
- 발급값 3개: `App Key`, `App Secret`(앱 생성 시 1회 표시), `Tracking ID`(포털 > Account > Tracking IDs).
- 요율: 카테고리별 **5~9%**(예: 의류 9%, 홈 8%, 뷰티 7%). 응답에 `commission_rate`가 오면 그 값을 우선한다.
- API: `https://api-sg.aliexpress.com/sync`, `aliexpress.affiliate.product.query`, `aliexpress.affiliate.link.generate`.
- 정산 주기·최소 지급액은 포털 화면 기준으로 확인해야 한다(이 문서에서 확정하지 않음).

### 연결
```bash
export ALIEXPRESS_APP_KEY=...
export ALIEXPRESS_APP_SECRET=...
export ALIEXPRESS_TRACKING_ID=...
python3 work/affiliate_ops/multi_affiliate.py run --network aliexpress --keyword 선크림
```

### 코드 동작
- 서명: `MD5(app_secret + (key+value 를 키 정렬해 이어붙임) + app_secret)` 대문자.
- `target_currency=KRW`, `ship_to_country=KR`, `target_language=KO`, 가격 오름차순.
- 응답 통화가 KRW가 아니면 **원화로 환산하지 않는다**(환율 추정 금지) → `price_krw=null`로 두고 비교표에서 제외, 이유를 notes에 남긴다.

---

## 4. 트립닷컴 제휴 — 가입만으로는 가격 API가 없다

### 사실
- 제휴 프로그램: https://kr.trip.com/partners/index — CPS. 호텔 **3~5%**(스타터 3% → 엘리트 5%), 항공 **0.9~1.5%**, 투어 2.4~4%, 렌터카 3~5%.
- 쿠키: 웹 30일, 앱 7일. 최소 정산 **USD 200**(미달 시 이월). 정산은 여행 완료(투숙) 기준.
- 가입: 이메일 가입 → 제휴 유형 **CPS** → 블로그/SNS URL → 정산 계좌(영문)·세금 정보 → 승인 2~5일. 초대코드는 비워 둔다(담당자용).
- **가격 API는 제휴 계약 후 별도 발급**이다. Trip Partner API 2.0(https://apidoc.trip.com/apidoc)은 `aid·sid·token·icode`가 필요하고, token은 파트너용 데모 코드로 생성한다(이 저장소는 생성하지 않는다).
- `trip.com/robots.txt`는 호텔 상세·API 경로를 Disallow → 페이지 수집은 하지 않는다.

### 연결(파트너 API 자격증명을 받은 뒤)
```bash
export TRIP_AID=...        # AllianceID
export TRIP_SID=...
export TRIP_TOKEN=...      # 파트너 데모 코드로 생성한 값(만료 주의)
export TRIP_ICODE=...
python3 work/affiliate_ops/multi_affiliate.py run --network tripcom \
  --hotel-id 996317 --checkin 2026-12-10 --checkout 2026-12-11
```
- 자격증명이 없으면 `NO_KEY`, 있어도 호텔 ID·날짜가 없으면 호출하지 않고 그 사실을 남긴다.
- 응답 형식은 실키 첫 호출에서 확인해야 한다. 가격 필드를 못 찾으면 **ERROR로 끝나고 값을 만들지 않는다**.

### (참고) 아고다
- https://partners.agoda.com — 파트너 승인 후 Link Builder로 추적 링크 생성. 수수료 약 4~7%, 최소 정산 USD 200.
- 공개 가격 API는 없다(엔터프라이즈 파트너 한정). 링크만 필요하면 `alias` 설정으로 deeplink를 붙이는 방식을 쓴다.

---

## 5. 환경변수 한 표

| 변수 | 쓰는 곳 | 없을 때 |
|---|---|---|
| `COUPANG_ACCESS_KEY` / `COUPANG_SECRET_KEY` / `COUPANG_SUB_ID` | 쿠팡 Open API | `NO_KEY` |
| `OLIVEYOUNG_EXPORT_DIR` | 큐레이터 내보내기 경로 | `crawlers/inbox/oliveyoung` |
| `ALIEXPRESS_APP_KEY` / `ALIEXPRESS_APP_SECRET` / `ALIEXPRESS_TRACKING_ID` | 알리 API | `NO_KEY` |
| `TRIP_AID` / `TRIP_SID` / `TRIP_TOKEN` / `TRIP_ICODE` | 트립 파트너 API | `NO_KEY` |
| `DASH_URL` / `DASH_PIN` | J-Hub 링크 API 등록(선택) | SQL 파일만 생성 |
| `CRAWLERS_DB` | SQLite 경로 | `crawlers/state/affiliate_multi.db` |

키는 `.env`(gitignore 대상)나 셸 환경변수로만 넣는다. 저장소·로그에 키를 쓰지 않는다(`redact()`가 앞3·뒤2만 남긴다).

---

## 6. J-Hub `/go/` 적재

`multi_affiliate.py d1` 이 만드는 SQL은 gisablog의 `links` 표 규칙(`slug ^[a-z0-9][a-z0-9-]{1,40}$`)에 맞춰져 있다.

```bash
python3 work/affiliate_ops/multi_affiliate.py d1
cd repos/gisablog
npx wrangler d1 execute <DB_NAME> --file=../../work/affiliate_ops/out/d1_links.sql --remote
# 또는 DASH_URL·DASH_PIN 이 있으면: multi_affiliate.py d1 --push-api (엔진 CLI 기준)
```
슬러그는 `cp-`(쿠팡) `oy-`(올리브영) `ae-`(알리) `tr-`(트립) 접두어를 쓴다. 같은 상품명이 여러 개면 `-2`, `-3`이 붙는다.

---

## 7. 하지 않는 것 (코드가 거부하는 것)

| 대상 | 이유 |
|---|---|
| 쿠팡 상품·검색 페이지 | 쿠팡파트너스 이용약관: 로봇·스크레이퍼 접근 금지 |
| 올리브영 상품·랭킹 페이지 | 약관상 자동 수집 금지(공식 API 없음) |
| 알리 상품 페이지 HTML | Open API가 있는데 페이지를 긁을 이유가 없음 |
| 트립닷컴 호텔 상세 | robots.txt Disallow |
| 리뷰·후기 본문 | 복제 금지(스펙·가격·링크만) |
| 차단 우회(프록시·캡차·세션 재사용) | 차단은 '멈춤' 신호로 기록하고 끝낸다 |

---

## 8. 확인 체크리스트 (가입 직후)

- [ ] 쿠팡 최종 승인 여부와 오픈 API 키 2개 발급
- [ ] 올리브영 큐레이터 가입 + 상품 링크 1개 발급 → 내보내기 형식으로 저장
- [ ] 알리 포털 가입 + Open Platform 앱 + Tracking ID
- [ ] 트립닷컴 제휴 승인 + (필요 시) 파트너 API 문의
- [ ] 각 플랫폼 정산 최소액·지급일을 화면에서 재확인(이 문서의 수치는 2026-11-30 확인값)
- [ ] 가격·요율 기준일을 콘텐츠에 표기하는 규칙 유지(7일 초과 시 재확인)
