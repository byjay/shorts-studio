# Shorts Studio — 힉스필드급 쇼츠 제작 앱 설계서

기준일 2026-11-30 · 대상 채널 기사클럽(`@gisaclub`) · 1차 과제 = 기사클럽 장점 총망라 10편
작성: 설계·프로토타이핑 서브에이전트 · 지시: 존 님(`@john96`)

> 이 문서는 **조사로 확인된 사실**과 **설계 판단**, **아직 검증하지 못한 것**을 구분해서 적는다.
> 모든 무료 한도·가격·API 기능에는 확인 날짜와 공식 URL이 붙어 있고, 원문 인용은 `docs/RESEARCH_SOURCES.md`에 있다.
> 계산으로 낸 값(예: 이미지 1장당 뉴런)은 "계산"이라고 표시했다.

---

## 0. 한눈에

> **이 문서는 설계서이고, 배포·실행은 [`README.md`](README.md) 를 따른다.**
> 저장소 구조는 설계(§3·§8)를 그대로 옮긴 것이다: 통제면은 `worker.js`+D1+R2(Actions 디스패치),
> 렌더면은 `studio/`+`.github/workflows/render-shorts.yml`, 화면은 `web/`.
> 설계와 다른 곳은 하나뿐이다 — 영상 저장을 R2 로 옮기면서 렌더 결과 보고가
> `POST /api/jobs/report` 한 번으로 정리됐다(§3.1 의 ⑦).

**결론부터.** 지금 필요한 것은 "영상 생성 AI를 붙인 앱"이 아니라 **카메라가 움직이는 정지 이미지 + 화면 캡처 + 나레이션 + 타이포를, 사람 손 없이 하루 2편씩 찍어내는 결정적 파이프라인**이다. 힉스필드가 비싼 이유는 모델이 아니라 *프리셋으로 굴러가는 연출 문법*이고, 그 문법은 ffmpeg와 PIL로 재현된다. 이 환경에서 이미 20편을 그렇게 만들었고, 이번에 그 위에 (1) 카메라 프리셋 엔진, (2) 사실 근거 게이트, (3) D1 로그 원장, (4) 10편 파일럿 설계를 얹었다.

| 항목 | 결정 | 근거 |
|---|---|---|
| 렌더 엔진 | **PIL + FFmpeg(결정적, 로컬/Actions)** | 이 환경에 node 없음 → Remotion 불가. 실사+타이포 20편이 같은 방식으로 완성됨 |
| 영상 생성 API | **기본 0원 경로(정지 이미지+모션)**, 히어로 컷만 선택적으로 Omni Flash | Omni Flash 무료 티어 없음, 720p 초당 $0.07 (계산: 12초 1컷 ≈ $0.84) |
| 이미지 | 사진은 사전 제작 자산 재사용, 신규는 `images` CLI 또는 Workers AI flux-1-schnell(무료 10,000 뉴런/일) | Gemini 이미지 모델은 무료 티어 없음(가격표 확인) |
| 나레이션 | **Gemini 3.8 Flash TTS(무료 티어)** 주, edge-tts 폴백 | TTS는 입·출력 모두 Free tier "Free of charge" |
| 대본 | Gemini 3.1 Flash-Lite 1콜/편 + **claim-ID 게이트** | 무료 티어, 문장마다 근거 ID 요구 → 환각을 프롬프트가 아니라 검증기로 막음 |
| 통제면 | Cloudflare Worker + D1 + Cron + Queue | 무료 한도 내(읽기 5M행/일, 쓰기 10만행/일) |
| 렌더면 | **GitHub Actions(공개 저장소 = 무료 러너)** + R2 | Workers는 ffmpeg·장시간 CPU 불가 |
| 로그 | 모든 단계·API·게시를 D1 7개 테이블에 | 존 님 지시 "모든 대화 모든 작업 로그는 기록" |

**이번에 실제로 만든 것(동작 확인)**

- `studio/keys.py` — 프로젝트(계정) 단위 쿼터 원장, 역할별 라우팅, 429 쿨다운 (테스트 6/6 통과)
- `studio/ledger.py` — D1과 같은 스키마로 로컬 기록 (테스트 3/3 통과)
- `studio/plan.py` — 10편 기획 검증(금지어·근거·길이) → `pilot/plan.json`, `pilot/plan.sql` (10편/46장면/15.4~17.8초, SQLite 로드 성공)
- `studio/pipeline.py` — **파일럿 1편 실제 완성**: `out/gisa-01-commute/gisa-01-commute.mp4` (15.6초, 나레이션·자막·앱 화면·모션·믹스, QA 10/10 통과, 렌더 1편 약 2분)
- `studio/motion.py` + `studio/render_demo.py` — 카메라 프리셋 3종을 실제 렌더 → `out/demo_motion.mp4` (6.13초, 1080×1920, 30fps, H.264 High, AAC 44.1k 스테레오, **-14.7 LUFS**, TP -0.9 dBTP)
- `studio/qa.py` — 납품 검사 10항목; 기존 20편 샘플도 통과
- `pilot/claims.json` — 기사클럽에서 **실측한 사실 14개 + 금지 문구 26개**

---

## 1. "힉스필드급"을 여섯 층으로 분해한다

힉스필드의 실제 제품을 보면(2026-11-30 확인): **Shorts Studio**(트렌딩 쇼츠를 내 캐릭터·목소리·스타일로 재현), **Genjutsu 프리셋**(움직임을 가져와 다른 인물·장소·제품으로 재조합), **Editing Room**(촬영된 영상의 앵글·조명·카메라 변경), MAGI-2 1080p. 즉 "좋은 모델"보다 **재사용 가능한 연출 프리셋 + 일관성**이 상품의 본체다.

그래서 우리 앱도 모델이 아니라 아래 여섯 층을 프리셋 데이터로 관리한다.

| 층 | 힉스필드에서 보이는 것 | 우리 구현(전부 무료 도구) | 이번 구현 상태 |
|---|---|---|---|
| 1. 카메라 | 프리셋 카메라 무브, 크래시 줌, 돌리 | `motion.py` `PRESETS` 7종: push_in/pull_out/crash_zoom/whip_pan/dolly_right/parallax_u/handheld — 어파인 + 셔터 서브프레임 3장 평균(모션블러). **2026-12-01 3D**: `studio/cam3d.py` 가 평면별 호모그래피 워프로 제품 카드(깊이 1400px)와 배경(4200px)을 따로 찍는다 — 카메라가 돌면 카드에 진짜 원근(사다리꼴)이 생기고 배경은 1/3 속도로 패럴랙스 | ✅ 렌더 검증 |
| 2. 장면 문법 | 프리셋 전환, 리듬 컷 | 0.24초 크로스페이드 + 휩/크래시 전환, BPM 그리드에 컷 정렬 | ✅ 3장면 검증 |
| 3. 타이포 | 키네틱 타이포, 자막 | Pretendard Black/Bold, 단어 단위 리빌(p에 동기), 액센트 바 성장, 하단 안전영역 1,462px 준수. **2026-12-01 황금비 존**: 상단(110~412) 헤드라인 54~64px·2줄 / 중앙(430~1330) 제품 카드만 / 하단(1360~) 자막 44~50px·2줄 — 글자가 카드를 1px도 덮지 않는다(`motion.TOP_ZONE`·`presets.product_studio`·`tests/test_typo_layout.py`) | ✅ |
| 4. 오디오 | 보이스·SFX·BGM 자동 믹싱 | Gemini TTS(스타일 태그) / edge-tts 폴백, `audio.py`의 자체 합성 BGM(샘플 0개, 저작권 안전), whoosh/tick SFX, ducking, -14 LUFS | ✅ (BGM/SFX/라우드니스 검증, TTS는 키 필요) |
| 5. 그레인·광학 | 필름 룩 | 비네트, 미세 그레인, 대비 1.045, 타입존 스크림 | ✅ |
| 6. 일관성 | 캐릭터·제품 고정 | 팔레트·폰트·로고·타이포 그리드·프리셋 ID를 `brand.json` 하나로 고정 (파일럿은 캐릭터 없이 앱 화면이 주인공) | ⏳ 설계 |

렌더 시간(2026-12-01 실측, 2코어): 1080×1920 한 프레임 = 2D 0.35 s / 3D+35mm full 0.79 s → 28초 편 1프로세스 11분. 프레임이 `f` 의 순수 함수라는 점을 써서 `tools/render_parallel.py` 가 구간을 나눠 2프로세스로 그리고(4구간 × 2병렬), `studio.pipeline.concat_segments` 가 오디오를 붙여 합친다 — 같은 결과로 7분.

**의도적으로 안 하는 것**: 립싱크·3D 캐릭터. (a) 한국어 립싱크는 무료 오픈소스 품질이 광고 수준에 못 미치고, (b) 기사클럽 광고의 설득력은 캐릭터가 아니라 **실제 앱 화면**에서 나오며, (c) 존 님이 11-29 "캐릭터 빼고 깔끔한 광고 톤"으로 이미 방향을 정했다.

---

## 2. 무료·체험 API 검증 매트릭스 (2026-11-30 확인)

### 2.1 텍스트·대본

| 서비스/모델 | 무료 티어 | 유료 환산 | 한도·주의 | 판정 |
|---|---|---|---|---|
| Gemini API `gemini-3.1-flash-lite` | **있음** (입·출력 "Free of charge") | $0.25 / $1.50 per 1M | 무료 등급 콘텐츠는 구글 제품 개선에 사용됨 | ✅ 대본 주력 |
| Gemini API `gemini-3-flash-preview` | 있음 | $0.50 / $3.00 | 프리뷰 | ⭕ 대안 |
| Gemini API `gemini-3.8-flash` | 표에 무료가 명시되지 않음(유료 중심) | — | — | ✖ 판단 보류 |
| Gemini 4 계열(Carbon/Argon/Neon/Hydrogen) | **없음**("Not available on the Free tier") | $2~$4 / $10~$20 | — | ✖ |
| Workers AI `@cf/google/gemma-4-26b-a4b-it` 등 | 10,000 뉴런/일 | $0.011/1k 뉴런 | UTC 00:00 리셋 | ⭕ 보조(오프라인 분류·검수) |

**핵심 사실 1 — 한도는 프로젝트 단위다.** 공식 문서: "Rate limits are applied per project, not per API key." 같은 프로젝트에서 키를 여러 개 만들어도 한도가 늘지 않는다. RPD는 태평양시간 자정 리셋.

**핵심 사실 2 — 우회는 약관 위반이다.** Google APIs ToS §2(d): "You agree to, and will not attempt to circumvent, such limitations documented with each API." → 여러 계정을 돌려 한도를 곱하는 설계는 문언상 위반이다. §7.3에 대안을 적었다.

### 2.2 이미지

| 서비스/모델 | 무료 티어 | 유료 가격 | 비고 |
|---|---|---|---|
| Gemini `gemini-nano-banana-2.1` | 없음 (AI Studio에서만 시험 가능) | $30/1M 이미지 토큰 = **1K당 $0.0336** | 텍스트 렌더·일관성 우수 |
| Gemini `gemini-3.1-flash-image` | 없음 (AI Studio 시험) | 1K당 $0.067 | |
| Gemini `gemini-3.1-flash-lite-image` | 없음 | 1K당 $0.0336 | |
| **Workers AI flux-1-schnell** | **있음** 10,000 뉴런/일 | 512 타일당 4.8 + 스텝당 9.6 뉴런 | 1024² 4스텝 ≈ 57.6 뉴런 = **약 173장/일 무료(계산)** |
| Workers AI leonardo lucid-origin | 같음 | 512 타일당 636 뉴런 | 1024² 1장 ≈ 2,544 뉴런 → 하루 3.9장(계산) |
| Replicate flux-schnell | 없음 | $3 / 1,000장 | |
| HuggingFace Inference | 없음(무료 계정 월 크레딧 0, PRO $2) | 프로바이더 종량 | |
| **`images` CLI(이 환경 내장)** | 설정·키 불필요 | — | v2 20편 사진이 이 경로 |

### 2.3 영상

| 서비스/모델 | 무료 티어 | 가격 | 스펙 |
|---|---|---|---|
| **Gemini Omni Flash `gemini-omni-1.2-flash`** | **없음** | $12/1M video 토큰 → 720p **$0.07/s**, 1080p $0.104/s, 4K $0.209/s | 3~15초, 24fps, 네이티브 오디오, 9:16 지원 |
| Genie 4 | 없음 | $17.50/1M → 약 $0.10/s | 24fps 실시간 월드 |
| Veo 3.1 preview | — | **2026-10-22 종료** | 마이그레이션: Omni Flash |
| Workers AI | 영상 모델 없음(가격표에 LLM/임베딩/이미지/오디오만) | — | — |
| Replicate wan-2.1-i2v | 없음 | 720p $0.25/s | |

→ **영상 생성은 "히어로 컷 1개"에만 쓰고, 나머지는 정지 이미지 + 카메라로 만든다.** 12초 1컷 ≈ $0.84, 10편이면 $8.4. 전부 생성하면 편당 $15 이상으로 뛴다.

### 2.4 음성

| 서비스 | 무료 | 스펙·주의 |
|---|---|---|
| **Gemini `gemini-3.8-flash-tts`** | **있음** (입·출력 모두 Free) | 24kHz 모노 WAV, `speech_metadata.style`로 감정·속도 지시, 인라인 태그(숨소리·웃음), 멀티스피커, 목소리 설계/복제 지원. 유료 시 오디오 10초당 $0.00225 |
| `gemini-3.8-flash-lite-tts` | 있음 | 10초당 $0.0015 |
| **edge-tts**(비공식) | 무료·키 불필요 | `ko-KR-SunHiNeural`, 단어 경계 이벤트 제공 → 자막 동기 쉬움. 단 Microsoft Edge 읽기 서비스에 의존(비공식, SLA 없음) |
| Workers AI melotts | — | **2026-11-20 deprecated** → 쓰지 않음 |
| Workers AI deepgram aura-1/2 | 한국어 미지원(영/서) | |

**설계 판단**: 기본은 Gemini TTS(합법 경로·스타일 제어), 장애·대량 백로그는 edge-tts 폴백. 두 경로 모두 쓰는 이유는 하나가 막혀도 하루 2편 스케줄이 멈추지 않게 하기 위해서다.

### 2.5 음악·SFX

| 경로 | 비용 | 라이선스 |
|---|---|---|
| 자체 합성(`ad_shorts_v2/audio.py`) | 0원 | 자체 생성, 샘플 없음 → 안전 |
| Pixabay | 0원 | 상업 사용·수정 허용, 저작자 표시 불필요(단독 재판매·상표 사용 금지) |
| Lyria 3.5 | $0.08/곡 | 무료 없음 |

### 2.6 그라운딩(NotebookLM 패턴)

- **Gemini Notebook API**(`notebook.googleapis.com/v1`)가 Public Preview로 열렸다: 노트북 생성/조회/공유, 소스 추가(웹·YouTube·텍스트·Markdown·PDF 등). **개인 Google 계정만** 되고 Workspace 계정은 아직 미지원.
- 그러나 **노트북에서 답을 꺼내는 기능("Retrieving information from a notebook")과 산출물 생성은 로드맵에 있고 아직 없다.** → 지금은 "소스 창고"로만 쓸 수 있다.
- 따라서 **우리 그라운딩은 자체 구현**한다: (1) 근거 파일을 `sources/`에 고정, (2) Gemini에 파일로 첨부, (3) 출력의 문장마다 근거 ID를 요구, (4) 검증기가 ID 없는 문장을 탈락. Notebook API는 소스 보관용으로 병행(선택).

### 2.7 실행 환경·플랫폼 한도

| 항목 | 확인된 한도 |
|---|---|
| Cloudflare Workers AI | 무료 10,000 뉴런/일, 초과 $0.011/1k 뉴런, UTC 00:00 리셋 |
| Cloudflare D1 (Free) | 읽기 500만 행/일, 쓰기 10만 행/일, 저장 5GB(DB당 500MB), DB 10개, 워커 호출당 쿼리 50개 |
| Cloudflare R2 (Free) | 저장 10GB-월, Class A 100만/월, Class B 1,000만/월, **송신료 무료** |
| GitHub Actions | **공개 저장소 표준 러너는 무료**(포함 사용량 차감 없음) |
| Remotion | 개인·3인 이하 회사 무료 / 그 이상 Company: 렌더당 $0.01·월 최소 $100 또는 좌석당 $25 |
| 이 작업 환경 | ffmpeg는 `imageio-ffmpeg`로 제공, **node/npm 없음**, Chromium은 Playwright로 설치 |

> **Remotion 판단**: 세스타가 12명 규모라면 Company 라이선스 대상이다(월 $100~). 게다가 이 환경엔 node가 없다. → **Remotion은 채택하지 않는다.** 대신 PIL/FFmpeg 렌더러를 쓰고, 훗날 웹 편집 UI가 필요해지면 그때 라이선스를 검토한다.

---

## 3. 아키텍처: 통제면 / 에이전트면 / 렌더면

```
                    ┌─────────────────────────── Cloudflare (무료 한도 내) ───────────────────────────┐
  John / 코리  ───▶ │ Pages: Shorts Studio 대시보드 (대기·검수·비용·실패)                              │
  (승인·지시)       │ Worker `studio-api`: REST + 승인 게이트 + 킬 스위치                              │
                    │ Cron: 07:00 편성 · 09:00/21:00 게시 · 10분마다 상태 수거                        │
                    │ D1: runs/steps/api_calls/shorts/scenes/claims/publishes/incidents               │
                    │ R2: 마스터 MP4, 캡처 PNG, 썸네일 (송신료 무료)                                  │
                    └───────────▲───────────────────────────────┬────────────────────────────────────┘
                                │ job JSON (R2/D1)              │ 로그 upsert (batch)
                    ┌───────────┴───────────────────────────────▼────────────────────────────────────┐
                    │ GitHub Actions (공개 저장소 = 무료 러너, 하루 2회 + 수동 dispatch)              │
                    │ ① source ─ ② writer ─ ③ visual ─ ④ audio ─ ⑤ render ─ ⑥ qa ─ ⑦ publish      │
                    │   각 단계는 "프롬프트 1개 + 결정적 코드"이고, 단계 사이는 JSON 파일로만 통신   │
                    └───────────┬────────────────────────────────────────────────────────────────────┘
                                │
                    ┌───────────▼───────────────┐   ┌──────────────────────────────┐
                    │ Gemini API (계정별 프로젝트)│   │ YouTube Data API (gisaclub) │
                    │ 3.1 Flash-Lite · 3.8 TTS   │   │ OAuth refresh token(비밀값) │
                    └───────────────────────────┘   └──────────────────────────────┘
```

**왜 렌더를 Workers에서 하지 않는가**: Workers는 요청당 CPU 예산이 짧고 ffmpeg 바이너리가 없다. 20편을 만든 실측 경로는 일반 CPU에서 PIL 프레임 합성 → x264 인코딩이다. GitHub Actions 공개 저장소는 무료이고, 17초 영상 1편 인코딩은 분 단위다. **통제는 Cloudflare, 일은 Actions**가 무료로 가장 멀리 간다.

**왜 큐가 D1인가**: 하루 2편 규모에서 Cloudflare Queues는 과하다. `runs/status` + Cron 폴링이면 충분하고, 전부 D1에 남아 감시·보고가 쉬워진다. 편수가 주 100편을 넘으면 그때 Queues로 승격한다.

### 3.1 데이터 흐름(1편)

1. Cron이 `pilot/stories.json`에서 다음 각도 1개를 골라 `runs`(status=queued) 생성, 예산 0원/편 기록.
2. Actions 잡이 DRAFT를 받아 ①~⑦을 순서 실행. 각 단계는 `steps`에 1행, 외부 호출은 `api_calls`에 1행.
3. ⑥ QA가 10항목을 통과하지 못하면 `status=failed` + `incidents`(severity=stop) → 코리가 존 님께 보고. 자동 재시도는 1회만(같은 실패 반복 금지).
4. 승인 게이트가 `auto`면 ⑦이 YouTube에 업로드(공개), `required`면 `review`에서 멈추고 대시보드에 카드 생성.
5. 게시 결과 URL을 `publishes`에 기록하고, 다음 날 09:00 다이제스트가 하루 로그를 요약.

---

## 4. 멀티 에이전트 6역할 (입출력 계약)

원칙: **에이전트끼리 대화하지 않는다.** 파일(JSON)로만 주고받고, 프롬프트는 역할당 1개, 모델 호출은 편당 최대 2회(대본 1 + 검수 1)다.

| # | 역할 | 입력 | 출력 | 모델/도구 | 토큰 예산(편) |
|---|---|---|---|---|---|
| ① | **Source** 소스 수집·근거 | `sources/manifest.json`, 라이브 API 스냅샷, 캡처 PNG | `claims.json` 갱신(사실 ID·출처·검증일) | 코드 + Workers AI(분류, 선택) | 0~2k |
| ② | **Writer** 훅·대본 | claim 목록, 각도 1개, 브랜드 보이스 | `{hook, lines[{text, claim_ids}], cta}` JSON | Gemini 3.1 Flash-Lite | 2k in / 1k out |
| ③ | **Visual** 캡처·연출 | 대본, `presets.json`, 자산 목록 | `scenes[]`(kind/asset/motion/onscreen/sfx) | 코드 규칙 + 필요시 Gemini 1콜 | 0~1.5k |
| ④ | **Audio** 나레이션·믹스 | 대본, voice 프리셋 | wav + srt + mixing decision | Gemini TTS / edge-tts | 0 (TTS는 토큰 아님) |
| ⑤ | **Render** 조립·인코딩 | 씬 DSL + 자산 | MP4(1080×1920/30fps/H.264 High/AAC 44.1k) | PIL + FFmpeg | 0 |
| ⑥ | **QA** 납품 검사 | MP4 + 대본 + claim | `qa_checks`, 실패 사유 | `studio/qa.py` (+ 필요시 Gemini 판정 1콜) | 0~1k |
| ⑦ | **Publisher** 게시·기록 | MP4, 메타데이터 | YouTube URL, `publishes` | YouTube Data API | 0 |

**Writer 시스템 프롬프트(그대로 쓸 수 있는 형태)**

```
너는 기사클럽 15~25초 세로 광고의 카피라이터다.
규칙:
1) 아래 FACTS에 있는 문장만 사실로 쓸 수 있다. FACTS에 없는 수치·기능·가격·후기는 쓰지 않는다.
2) 각 문장은 {"text": "...", "claim_ids": ["C1", ...]} 형태로 내고, 근거가 없으면 그 문장을 버린다.
3) 한 문장은 25자 이내, 전체 4~6문장, 마지막은 행동 유도(CTA) 1문장.
4) 금지어: {BANNED}
5) 출력은 JSON 하나. 설명 문장 없이.
출력 스키마: {"hook": str, "lines": [{"text": str, "claim_ids": [str]}], "cta": str}
```

검증기(`studio/plan.py`의 `validate`)가 4가지를 기계적으로 확인한다: 금지어 0건, 모든 문장에 claim ID, 길이 15~59초, 장면 4개 이상. **환각은 프롬프트로 부탁하는 게 아니라 출력 단계에서 차단한다.**

**렌더 실측**: 15.6초 1편(약 590프레임)이 이 환경에서 **약 2분**(PIL 프레임 합성 + x264 medium). GitHub Actions 표준 러너도 비슷하므로 하루 2편은 여유롭고, 20편 배치는 40분 안팎이다.

---

## 5. 토큰 최소화 설계

존 님 지시("넌 토큰 최소화하고 스크립트화해")를 구조로 옮긴 것.

1. **LLM은 결정을 못 내릴 때만 부른다.** 카메라 프리셋, 컷 길이, 타이포 위치, 볼륨, 인코딩 파라미터는 전부 표에서 고른다. 모델이 관여하는 건 "무슨 말을 할지"뿐.
2. **편당 1콜(temperature 0.7, max 800토큰), 결과는 해시 캐시.** `prompt_hash`가 같으면 D1/파일 캐시에서 꺼낸다. 재렌더는 0토큰.
3. **claim-ID 게이트.** 근거 ID가 없는 문장은 모델이 쓴 그대로 버린다 → 재생성 루프가 없다(재시도가 토큰을 가장 많이 먹는다).
4. **템플릿 슬롯.** 10편이 각도만 다르고 구조가 같다(훅 → 문제 → 화면 증거 → 해설 → CTA). 모델에게 매번 "구조를 만들어줘"라고 하지 않는다.
5. **검수는 코드로.** QA 10항목은 ffmpeg 측정값이라 토큰 0. 사람이 봐야 할 것(오탈자·맥락)만 마지막 1콜.

토큰 회계(계산, 무료 티어면 0원): 편당 입력 2,000 + 출력 1,000 = 3,000토큰 → 하루 2편 6,000토큰. 3.1 Flash-Lite 유료 단가($0.25/$1.50 per 1M)로도 **편당 약 $0.002**, 월 60편 $0.12 수준. 병목은 토큰이 아니라 이미지·영상 단가다.

---

## 6. 씬 DSL과 프리셋

쇼츠 1편은 아래 JSON 하나로 완전히 결정된다(재현 가능·diff 가능·캐시 가능). 실제 예시는 `pilot/stories.json`.

```json
{
  "id": "gisa-03-cbt",
  "hook": "실전처럼 풀어봤습니까?",
  "scenes": [
    {"kind": "still",   "asset": "photo:exam_room.png", "motion": "crash_zoom",
     "line": "실전처럼 풀어봤습니까?", "onscreen": "실전처럼", "sfx": "room_tone"},
    {"kind": "route",   "asset": "route:#/quiz/elec_industrial/2020-1?mode=cbt",
     "motion": "screen_scroll", "line": "CBT 모의고사는 150분 타이머로 시작합니다.",
     "onscreen": "150분 타이머", "sfx": "clock_tick"},
    {"kind": "capture", "asset": "cap:elec_industrial/017_q1_00_stem.png",
     "motion": "handheld", "line": "답은 제출할 때까지 숨겨집니다.",
     "onscreen": "제출까지 정답 숨김", "sfx": "lock"}
  ]
}
```

`kind` 3종이 곧 연출 규칙이다.

| kind | 무엇을 보여주나 | 레이아웃 | 카메라 |
|---|---|---|---|
| `still` | 분위기·페르소나 실사 | 풀블리드 + 하단 1/3 타입 | 오버스캔 1.14, 프리셋 자유 |
| `capture` | 앱 화면(증거) | **화면 56% 폭, 상단 4.5% 위치, 하단 카피 밴드** | 오버스캔 1.02, 약한 푸시만 |
| `cap` | 위와 같은 앱 캡처(스토리보드 별칭) | 동일 | 동일 |
| `route` | 라이브 앱 실시간 캡처 | `capture`와 동일(캡처 시점에 생성) | 동일 |

**`capture` 레이아웃이 중요한 이유**: 처음엔 앱 화면을 풀블리드로 깔았는데, 타입이 해설 텍스트를 덮어 "증거"가 사라졌다(이번에 렌더해 보고 고침). 제품 광고에서 화면은 주인공이므로, 화면은 56%로 줄여 상단에 앉히고 카피는 아래 밴드로 내린다. 이건 `motion.place_capture()`에 코드로 박아 두었다.

**화면에는 카메라를 세게 쓰지 않는다**: `crash_zoom`·`whip_pan`·`handheld`는 `capture`에서 자동으로 `push_in`으로 내려간다(`pipeline.screen_safe`). UI 글자가 읽히지 않으면 광고가 아니라 잡음이 된다. 같은 이유로 스크림은 화면이 끝나는 높이(64%)에서 시작해 카피 밴드만 어둡게 한다("기기 목업 위에 뿌연 검정을 덮는" 사고를 렌더로 확인하고 고침).

프리셋 목록(`motion.PRESETS`, 이름만 쓰면 된다): `push_in`, `pull_out`, `crash_zoom`, `whip_pan`, `dolly_right`, `parallax_u`, `handheld`. 전환은 0.24초 크로스페이드 + 컷 지점 whoosh.

---

## 7. 기사클럽 1차 과제: 장점을 전부 담는 10편

### 7.1 사실 화이트리스트 (실측)

라이브 `https://gisa.codeb.app/api/manifest`(generatedAt 2026-11-29T23:15:11Z)와 `repos/gisa/assets/data/*/exams.json`이 **완전히 일치**하는 값만 쓴다.

| 사실 | 값 | 출처 |
|---|---|---|
| 종목 | 10종목 | manifest |
| 문항 | **17,121문항** | manifest + exams.json 합계 |
| 회차 | 205회차 | manifest |
| 무료 | **무료 7종목 전 회차 무료**(유료 3종목은 최신 회차 1개 전량 무료) | pricing·종목 배지 |
| 접근 | 로그인 없이 게스트로 전 화면 동작 | 라이브 클릭·캡처 |
| 즉시 채점 | 보기 누르면 바로 채점 + 해설 + 개념 힌트 | 라이브 화면 |
| CBT | 150분 타이머, 제출 후 일괄 채점, 과락 40 / 평균 60 표시 | 라이브 화면 |
| 오답 | 자동 저장 + 오답만 다시 풀기 | 라이브 화면 |
| 통계 | 정답률·연속 학습일·과목별 정답률(기기 저장) | 라이브 화면 |
| 무료량 | 하루 10문항(게스트 기준) | MY·회차 소개·manifest blockSize=10 |
| 보강 해설 | 468문항(전체의 2.7%) | manifest authoredQuestions |
| 미해결 | **해설 자리표시 3,731문항(21.8%)** | exams.json explanation |

**쓰면 안 되는 것(금지어 26개, `pilot/claims.json`)**: AI 튜터·볼트쌤, 왕초보, 합격예측, 과락 경보, 실기 완벽, 3,700+, 무가입·오프라인·개인정보 미수집, 가격(3,900/39,000/9,900), 무제한·평생, 수강생·평점·리뷰, 1위·최고·유일.

**특히**: (1) `17,121문항`은 라이브 실측이라 써도 되지만, 앱 소개 페이지의 옛 문구 `16,653문항`과 `3,700+`는 쓰지 않는다. (2) `468문항`은 "모든 문항에 자체 해설"로 읽히지 않게 쓰지 않는다(21.8%는 안내 문구). (3) 요금은 영상에 넣지 않는다(등록 킷이 가격 문구를 잠금).

### 7.2 10편 (모두 검증 통과: 15.4~17.8초, 총 167.2초, 46장면)

| # | id | 각도 | 훅 | 담는 장점 |
|---|---|---|---|---|
| 1 | gisa-01-commute | 출퇴근 20분 | 출퇴근 20분, 폰만 있으면 됩니다 | 게스트 바로 풀이 · 즉시 채점 · 하루 10문항 |
| 2 | gisa-02-d7 | D-7 벼락치기 | 시험까지 일주일. 뭐부터 풀어야 할까요? | 회차별 기출 · 빈출 토픽 · 10종목 17,121문항 |
| 3 | gisa-03-cbt | 실전 모의 | 실전처럼 풀어봤습니까? | 150분 타이머 · 제출 후 채점 · 과락 40/평균 60 |
| 4 | gisa-04-wrong | 오답 정리 | 틀린 문제, 그냥 넘기셨죠? | 오답노트 자동 저장 · 오답만 다시 |
| 5 | gisa-05-explain | 채점·해설 | 채점까지 기다릴 필요 없습니다 | 즉시 채점 · 해설 · 개념 힌트 3단 |
| 6 | gisa-06-free7 | 무료 개방 | 유료 결제부터 하라고요? | 무료 7종목 전 회차 · 로그인 없이 10문항 |
| 7 | gisa-07-stats | 성장 확인 | 공부한 만큼 늘고 있습니까? | 정답률·연속일·과목별 통계 |
| 8 | gisa-08-books | 문제집 대체 | 문제집 한 권, 들고 다니기 무겁지 않으세요? | 17,121문항·205회차·오답만 |
| 9 | gisa-09-subject | 5과목 구조 | 5과목, 어디서부터 손대야 할까요? | 과목·회차 구조 · 205회차 |
| 10 | gisa-10-ten-min | 습관 | 10분, 유튜브 대신 10문항 | 하루 10문항 · 게스트 · 오답노트 |

산출물: `pilot/plan.json`(전체 스토리보드), `pilot/plan.sql`(D1 시드), `pilot/claims.json`.

### 7.3 라이브 앱의 함정 — 캡처 금지 구역

선행 조사(`work/gisa_player_survey/REPORT.md`)에서 확인된 버그·금지 화면. 캡처 에이전트는 이 라우트를 **열지 않는다**(`claims.json.banned_capture_routes`).

| 금지 | 이유 |
|---|---|
| `#/info` (시험 정보 탭) | `data.latestTrends.slice is not a function` — 오류 화면이 나온다 |
| `/app-info/` | "AI 튜터(볼트쌤)", "개인정보를 수집하지 않습니다" 등 금지 문구가 있다 |
| 결과 화면의 특정 영역 | 과목별 성적 표가 겹쳐 보이는 렌더 버그(선행 조사 보고) |
| 도표 문항의 정답 노출 | 이미지에 정답 표시가 있는 문항 22% — 문제 화면 캡처 시 육안 확인 |

**존 님께 보고할 앱 결함(광고와 별개)**: ① `#/info` 크래시, ② 결과 화면 표 겹침, ③ 해설 자리표시 21.8%, ④ 도표 정답 노출. 광고를 돌리기 전에 ①②는 고치는 게 좋다 — 캡처가 곧 광고이기 때문.

---

## 8. D1 로그 규약 ("모든 작업 로그 기록")

스키마 전문: `db/schema.sql` (로컬 SQLite와 D1이 같은 파일을 쓴다).

| 테이블 | 무엇을 남기나 | 필수 규칙 |
|---|---|---|
| `runs` | 실행 1건(목적·승인모드·예산·상태) | 실패해도 행을 지우지 않는다 |
| `steps` | 에이전트/도구 동작 1건(입출력 요약, 토큰, ms) | **모든 단계가 최소 1행**, 실패는 status=fail + error |
| `api_calls` | 외부 호출 1건(제공자·계정·프로젝트·모델·HTTP·토큰·마이크로달러) | 무료 호출도 남긴다(쿼터 회계) |
| `shorts`/`scenes` | 편성과 씬 DSL | 게시 후엔 수정 금지(재현성) |
| `claims`/`claim_uses` | 사실과, 어느 문장이 어느 사실을 썼는지 | 문장↔근거 매핑이 감사 추적 |
| `renders`/`qa_checks` | 렌더 지문(fingerprint)과 검사 10항목 | 같은 지문이면 재렌더 금지(캐시) |
| `publishes` | 플랫폼·계정·외부 ID·URL·공개범위 | 실패도 1행 |
| `incidents` | 사람이 봐야 할 일(쿼터 소진·QA 실패·근거 없음) | severity=stop은 즉시 코리 보고 |

**감시·보고**: Worker Cron이 10분마다 (a) `status=running`이 2시간 넘은 런, (b) `incidents` 미해결, (c) 오늘 `api_calls` 실패율을 점검해 `incidents`에 올리고, 09:00 다이제스트가 코리에게 "어제 몇 편·비용·실패·다음 편성"을 넘긴다. **로그가 없으면 보고도 없다**는 규칙을 파이프라인에 박아 둔다(존 님의 저장소 관례: "출력 문구는 증거가 아니다").

---

## 9. 비용 시나리오 (하루 2편 = 월 60편)

| 항목 | 0원 경로 (권장 시작) | 생성 AI 경로 (품질 상한) |
|---|---|---|
| 대본 | Gemini Flash-Lite 무료 티어 = 0 | $0.12/월 |
| 나레이션 | Gemini 3.8 Flash TTS 무료 = 0 (폴백 edge-tts 0) | $0.00225/10초 × 20초 × 60 ≈ $0.27/월 |
| 이미지 | 기존 사진 재사용 + Workers AI flux(무료 한도) = 0 | Nano Banana 2.1 8장/편 → $0.27/편 ≈ $16/월 |
| 히어로 영상 컷 | 0 (정지+모션으로 대체) | Omni Flash 12초 1컷 $0.84 × 60 ≈ $50/월 |
| 렌더 | GitHub Actions 공개 저장소 = 0 | 동일 |
| 저장·로그 | R2 10GB·D1 5GB 무료 = 0 | 소폭 |
| **합계** | **0원** | **약 $67/월** |

판단: 시작은 0원 경로. 품질이 병목이 되는 지점(첫 3초 훅의 시각 충격)에만 히어로 컷을 쓰면 월 $10~20로 상한을 올릴 수 있다. **영상 생성은 "편당 1컷" 규칙을 코드로 강제**한다(`max_generated_clips_per_short=1`).

---

## 10. 운영 규칙

- **승인 게이트**: `pilot`·첫 20편은 `approval=required`(대시보드에서 존 님이 보거나 코리가 보고), 안정화 후 `auto`. 존 님이 "하루 2개씩 계속 올려"라고 이미 지시했으므로 자동 게시는 위임 범위 안이지만, **첫 게시 10편은 사람이 한 번 보는 것**을 기본값으로 둔다.
- **킬 스위치**: `shows.paused=1`이면 Cron이 잡을 만들지 않는다.
- **재시도**: 같은 실패 1회까지만. 두 번째는 `incidents(severity=stop)`.
- **금지 자동화**: 댓글 자동 답글, 타 채널 대량 DM, 트렌딩 영상 무단 재업로드(힉스필드식 "recreate"를 그대로 베끼면 저작권 문제).
- **AI 표시**: 생성 이미지·음성이 들어간 편은 YouTube 설명에 AI 생성 표기를 넣는다(플랫폼 정책). 파일럿은 앱 화면 + 자체 촬영조 합성 음악이라 해당 없음, 히어로 컷 사용 시 자동 삽입.

---

## 11. 리스크 · 미확인 · 결정 필요

| # | 항목 | 사실 | 권고 |
|---|---|---|---|
| R1 | **다중 계정 무료 한도 로테이션** | 한도는 프로젝트 단위, 우회는 ToS §2(d) 위반 문언 | 계정별로 **역할을 나눠** 각자 한도 안에서만 쓴다(예: gisaclub=제작/게시, designssir2~4=리서치, 5~7=실험). 한도를 곱하는 라우팅은 하지 않는다. 규모가 필요하면 Tier 1 결제(프로젝트 1개)가 정답 |
| R2 | **edge-tts 비공식** | Microsoft Edge 읽기 서비스 의존, SLA·약관 보장 없음 | 기본은 Gemini TTS, 폴백만 edge-tts. 상업 게시물 다수 생산 시 Gemini TTS 비중 확대 |
| R3 | **무료 티어 데이터 사용** | 무료 등급 입출력은 구글 제품 개선에 사용될 수 있음 | 회사 기밀·개인정보를 프롬프트에 넣지 않는다(기사클럽 공개 정보만) |
| R4 | **Remotion 라이선스** | 3인 초과 회사는 유료(월 $100 또는 $25/좌석) | 채택 안 함. 필요해지면 그때 비용 승인 |
| R5 | **앱 라이브 결함** | `#/info` 크래시, 결과 표 겹침, 해설 자리표시 21.8%, 도표 정답 노출 | 광고 전 ①② 수정 권고. 캡처 에이전트가 금지 라우트를 지킨다 |
| R6 | **Gemini TTS 실호출 미검증** | 이 환경에 API 키가 없다(무료 티어 표만 확인) | Phase 1에서 gisaclub 프로젝트 키 1개로 3문장 합성→24kHz WAV 확인. 실패 시 edge-tts로 진행 |
| R7 | **YouTube 자동 게시 권한** | 채널은 만들어졌지만 OAuth refresh token을 아직 파이프라인에 넣지 않았다 | Phase 2에서 1회 동의 후 Cloudflare secret으로 보관 |
| R8 | **노트북 API 미완** | 소스 추가만 가능, 답 꺼내기·산출물은 로드맵 | 자체 그라운딩(claim ID)으로 대체. API 완성되면 소스 창고만 넘긴다 |

---

## 12. 실행 순서와 완료 기준

**Phase 0 — 지금 끝난 것**: 설계서, 스키마, 키 풀·원장·기획 검증기·QA, 모션 프리셋 데모, 10편 스토리보드(모두 이 저장소에서 실행·검증됨).

**Phase 1 — 하루 (파일럿 1편 실제 렌더)** — *이번에 1편은 이미 끝냈다(edge-tts 경로)*
- [x] `gisa-01-commute` 1편 완성: 15.6초, QA 10/10, `out/gisa-01-commute/`
- [ ] gisaclub Gemini 키 1개를 `GEMINI_KEY_GISACLUB`로 주입 → **Gemini 3.8 Flash TTS**로 같은 대본 합성해 A/B 비교
- [ ] `gisa-03-cbt`(CBT 각도)도 1편 렌더 — 화면 캡처가 가장 많이 필요한 편
- 완료 기준: MP4 2개, SRT 2개, 로그에 steps ≥ 20행, TTS A/B 청취 판정

**Phase 2 — 이틀 (10편 + 채널 게시)**
- [ ] 캡처: 7개 무료 종목 홈·회차·문제·해설·CBT·오답·통계 (금지 라우트 제외)
- [ ] 10편 렌더 → QA → R2 업로드
- [ ] YouTube OAuth 1회 동의 → 2편 업로드 → URL 회수
- 완료 기준: 10편 중 8편 이상 QA 통과, 실제 업로드 URL 2개, `publishes` 2행

**Phase 3 — 일주일 (자동화)**
- [ ] Worker + D1 + Cron 배포, 대시보드(대기·검수·비용·실패) 최소 화면
- [ ] Actions 워크플로로 하루 2편 자동(승인 게이트 on)
- [ ] 09:00 다이제스트 → 코리 보고 연결
- 완료 기준: 3일 연속 사람 개입 없이 2편/일, 실패 시 코리에게 30분 내 보고

---

## 부록 A. 파일 지도

```
work/shorts_studio/
  ARCHITECTURE.md          ← 이 문서
  README.md                ← 실행 방법 3줄
  docs/RESEARCH_SOURCES.md ← 인용 원문·URL·확인일, 확인 못 한 것
  db/schema.sql            ← D1 스키마(로컬 SQLite 공용)
  studio/keys.py           ← 프로젝트 단위 쿼터 풀
  studio/ledger.py         ← run/step/api_call 원장
  studio/plan.py           ← 10편 기획 + 금지어·근거 검증
  studio/motion.py         ← 카메라 프리셋·그레이딩·타이포·캡처 레이아웃
  studio/render_demo.py    ← 6초 모션 증명 렌더
  studio/pipeline.py       ← 1편 끝까지(대사→TTS→믹스→프레임→인코딩→QA→로그)
  studio/qa.py             ← 납품 검사 10항목
  studio/selftest.py       ← 네트워크 없이 14개 검사
  pilot/claims.json        ← 실측 사실 14 + 금지 문구 26
  pilot/stories.json       ← 10편 스토리보드
  pilot/plan.json|.sql     ← 생성물(검증 통과)
  out/demo_motion.mp4|.srt ← 6.13초 모션 데모
  out/gisa-01-commute/     ← 파일럿 1편(15.6초, MP4/SRT/믹스)
```

## 부록 B. 실행

```bash
cd work/shorts_studio
python3 studio/selftest.py          # 14 checks, no network
python3 -m studio.plan --out pilot  # 10 shorts -> plan.json/plan.sql
python3 studio/render_demo.py       # 6 s motion proof -> out/demo_motion.mp4
python3 studio/pipeline.py --short gisa-01-commute   # 파일럿 1편(약 2분)
python3 -m studio.qa out/demo_motion.mp4
wrangler d1 execute shorts-studio --file db/schema.sql   # 배포 시
```

## 부록 C. 재사용하는 기존 자산

| 자산 | 위치 | 쓰임 |
|---|---|---|
| 실사 사진 30여 장 | `work/ad_shorts_v2/photos/` | still 씬 |
| 앱 캡처 3종목×22장+ | `work/gisa_subject_captures/` | capture 씬 |
| Pretendard 폰트·로고 | `repos/gisa/assets/` | 타이포·브랜드 |
| 합성 BGM·SFX 엔진 | `work/ad_shorts_v2/audio.py` | 오디오 베드 |
| 완성 20편·스크립트 | `repos/gisa/ad-shorts/` | 톤 기준·A/B 비교 |
