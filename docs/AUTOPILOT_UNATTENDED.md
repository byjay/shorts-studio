# 무인 자동화 — 크롤링 → 대본 → 더빙/BGM → 렌더 → 저장 → 발행

2026-12-01 기준 구현 상태. 이 문서는 **어느 단계가 자동이고, 어디서 멈추는지**를 숨기지 않는다.

## 한 줄 구조

```
상품 DB/크롤러 ──①──> 대본·후킹·리뷰정리 ──②──> 내 목소리 + BGM ──③──> 렌더·QA ──④──>
R2/창고 저장 ──⑤──> 채널 발행(매크로) ──⑥──> J-Hub 상태·발행 원장
        └── 공장 큐(Cloudflare Worker/D1) ──> dashboard 「발행 채널·사람 할 일」 카드
```

## 단계별 진입점

| 단계 | 명령/코드 | 자동 판정 |
|---|---|---|
| ① 크롤링 | `python -m crawlers run --limit 5` · `tools/factory_auto.py` | 키 없으면 기존 DB 재사용(사실 기록) |
| ② 대본 | `studio/tiers.py` (Claude → 제미나이 네온 → 플래시 API) + `studio/script_rules.py` v5(리뷰 기반 4단) | 룰 위반은 `script_engine.repair` 로 기계 교정, 그래도 실패면 4단 템플릿 |
| ③ 더빙 | `studio/voice` (복제 엔진) · 없으면 edge-tts 폴백 | `voice_engine` 필드에 실제 엔진명 |
| ③ BGM | `studio/audio_bed.py` (duck -14 LUFS) | 렌더러가 항상 믹싱 |
| ④ 렌더 | `tools/render_items.py` · `tools/factory_auto.py` | QA 10항목 통과분만 `video` 채움 |
| ⑤ 저장 | `studio/r2.py` → R2, 없으면 `state/factory/warehouse/` | `storage.store` = r2/warehouse/none |
| ⑥ 발행 | `tools/full_macro.py` · `publish/orchestrator.py` | 채널별 OK/UNCONFIRMED/SKIPPED, 인스타는 checkpoint skip |
| 큐 | Worker `/api/factory/episodes`, `/api/factory/queue`, `/api/factory/run` | D1 `shorts`/`scenes` 표 |
| 순환 | `.github/workflows/factory.yml` (3시간) · Worker cron `AUTO_FACTORY=true` | scripted 큐가 비면 디스패치 |

## 3층 엔진 (존 님 확정 #9557)

1. **기본 생성·개발·핵심 처리** — Claude Ultra API (`work/.secrets/anthropic-ultra.env` 또는 `ANTHROPIC_API_KEY`)
2. **온라인 검증** — 제미나이 네온 웹 Pro 좌석(`designssir` u/8, `cstarfirst` u/7)
3. **보조·대량 연동** — 플래시 무료 API 풀(`designssir2~5`, `cstarfirst`)

`studio/tiers.py` 가 이 순서를 고정하고, `status()` 가 J-Hub `pipeline_status.json` 의 `engine_tiers` 로 표시된다.
윗층이 없으면 아래층으로 내려가고, 결과의 `tier`(primary/verify/bulk)를 그대로 남긴다.

## 채널 매크로 (공식 API 없음/토큰 미등록)

| 채널 | 방식 | 기본 동작 |
|---|---|---|
| `youtube_studio` | 스튜디오 웹 세션 | 업로드·예약·태그·설명·AI 고지, draft=비공개 |
| `threads_web` | threads.com 세션 | 글+영상 첨부, draft 는 게시하지 않음 |
| `naver_clip` · `naver_blog` | NAVER 세션 | draft=임시저장, live 만 등록 |
| `tistory` | 카카오 세션 | draft=비공개 발행 |
| `instagram` | — | **checkpoint: 항상 SKIPPED** + human_tasks |
| `youtube` · `threads` · `instagram`(API) | 공식 API | 토큰 있으면 1순위 |

1회 로그인 저장: `python publish_all.py session export --channel youtube_studio` (외 `threads`·`naver_clip`·`tistory`).

## 링크 반영 2경로

- `DASH_URL` + `DASH_PIN` → `POST /api/dash/links` (D1 즉시)
- 없으면 `repos/gisablog/blog/dash/data/snapshot.json` 의 `links` 병합 → 커밋·푸시 (Worker `/go/:slug` 스냅샷 폴백, 배포 후 열림)

## 배포 전 필요한 것 (이 좌석에서 불가)

- Cloudflare API 토큰 부재 → `wrangler deploy`, D1 생성, R2 버킷 생성, 커스텀 도메인 부착 불가. 코드·`wrangler.toml` 바인딩은 완성.
- 실제 게시는 각 채널 저장 세션이 필요(사람 1회 로그인). 이 좌석은 세션 저장이 되지 않는다.
- 복제 목소리 엔진(CrispASR/CosyVoice)은 모델·바이너리가 없어 edge-tts 폴백으로 검증했다. 모델이 있는 러너에서는 자동으로 복제 엔진을 쓴다.

## 실측 검증 (2026-12-01 01:2x~01:3x KST)

| 항목 | 결과 |
|---|---|
| 파이프라인 7단계 | `products→content→render→links→publish→sync→review`, J-Hub에 7단계·3층 엔진·발행 채널 9개·사람 할 일 표시 확인 |
| 링크 무인 반영 | D1 PIN 없음 → `snapshot.json` 병합(파이프라인 2건 + 공장 2건) → gisablog 커밋·푸시 → `/go/cp-…` 302 확인 |
| Claude 대본 | `tier=primary`, v5 4단(훅·리뷰강점·솔직+타깃·CTA) 교정 후 통과(28초) |
| 더빙 | `EdgeEngine` (복제 엔진 미설치 → 폴백, 필드에 표기) |
| BGM | `studio.audio_bed` 자동 믹싱(음성 덕킹, -14 LUFS) |
| 렌더·QA | 1080x1920·30fps·-14 LUFS 통과(15.6s 검증, 공장 1편 275.9s) |
| 저장 | R2 미설정 → `state/factory/warehouse/<slug>/` |
| 발행 | dry: 드라이 3 · 사람필요 4 · checkpoint skip 2 · 실패 0 |
| 사진 | DB에 이미지 URL 없음 → 카드 폴백. 다운로드 경로는 공개 이미지로 실측 성공(600x600 → 카드 합성 445KB) |
| CF rotation API | 라이브 200 · 프리플라이트 204(CORS) · `state=blocked/pro_pool_unregistered` · `last_used` epoch 초 확인 |

### 남은 실제 차단

1. **상품 실물 사진**: `work/product_db_1000` 은 `image_path` 가 설명 문자열이고 URL 이 없다. 쿠팡 파트너스 키로
   `crawlers run` 을 돌려 `image_url` 을 채우거나 `--photo-dir` 로 사진을 넣으면 자동으로 사진 배경이 된다.
2. **복제 목소리**: CrispASR/CosyVoice 모델·바이너리가 이 좌석에 없다(`voice_clone.py doctor` → EdgeEngine). 러너에 모델을 넣으면 자동 전환.
3. **R2·Cloudflare 배포**: 토큰 없음. `wrangler.toml`·Worker 코드·factory API·workflow 는 완성, 배포만 남음.
   특히 `.github/workflows/factory.yml` 은 GitHub App 에 workflows 권한이 없어 푸시에서 제외됐다 → 사람이 추가하거나 권한 부여 필요.
4. **실제 게시**: 채널 세션(1회 로그인) 필요. 현재 `publish_all.py channels` 는 전부 `NEEDS_SESSION`/`NEEDS_CONFIG`.
