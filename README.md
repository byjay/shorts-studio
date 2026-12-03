# 🎬 Shorts Studio

힉스필드식 쇼츠를 **사람 손 없이 하루 2편** 찍어내는 제작 앱입니다. 카메라 프리셋으로 움직이는 정지 이미지 + 실제 앱 화면 캡처 + 나레이션 + 키네틱 타이포를 조합하고, 납품 검사(QA)를 통과한 것만 자산 저장소로 올립니다.

- **통제면** = Cloudflare Worker + D1 + R2 + Workers AI (승인 게이트·로그·예산·자산)
- **렌더면** = GitHub Actions (PIL + FFmpeg, 공개 저장소면 무료 러너)
- **웹 UI** = `web/` (외부 CDN 0개, CSP `default-src 'self'`)
- **설계 근거·무료 한도·비용 계산** = [`ARCHITECTURE.md`](ARCHITECTURE.md), 출처는 [`docs/RESEARCH_SOURCES.md`](docs/RESEARCH_SOURCES.md)

```
브라우저 ─ 대시보드(web/) ─ Bearer 토큰 ─▶ Worker ─ D1 (편성·로그·비용·QA)
                                          ├─ R2 (MP4·이미지, 송신료 무료)
                                          ├─ Workers AI (flux-1-schnell 이미지)
                                          └─ workflow_dispatch ─▶ GitHub Actions ─▶ studio/ 렌더 ─▶ R2
```

---

## 1. 배포 (4단계)

```bash
# 0) 도구
npm i -g wrangler            # 또는 npx wrangler ...
wrangler login

# 1) 리소스 생성 — 출력된 database_id 를 wrangler.toml 에 붙여넣는다
wrangler d1 create shorts-studio
wrangler r2 bucket create shorts-studio

# 2) 스키마 + 파일럿 10편 시드
wrangler d1 execute shorts-studio --file=db/schema.sql --remote
wrangler d1 execute shorts-studio --file=pilot/plan.sql --remote

# 3) 비밀값 (vars 에는 절대 쓰지 않는다)
wrangler secret put ADMIN_TOKEN     # 16자 이상 임의 문자열 → 대시보드 로그인
wrangler secret put GITHUB_PAT      # repo:actions 권한 (선택, 없으면 D1 대기열)

# 4) 배포
wrangler deploy
```

배포 후:

1. Worker URL 을 열면 **관리자 토큰 모달**이 뜹니다. `ADMIN_TOKEN` 을 넣으면 `sessionStorage` 에만 보관됩니다(탭을 닫으면 사라짐).
2. `wrangler.toml` 의 `GITHUB_REPO` 가 이 저장소(`byjay/shorts-studio`)와 같은지 확인합니다.
3. Actions 쪽 시크릿을 넣습니다 — **Settings → Secrets and variables → Actions**

| 이름 | 종류 | 값 |
|---|---|---|
| `STUDIO_ADMIN_TOKEN` | secret | Worker 의 `ADMIN_TOKEN` 과 동일 |
| `STUDIO_API` | **variable** | `https://<worker-domain>` |
| `R2_ACCOUNT_ID` / `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY` | secret | R2 API 토큰 (없으면 업로드만 생략) |
| `R2_BUCKET` | variable | `shorts-studio` |

> 현재 `workers_dev = true` 라서 `*.workers.dev` 주소로도 열립니다(모든 `/api/*` 는 Bearer 토큰 필요). 외부 노출을 끄려면 `wrangler.toml` 에서 `workers_dev = false` 로 바꾸고, 커스텀 도메인은 `[[routes]]` 주석을 풀고 `wrangler deploy` 하세요.

---

## 2. 로컬에서 먼저 보기 (Cloudflare 계정 없이)

`worker.js` 는 QuickJS 위에서 그대로 돌아갑니다. D1 은 SQLite, R2 는 메모리, Workers AI 는 스텁으로 대체되므로 **배포 전에 UI 와 API 를 똑같이 눌러볼 수 있습니다.**

```bash
pip install -r requirements.txt -r requirements-dev.txt
python3 tools/dev_server.py --seed --port 8787
# → http://127.0.0.1:8787 , 시작할 때 출력되는 dev 토큰 사용
```

## 3. 검증

```bash
python3 studio/selftest.py            # 엔진 21개 검사 (네트워크/키 불필요)
python3 -m studio.test_upgrades       # 룩·전환·자막·믹서·훅·퍼널 23개 검사 (~2초)
python3 tests/test_webapp.py -v       # 저장소 전체 스모크 테스트 (74개)
python3 tools/apply_upgrade.py --check  # 렌더러 업그레이드 배선 확인
```

`tests/test_webapp.py` 가 확인하는 것:

| 영역 | 검사 |
|---|---|
| 저장소 | 필수 파일, `.gitignore`, 비밀값 흔적, 5MB 초과 바이너리, 총 용량 |
| 스키마 | `db/schema.sql` 이 SQLite/D1 에서 그대로 실행, `plan.sql` 이 10편·46장면 시드, 뷰 집계 |
| 프리셋 | `pilot/presets.json` ↔ `worker.js` 임베드 블록 일치(`tools/embed_presets.py --check`) |
| 자산 | 스토리보드의 모든 자산 참조가 실제 파일로 해석 |
| 워커 | QuickJS 로 **실제 worker.js** 실행 — 인증, 승인 게이트, dispatch 요청 본문, report→QA/incident, 이미지 생성·뉴런 예산, R2 서빙/Range/traversal, cron |
| UI | 외부 CDN·인라인 스크립트/스타일 없음, `app.js` 가 쓰는 DOM id 존재, `innerHTML` 미사용, sessionStorage 사용, JS 구문 |
| 서빙 | 로컬 HTTP 로 페이지·API 응답 확인 |
| 워크플로 | YAML 파싱, 트리거·입력·단계·시크릿·아티팩트 |
| 엔진 | `selftest.py` 21/21, `studio.jobs select`, `--episode` 플래그, 오디오 베드, R2 가드 |
| 업그레이드 | `test_upgrades.py` 23/23 — 룩 8종·전환 7종·세이프존, 카라오케 자막, 멀티트랙 덕킹, 훅 감사, 수익 퍼널 게이트 |

### 수익화·퍼널 (2026-11-30 추가)

렌더 결과 옆에 `funnel.json` 이 함께 나옵니다. 훅(0~2초) → 가치 → 근거 → CTA(마지막 20%) 구조와 KPI 목표, 오퍼 사다리, $0 원가 근거가 들어 있고, 구조를 못 맞추면 `gate.ok=false` 로 남습니다.

```bash
python3 -m studio.hooks --topic "기사클럽"   # 검증된 클레임만으로 훅 6개 생성
```

안드로이드 상위 10 비교·수준평가·수익 전략은 [`ANDROID_TOP10_BENCHMARK.md`](ANDROID_TOP10_BENCHMARK.md) (컨트롤 타워 방 `20261130-101458-333240`).

## 3-1. 로컬 ffmpeg E2E (Cloudflare 계정·R2 없이)

**R2 버킷은 당분간 만들지 않습니다.** 카드 등록·과금 위험 때문에 감리 결정으로 보류했고, 그래서 아래 경로는 **Cloudflare 계정도, R2 자격증명도, 네트워크도 필요 없습니다.** 로컬 ffmpeg(PIL 프레임 → x264)만으로 렌더·QA까지 끝까지 돌립니다.

```bash
# 0) 렌더 의존성만 (Worker/QuickJS 쪽은 이 경로에서 안 쓴다)
pip install -r requirements.txt
ffmpeg -version || python3 -c "import imageio_ffmpeg as f; print(f.get_ffmpeg_exe())"  # 둘 중 하나면 된다

# 1) 6초 모션 프루프 — 키·네트워크 0, 가장 빠른 스모크
python3 studio/render_demo.py            # → out/demo_motion.mp4 (+ .srt)

# 1-1) 룩 4종 프리뷰 (정지 이미지 1장, ~5초)
python3 docs/preview_looks.py            # → out/look_sheet.jpg

# 2) 실제 편성 1편 렌더 — --upload-r2 를 붙이지 않으면 R2 를 아예 호출하지 않는다
python3 -m studio.jobs run --from-plan --limit 1
#    또는  python3 studio/pipeline.py --short gisa-01-commute

# 3) 결과 확인 — QA 10항목(ffmpeg 측정)과 수익 퍼널 게이트
ls -la out/gisa-01-commute/               # mp4 · srt · funnel.json
python3 -m json.tool out/gisa-01-commute/funnel.json | head -20
```

주의할 점:

- `--upload-r2` 는 **명시적으로 붙일 때만** 동작합니다. 자격증명이 없으면 `studio/r2.py` 가 스스로 건너뜁니다(업로드 실패가 렌더 실패가 되지 않게).
- 나레이션은 기본이 키가 필요 없는 `edge-tts` 경로입니다. **내 목소리 복제**로 렌더하려면 아래 3-2를 보세요.
- 오프라인 환경이면 1)의 `render_demo.py` 로 파이프라인 자체를 확인하세요.
- 인코더는 저메모리 프로파일(`veryfast`, `-threads 1`, `rc-lookahead=2`)이 기본입니다. 느린 러너에서도 1.4GB OOM 없이 끝나도록 잡아둔 값이고, 화질을 조금 올리려면 `SHORTS_X264_PRESET=medium` 으로 올리면 됩니다.
- R2 를 나중에 열 때는 `wrangler r2 bucket create shorts-studio` 한 줄과 GitHub 시크릿 3개만 추가하면 되고, 코드는 그대로입니다.


## 3-2. 내 목소리 복제 나레이션 (보이스 클로닝)

`edge-tts` 대신 **등록한 실사람 목소리**(예: 대표님 본인)로 나레이션을 뽑습니다.
무료·오픈소스만 씁니다: 로컬 CPU는 CosyVoice3 0.5B(Apache-2.0),
GPU(무료 Colab T4)는 Qwen3-TTS 1.7B(Apache-2.0). 자세한 조사·제약은 [`docs/VOICE_CLONE.md`](docs/VOICE_CLONE.md).

```bash
bash tools/fetch_tts_models.sh                     # 실행 파일 + 모델(약 1.2GB), GPU 불필요
python3 voice_clone.py scripts                     # 녹음할 3톤 대본(후킹/설명/CTA) 출력
python3 voice_clone.py enroll --audio ~/rec.m4a --profile voices/main
python3 voice_clone.py say --profile voices/main --text "이거 진짜 물건이다 아이가" --tone hook --check

SHORTS_VOICE_PROFILE=voices/main python3 studio/pipeline.py --short gisa-01-commute
```

- `SHORTS_VOICE_PROFILE` 이 없으면 기존 `edge-tts` 로 렌더합니다(기존 동작 보존).
- 녹음은 **3문장, 문장 사이 1초 침묵, 15초 내외**가 가장 잘 붙습니다. 사투리 억양은
  사투리로 읽은 레퍼런스 + 정확한 표기 대본이 있어야 보존됩니다.
- GPU 서버(무료 Colab): `tools/colab_tts_server.ipynb` → 나온 URL을 `SHORTS_TTS_URL` 에 넣으면
  같은 프로필로 더 큰 모델을 씁니다.
- 합성 음성은 AI 생성물입니다. 업로드 시 플랫폼의 **AI 생성 콘텐츠 표시**를 켜고,
  오디오 워터마크는 켜 둡니다(말로 하는 고지문만 끔 — 운영자가 고지 책임을 짐).

## 4. API

모든 `/api/*` 는 `Authorization: Bearer <ADMIN_TOKEN>` (health 제외).

| Method | Path | 하는 일 |
|---|---|---|
| GET | `/api/health` | 바인딩 상태 (공개) |
| GET | `/api/dashboard` | 편성·렌더·자산·QA·무료 한도·알림·최근 로그 |
| GET | `/api/presets` | 연출 프리셋 목록 |
| GET | `/api/episodes?status=&limit=` | 에피소드 목록 |
| POST | `/api/episodes` | `{preset_id, topic, count}` → 초안 생성(금지 문구 검사) |
| GET | `/api/episodes/:id` | 에피소드 + 장면 + 렌더 + QA |
| POST | `/api/episodes/:id/approve` | **승인 게이트** 열기 |
| POST | `/api/episodes/:id/reject` | `{reason}` |
| POST | `/api/jobs/dispatch` | `{episode_id}` 또는 `{limit}` → Actions 디스패치(승인된 것만) |
| POST | `/api/jobs/report` | Actions → Worker 결과 보고(렌더·QA·알림) |
| POST | `/api/images/generate` | `{prompt, width, height, steps}` → flux-1-schnell → R2 |
| GET | `/api/assets/<key>` | R2 자산 (Bearer 필수, Range 지원) |
| GET | `/api/logs?limit=` | 단계·외부 호출 로그 |
| POST | `/api/incidents/:id/resolve` | 알림 닫기 |

예시:

```bash
TOKEN=...
curl -s -H "Authorization: Bearer $TOKEN" https://<worker-domain>/api/dashboard | jq .totals
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"preset_id":"app-ui-type","topic":"전기기사 실기 CBT","count":2}' \
  https://<worker-domain>/api/episodes
```

## 5. 파이프라인

```
① Source(claims.json) ─ ② Writer ─ ③ Visual(scenes DSL) ─ ④ Audio(TTS+bed)
   ─ ⑤ Render(PIL+FFmpeg) ─ ⑥ QA 10항목 ─ ⑦ Publish
```

- **승인 게이트**: `draft/scripted/review` → (사람) `approved` → dispatch → `queued` → Actions → `rendered`/`failed`. 디스패치는 `approved` 없이는 409 로 거부됩니다.
- **렌더 실행**: `python3 -m studio.jobs run --from-plan --limit 2 --upload-r2`
  (API 가 설정돼 있으면 승인된 에피소드를 가져와 렌더하고 `/api/jobs/report` 로 결과를 되돌립니다)
- **한 편만**: `python3 studio/pipeline.py --short gisa-01-commute`
- **대시보드에서 만든 초안**: `python3 studio/pipeline.py --episode state/episode.json`

렌더 1편 ≈ 2분(1080×1920/30fps/H.264 High/AAC 44.1k, -14 LUFS). 10편 배치 ≈ 20분 → 표준 러너로 충분합니다.

## 6. 보안

| 경계 | 방식 |
|---|---|
| API 인증 | `Authorization: Bearer`, 상수 시간 비교, 쿼리스트링 토큰 금지 |
| 브라우저 저장 | `sessionStorage` 만 (탭 닫으면 소멸), 쿠키 미사용 |
| 응답 헤더 | `no-store`, CSP `default-src 'self'`(+`blob:` 미디어), `frame-ancestors 'none'` |
| 자산 | R2 키 접두사 화이트리스트(`renders/`, `previews/`, `thumbs/`, `images/`) + `..` 차단 |
| 이미지 | 무료 뉴런 일일 예산 초과 시 429 (명시적 `force` 없이는 과금 경로 없음) |
| 비밀값 | `wrangler secret` / GitHub secrets 만. `.gitignore` 가 `.env`, `keys.json`, `*_keys.json`, `.github_pat`, `*.db`, `out/` 차단 |
| 로그 | 모든 단계·외부 호출·사람 행동이 D1 `steps`/`api_calls` 에 남고, 프롬프트·토큰은 저장하지 않음 |

## 7. 비용

무료 한도 안에서 운영하는 것이 기본값입니다.

| 항목 | 경로 | 비용 |
|---|---|---|
| 대본 | Gemini 3.1 Flash-Lite 무료 티어 | 0 |
| 나레이션 | edge-tts(키 불필요) / Gemini TTS 무료 / **내 목소리 복제(CosyVoice3·Qwen3-TTS, 오픈소스)** | 0 |
| 이미지 | Workers AI flux-1-schnell, 10,000 뉴런/일 (1024² 4스텝 ≈ 57.6) | 0 |
| 렌더 | GitHub Actions 공개 저장소 표준 러너 | 0 |
| 저장 | D1 5GB / R2 10GB·송신료 무료 | 0 |

## 7-1. 멀티 어필리에이트 수집 · 원샷 배포

```bash
python -m crawlers status                                  # 네트워크별 준비 상태(호출 없음)
python -m crawlers run --keyword 선크림 --keyword 캡슐세제    # 4개 네트워크 동시 수집
python -m crawlers d1 --out crawlers/out/d1_links.sql       # J-Hub /go/ 적재용 SQL

python publish_all.py channels                              # 채널 준비 상태
python publish_all.py run --manifest ../../work/shorts_v3/batch_week1.json --id v3-clean-drop
```

- 수집: [`crawlers/README.md`](crawlers/README.md) — 받은 값만 저장, 못 받은 네트워크는 상태만 기록
- 배포: [`docs/PUBLISH_ALL.md`](docs/PUBLISH_ALL.md) — 성공은 플랫폼 id 또는 화면 신호로만 판정
- 가입·키 발급: `work/affiliate_ops/MULTI_AFFILIATE_SETUP.md`

---

## 8. 파일 구조

```
worker.js                  Worker: API·승인 게이트·R2 서빙·AI 이미지·cron
wrangler.toml              바인딩(DB/ASSETS/WEB/AI), cron, vars
web/                       대시보드 (index.html / app.js / styles.css / favicon.svg)
db/schema.sql              D1·SQLite 공용 스키마 v2 (14 테이블 + 2 뷰)
pilot/                     claims(사실·금지어) · stories(스토리보드) · plan(생성물) · presets
studio/                    파이프라인: plan, motion, pipeline, qa, ledger, keys,
                           assets, audio_bed, jobs, r2, selftest
studio/presets.py          룩 8종 · 전환 7종 · 플랫폼 세이프존 · 실측 포맷 레지스터
studio/mixer.py            멀티트랙(보이스·덕킹 음악·SFX) · 컷 비트 스냅
studio/hooks.py            검증된 클레임 → 훅 15패턴 (금지어 감사 포함)
studio/revenue.py          훅→가치→근거→CTA 퍼널 게이트 (렌더 옆 funnel.json)
studio/test_upgrades.py    업그레이드 회귀 23개 검사
crawlers/                  멀티 어필리에이트 동시 수집(쿠팡·올리브영·알리·트립) → products_multi.json · D1 links SQL
publish/ + publish_all.py  브라우저 없는 원샷 크로스포스팅(YouTube·Threads·IG·네이버 클립/블로그)
assets/                    photos(실사) · captures(앱 화면) · shots(저장된 캡처) · fonts · sample
docs/                      RESEARCH_SOURCES · YOUTUBE_CTR_PATTERNS · preview_looks · yt_probe · data/probe_*.jsonl
tools/                     dev_server(로컬 미리보기) · worker_runtime(QuickJS+SQLite) ·
                           embed_presets(프리셋→worker.js) · apply_upgrade(렌더러 업그레이드 배선)
tests/test_webapp.py       저장소 전체 스모크 테스트
ANDROID_TOP10_BENCHMARK.md  상위 10 앱 비교 · 수준평가 · 수익화 전략
.github/workflows/render-shorts.yml   렌더 잡 (dispatch + 매일 07:00 KST)
```

## 9. 아직 검증하지 못한 것

- **Gemini TTS 실호출**: 이 저장소는 키 없는 edge-tts 경로로 렌더합니다. Gemini 키를 넣은 A/B 는 배포 후 `GEMINI_KEY_*` 로 진행하세요.
- **Workers AI 실호출**: `flux-1-schnell` 은 스텁으로 계약(요청/응답·뉴런 회계·R2 저장)을 검증했습니다. 실제 이미지 품질·지원 해상도는 배포 후 한 번 확인이 필요합니다.
- **YouTube 자동 게시**: `publish_all.py`로 구현됐지만 **실제 채널 업로드는 하지 않았다**(OAuth 토큰 없음). dry-run·단위 테스트만 검증.
- **네이버 클립/블로그 업로더**: Playwright 경로를 구현했으나 **실제 DOM에서 검증하지 않았다**(로그인 세션 없음). 기본값은 임시저장이고, 성공 판정은 화면 문구로만 한다.
- **멀티 크롤러 실데이터**: 쿠팡 Open API 키·알리 앱 키·트립 파트너 자격증명이 없어 현재 상태는 `NO_KEY`다. 올리브영은 공식 상품 API가 없어 대시보드 내보내기만 읽는다.
- **라이브 화면 캡처**: `route:` 참조는 저장된 캡처로 대체됩니다(금지 라우트 `claims.json.banned_capture_routes` 준수).

---

## 10. 2026-11-30 실측 상위 포맷 (조회수 기반)

유튜브·릴스·스레드에서 실제로 조회수가 터진 포맷을 긁어 `presets.FORMATS` 에 등록했습니다. 근거 수치·출처·한계는 [`docs/YOUTUBE_CTR_PATTERNS.md`](docs/YOUTUBE_CTR_PATTERNS.md) 에 함께 넣었고, 조사 원본 수치(`docs/data/probe_*.jsonl`)도 버전관리합니다. 프레임·썸네일 이미지는 저작권 때문에 저장소에 넣지 않았습니다.

| 포맷 키 | 룩 | 길이 | $0 자동생산 | 현금화 |
|---|---|---:|---:|---|
| `life_hack_reveal` | `loop_reveal` | 30s | 70% | YPP + 쿠팡파트너스 |
| `satisfying_loop` | `macro_asmr` | 15~42s | 95% | YPP + 시리즈 브랜드 |
| `ai_surreal_character` | `surreal_character` | 30~136s | 100% | YPP + 소품 제휴 |
| `fact_label_card` | `fact_label` | 16~58s | 85% | YPP + 자체 앱 유입 |
| `animal_compare` | `split_compare` | 16s | 90% | YPP + 릴스 센드율 |
| `story_recap` | `proof_stack` | 55s | 45% | YPP(라이선스 필요) |

```bash
python3 docs/preview_looks.py       # 새 룩 4종 실제 프레임 → out/look_sheet.jpg
python3 docs/yt_probe.py /tmp/out.jsonl "shorts:satisfying"   # 조사 재현
python3 -c "from studio import presets, hooks; print(presets.formats_by_auto(85)); print(hooks.for_format('animal_compare', {'a':'거북','b':'고양이'}))"
```

포맷을 추가하는 법: `presets.LOOKS` 에 룩 하나(카메라·전환·타입 좌표·보색), `presets.FORMATS` 에 실측 근거·자동생산 %·현금화 경로, `hooks.FORMAT_HOOKS` 에 훅 패턴 이름 3개. `selftest.py` 가 셋이 서로 맞는지 검사합니다.

---

## 11. 대본·연출 룰 v5 — 리뷰 기반 4단 전환 구조 (2026-12-01)

v4(2026-11-30 실측 딥리서치, [`docs/DEEP_RESEARCH_100.md`](docs/DEEP_RESEARCH_100.md))의
안전 규칙은 그대로 두고, **대본의 뼈대를 리뷰 분석 중심의 4단**으로 바꿨습니다(존 님 지시).

| 단계 | 초 | 반드시 들어가는 것 | 코드 |
|---|---|---|---|
| 1 hook | 0~5 | 상품명·핵심 용도·검색 의도가 1초 안에 ("요즘 리뷰에서 난리 난 ~") | `script_rules.check_hook` |
| 2 pros | 5~14 | 리뷰 강점 2개 이상 + "쓰고 나서" 달라진 점 | `check_pros` |
| 3 pick | 14~22 | 솔직한 아쉬움 1 + "이런 사람은 무조건" 타깃 | `check_pick` |
| 4 cta | 22~28 | 클릭 명분·프로필 링크·대가성 문구 | `check_cta` |

**리뷰 유형 택소노미 34종** (`studio/product_intel.py · REVIEW_TYPES`): 가성비·용량체감,
재구매·정착, 기존불만 갈아탐, 시간·노동절약, 자취·1인가구, 가족·육아, 반려동물,
민감성·자극없음, 휴대·여행, 수납·공간절약, 소음·진동, 냄새·잔여물, 마감·내구성,
세척·관리편의, 선물·포장, 계절·날씨대응, 초보·입문자, 디자인·인테리어, 안전·인증,
전력·발열, 호환성·범용, 배송·신선도, AS·교환만족, 흡수·발림, 향·호불호, 크기·부피,
무게, 설치 난이도, 수명, 효과 체감, 위생, 환경·무첨가, 응대·불편 등. 상품마다
**강점(pros)·변화(change)·타깃(target)·아쉬움(drawback)** 축으로 태깅해 대본·헤드라인·
자막 강조어로 그대로 흘려보냅니다.

정직 규칙(허위 금지):
- 리뷰 원문을 실제로 받았을 때만 `review_basis="reviews"` 이고, 그때만 "리뷰에서"라고 말합니다.
- 원문이 없으면 `review_basis="info"` — 상품 정보에서 확인되는 사실만 쓰고,
  **리뷰 개수·별점·인용문을 만들면 룰이 막습니다**(`check_fake_review_claims`).

```bash
python3 -m pytest tests/test_script_rules.py tests/test_product_intel.py tests/test_script_engine.py -q
python3 -m studio.product_intel --taxonomy        # 34종 유형표
python3 -c "from studio import script_rules as r; print(r.render_beat_sheet('AHC 선크림','훅','강점','아쉬움·타깃','링크'))"
```

화면 쪽(2026-12-01 존 님 지시):
- 상단 키커·헤드라인·가격 배지와 하단 자막은 **전부 가운데 정렬**(`motion.kinetic_type`),
  2줄일 때는 어절 의미를 지키며 길이를 맞춥니다(`_balance_two`).
- 리뷰 키워드는 헤드라인·자막에서 **액센트 강조 박스**로 뜨고, 2단계에는 **수치 팝업**
  (개당 가격·할인율)이 카드 아래에서 팝 등장합니다.
- 대본·자막은 `studio/korean_text.py` 로 맞춤법·띄어쓰기·단위(11,700원·30ml)를 교정하고,
  TTS는 프리셋별 호흡(`with_breath`)으로 절 경계에 쉼을 넣습니다.
- 목소리는 리뷰 유형으로 **6프리셋** 중 하나를 고릅니다(`voice/presets.for_review_types`).
- 제품 사진은 실사 원본(1000×1000) 그대로 — 애니메이션은 타이포·강조·카메라·전환에만.

디렉터(장면 연출) 쪽 규칙은 [`docs/director_rules_v4.json`](docs/director_rules_v4.json) 이며 `work/shorts_hq/director/rules.json` 과 같은 내용입니다(v4, REA-005~012 추가).

---

---

## 12. 전체 자동화 파이프라인 (2026-12-01)

상품 DB → 대본·메타 → **go.codeb.app 단축링크** → 발행 큐 → J-Hub 동기화 → **제미나이 풀 교차검수**를
한 번에 돌리는 오케스트레이터입니다. 사람 손 없이 가는 단계는 `자동`, 키·세션·PIN이 필요한 단계는
`반자동`, 지금은 못 하는 단계는 `대기`로 **정직하게** 기록합니다(성공 문구로 덮지 않습니다).

```bash
python3 tools/autopilot_pipeline.py --dry                 # 외부 전송 0 · 계획만
python3 tools/autopilot_pipeline.py --limit 3             # 생성 + 로컬 규칙 + J-Hub 동기화
python3 tools/autopilot_pipeline.py --limit 2 --pause-for-web   # 웹 좌석 검수 대기
python3 tools/autopilot_pipeline.py --finalize <run_id>   # 웹 투표 파일을 받아 마무리
python3 tools/autopilot_pipeline.py --push                # gisablog 커밋·푸시까지
```

| 단계 | 하는 일 | 기본 상태 |
|---|---|---|
| ① products | `work/product_db_1000/products_1000.json` 검증(크롤러 키 있으면 갱신) | 반자동 |
| ② content | `script_rules` v5(리뷰 4단) + `sns_viral_rules` v1 + 단계 시간 검사(`check_beat_timing`) | 자동 |
| ③ links | 슬러그 배정 → `https://go.codeb.app/<slug>` · D1 `links` SQL/JSON 생성(PIN 있으면 API 등록) | 반자동 |
| ④ publish | `publish_all` 매니페스트·채널 준비 상태(렌더물 없으면 발행 대신 큐만) | 대기 |
| ⑤ sync | `gisablog/tools/pipeline_sync.py` → `pipeline_status.json`·`workstreams.json`·`sns_rules.json`·`published_posts.json` | 자동 |
| ⑥ review | 계정 풀 교차검수(웹 우선 → API 백업 → Claude Ultra 최종) · **정족수 2표 미만이면 보류** | 자동/반자동 |

상태 산출물: `docs/autopilot_status.json`(추적) · `state/autopilot/last_run.json`(로컬) ·
`state/autopilot/links_*.sql` · `state/autopilot/manifest_*.json`. J-Hub 작업 탭의
「전체 자동화 파이프라인」 카드가 이 파일을 그대로 읽습니다.

### 12-1. 제미나이 풀 로테이션 (`studio/pool.py`)

존 님 지시(2026-11-30 #8518·#8558)대로 **웹 세션이 1차, API 키가 백업**입니다.

- 계정 8슬롯(`kori-dss`·`kori-dss2~7`·`kori-cstar`). `work/gemini_keys.json` 에 계정이 늘면
  **코드 수정 없이 자동 편입**됩니다.
- 배정은 `(슬롯, 모델)` 결정적 라운드로빈 + 병렬(ThreadPool). 같은 쌍을 반복하지 않습니다.
- 상태는 증거로만: 웹 `ready` / `api_only` / `logged_out` / `stale`(확인 60분 경과).
  2026-12-01 실측 — `designssir`(u/8)·`cstarfirst`(u/7) 웹 로그인 살아 있음, `designssir6·7`(u/5·u/6)
  **로그아웃**, API 키 5개(`designssir2~5`·`cstarfirst`) 동작.
- 모델: `gemini-flash-lite-latest` 만 무료 키에서 안정 응답(2.5-flash 계열은 404 "new users",
  flash-latest·pro-latest 는 429). 그래도 배정은 여러 모델을 돌고, 404 면 살아 있는 모델로 1회 재시도한 뒤
  **어느 모델이 실제로 답했는지** 기록합니다.

```bash
python3 -m studio.pool status      # 풀 상태(마스킹된 이메일만)
python3 -m studio.pool probe       # 브라우저로 웹 세션 확인 → state/autopilot/web_state.json
python3 -m studio.pool ask --prompt-file p.txt --votes 5   # 병렬 교차 검증
```

- 이 작업 좌석의 브라우저는 **로그인이 저장되지 않는 읽기 전용**입니다(ROTATION_SPEC §1.4).
  그래서 `studio/web_gemini.py`(Playwright)는 세션이 있는 곳에서만 동작하고, 좌석에서 확인한
  실측은 `state/autopilot/web_state.json` 으로 넘겨 파이프라인이 읽습니다.
  이 좌석의 에이전트 브라우저로 검수한 결과는 `state/autopilot/web_votes_<run>.json` 에 남기고
  `--finalize <run>` 으로 합칩니다.

### 12-2. 김뽕(@gimppong7) 측 전환 엔진 연동 (`studio/switcher.py`)

`PROTOCOL v1.0` 계약(`/v1/jobs` · `/v1/status` · `/v1/accounts`, 상태 `OK`·`RATE_LIMITED`·
`AUTH_REQUIRED`…)을 그대로 옮겼습니다.

```bash
export SWITCHER_URL=http://127.0.0.1:8787 SWITCHER_TOKEN=...
# 또는 state/engine.json 에 {"url": "...", "token": "..."} (state/ 는 gitignore)
python3 -c "from studio import switcher; print(switcher.status_summary())"
```

- `AUTH_REQUIRED` 는 **절대 재시도하지 않습니다**(계정 잠금 방지). `human_action` 은 J-Hub
  알림 형식으로 그대로 넘깁니다.
- 엔진이 설정돼 있으면 파이프라인 검수의 **1차 경로**가 엔진이 되고, 없으면 웹 좌석 → API 순으로 내려갑니다.
- URL·토큰이 오면 `SWITCHER_URL`/`SWITCHER_TOKEN`(또는 `state/engine.json`)만 넣으면 즉시 메인 엔진으로
  호출·관제합니다. 계정 값·이메일은 응답에 담지 않습니다.

### 12-3. 도메인 정리 (2026-12-01)

- 단축 링크는 **`https://go.codeb.app/`** 하나입니다(`publish/job.py` `SHOP_LINK_ORIGIN`).
- `blogreet.com` / `go.blogreet.com` 은 폐기 — 새 링크를 만들지 않습니다. 이미 발행된 옛 링크가
  깨지지 않도록 gisablog Worker 가 **레거시 호스트로만** 계속 302 시킵니다(화면·응답에 노출 없음).

라이선스: 저장소 코드는 사내 사용 목적. 서체는 Pretendard(SIL Open Font License 1.1), 오디오 베드는 자체 합성(외부 샘플 0개)입니다.
