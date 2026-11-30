# 조사 원문·출처 (2026-11-30 확인)

이 문서는 `ARCHITECTURE.md`의 모든 무료 한도·가격·기능 주장에 대한 원문 근거다.
인용은 발췌이며, 원문 전체는 링크에서 확인한다. **확인한 것과 확인하지 못한 것을 나눠 적는다.**

---

## 1. Gemini API — 가격·무료 티어

| 확인일 | URL | 확인한 내용 |
|---|---|---|
| 2026-11-30 | https://ai.google.dev/gemini-api/docs/pricing | 모델별 Free tier / Paid 단가 |
| 2026-11-30 | https://ai.google.dev/gemini-api/docs/rate-limits | 한도 단위·리셋·등급 |
| 2026-11-30 | https://ai.google.dev/gemini-api/terms | 무료/유료 등급의 데이터 사용 |
| 2026-11-30 | https://developers.google.com/terms | API 일반 약관(한도 우회 금지) |

**인용**

- `gemini-3.1-flash-lite` 가격표: 입력 `Free of charge` / `$0.25`, 출력 `Free of charge` / `$1.50` per 1M tokens.
- `gemini-3.8-flash-tts`: `Input price — Free of charge / $0.50 (text)`, `Output price — Free of charge / $9.00 (audio) … $0.00225 per 10s audio`.
- `gemini-3.8-flash-lite-tts`: 출력 `$0.0015 per 10s audio`.
- `gemini-nano-banana-2.1`: `Free Tier: Not available`, `$30.00 (images) … $0.0336 per 1K image`.
- `gemini-3.1-flash-image` (Nano Banana 2): `Free Tier: Not available`, `$0.067 per 1K image`.
- `gemini-3.1-flash-lite-image`: `$0.0336 per 1K image`, Free tier 없음.
- `gemini-omni-1.2-flash`: `Free Tier: Not available`; `$12.00 (video)`; "약 $0.07/s (720p), $0.104/s (1080p), $0.209/s (4K)"; `3s–15s`, `24 FPS`.
- `lyria-3.5`: `$0.08 per song`, Free tier 없음.
- Gemini 4 계열: "not available on the Free tier".
- Rate limits: "**Rate limits are applied per project, not per API key.** Requests per day (RPD) quotas reset at midnight Pacific time."
- Omni Flash rate limits 표: Free `Not supported`, Tier 1 `8 RPM / 40 RPD`.
- Google APIs ToS §2(d): "*Google sets and enforces limits on your use of the APIs … You agree to, and will not attempt to circumvent, such limitations documented with each API.*"
- Gemini 추가 약관 "Unpaid Services": 무료 등급 "Google uses the content you submit … and any generated responses to provide, improve, and develop Google products"; "Do not submit sensitive, confidential, or personal information to the Unpaid Services."

**공식 문서가 명시하지 않아서 못 쓴 것**
- 무료 티어의 모델별 정확한 RPM/RPD 수치. 문서는 "View your active rate limits in AI Studio"로 안내하고 프로젝트별로 보여준다. → 우리는 `keys.py`에 **보수적 자체 예산(rpd)** 을 두고 AI Studio 화면 값으로 조정한다.

## 2. Veo 종료

- 2026-11-30 https://ai.google.dev/gemini-api/docs/veo — "Veo 3.1 Preview (`veo-3.1-generate-preview` …) in the Gemini API was shut down on **October 22, 2026**. Migrate to Gemini Omni Flash (`gemini-omni-1.2-flash`) or the GA models available through the Gemini Enterprise Agent Platform."

## 3. Gemini Notebook (= NotebookLM 계열) API

- 2026-11-30 https://developers.google.com/notebook/docs — "The Gemini Notebook API is a REST interface for programmatically creating and managing notebooks and sources… **Early Access Public Preview**"; "available for personal Google Accounts. Google Workspace accounts are not yet supported."; 예시: `POST https://notebook.googleapis.com/v1/notebooks`, `POST …/{notebook}/sources`.
- 2026-11-30 https://developers.google.com/notebook/docs/roadmap — 로드맵: Workspace 계정, 삭제, Drive URL, "**Retrieving information from a notebook**", "Generating artifacts" → **아직 없음**.

## 4. Cloudflare

| 확인일 | URL | 내용 |
|---|---|---|
| 2026-11-30 | https://developers.cloudflare.com/workers-ai/platform/pricing/ | 무료 10,000 뉴런/일, $0.011/1k 뉴런, 00:00 UTC 리셋 |
| 2026-11-30 | https://developers.cloudflare.com/workers-ai/models/flux-1-schnell/ | `steps` 최대 8(기본 4) |
| 2026-11-30 | https://developers.cloudflare.com/workers-ai/models/melotts/ | **Deprecated 11/20/2026** |
| 2026-11-30 | https://developers.cloudflare.com/d1/platform/pricing/ | Free: 읽기 500만 행/일, 쓰기 10만 행/일, 5GB |
| 2026-11-30 | https://developers.cloudflare.com/d1/platform/limits/ | DB당 500MB(Free), DB 10개, 호출당 쿼리 50개 |
| 2026-11-30 | https://developers.cloudflare.com/r2/pricing/ | Free 10GB-월, Class A 1M, Class B 10M, 송신 무료 |

**인용·계산**
- flux-1-schnell: `$0.0000528 per 512x512 tile`, `$0.0001056 per step` = 4.80 / 9.60 뉴런. 1024×1024(4타일)+4스텝 = 19.2 + 38.4 = **57.6 뉴런/장**(계산) → 10,000 ÷ 57.6 ≈ **173장/일**(계산, 실제 품질·해상도에 따라 감소).
- leonardo lucid-origin: 636 뉴런/타일 → 1024² = 2,544 뉴런 → **3.9장/일**(계산).
- 오디오: whisper 41.14 뉴런/분, deepgram aura-1 1,363.64 뉴런/1k자(영어), melotts 18.63 뉴런/분(중단).

## 5. GitHub Actions

- 2026-11-30 https://docs.github.com/en/billing/managing-billing-for-your-products/about-billing-for-github-actions — "The following usage remains free independently and does not reduce the included compute usage: **Standard GitHub-hosted runners in public repositories**."

## 6. Remotion

- 2026-11-30 https://www.remotion.dev/docs/license/pricing.md — "Free License: For individuals and companies of **up to 3 people**… Company License: **$0.01 per render** … minimum of **$100 per month** … or Remotion for Creators **$25 per month per seat**."

## 7. HuggingFace·Replicate

- 2026-11-30 https://huggingface.co/docs/inference-providers/pricing — "Free Users: **None**" monthly credits; PRO $2.00.
- 2026-11-30 https://replicate.com/pricing — flux-schnell `$3.00 / thousand output images`, flux-dev `$0.025/output`, wan-2.1-i2v-720p `$0.25/second`.

## 8. edge-tts

- 2026-11-30 https://github.com/rany2/edge-tts — "Python library and CLI for Microsoft Edge's online text-to-speech… **No Edge or API key needed**"; Stars 12,674; License "Other"; `--rate`, `--pitch`, `--write-subtitles` 지원.
- 주의: Microsoft의 공개 API가 아니라 Edge 읽기 기능을 쓰는 비공식 경로. 약관상 상업 재배포 보장이 없고 예고 없이 바뀔 수 있다.

## 9. Pixabay (BGM·SFX 대안)

- 2026-11-30 https://pixabay.com/service/license-summary/ — 상업 사용·수정 허용, 저작자 표시 불필요. 금지: 단독 재배포, 상표가 있는 콘텐츠의 상업 사용, 오도하는 사용.

## 10. 힉스필드 (품질 분해의 기준점)

- 2026-11-30 https://higgsfield.ai/ — "Higgsfield Shorts Studio: Make new viral shorts or recreate the ones already trending, with your character, voice, and style"; "Higgsfield Genjutsu: Take the motion and recast it with your characters, locations, and products"; "Higgsfield Editing Room: Change the angle, light and camera of any video"; MAGI-2 1080p; "Higgsfield MCP".
- 2026-11-30 https://higgsfield.ai/higgsfield-genjutsu-presets — 커뮤니티 프리셋(트렌딩/신규).

## 11. 기사클럽 실측 (로컬 산출물)

| 파일 | 무엇을 확정했나 |
|---|---|
| `work/gisa_player_survey/REPORT.md` | 라이브 URL, `GET /api/manifest` 값, 화면 15개 문구, 캡처 실측(15장면 17.3초), 라이브 버그 4건, 종목별 표(17,121 / 205 / 468 / 자리표시 3,731) |
| `work/gisa_subject_captures/manifest.json` | `totalQuestions: 17121`, `totalSets: 205`, `authoredQuestions: 468`, `previewRatio: 0.1`, `blockSize: 10` |
| `repos/gisa/docs/PLAY_STORE_LISTING_KIT.md` | 금지 문구 목록, 가격·미구현 기능 잠금 |
| `repos/gisa/assets/data/*/exams.json` | 위 수치와 교차 일치 |

---

## 확인하지 못한 것 (설계에서 "가정"으로 표시한 항목)

1. **무료 티어 모델별 정확한 RPM/RPD** — AI Studio 프로젝트 화면에서만 보인다(로그인 필요).
2. **Gemini TTS 실호출 결과** — 이 환경에 Gemini 키가 없어 문장 합성·24kHz WAV 수신을 직접 확인하지 못했다. 무료 티어 표기만 확인.
3. **AI Studio UI에서 이미지/영상 무료 체험 가능 여부의 약관상 지위** — 가격표에 "Can be tested in Google AI Studio"로만 적혀 있고, 자동화(API) 무료가 아님은 확인.
4. **YouTube Data API 일일 할당량·업로드 단가** — 이번에 공식 문서를 열지 않았다. 자동 게시 전 확인 필요.
5. **Remotion이 세스타(12명)에 적용되는지의 최종 판단** — 라이선스 문구상 3인 초과면 유료. 법률 검토 아님.
6. **Workers AI flux-1-schnell의 실제 이미지 품질** — 이 환경에서 호출해 보지 않았다(키 없음). 뉴런 단가만 확인.
7. **Instagram·Threads 자동 게시 API 조건** — 가입 절차가 진행 중이라 확인하지 않았다.
