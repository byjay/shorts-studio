# 내 목소리 쇼핑 쇼츠 내레이션 (Zero-shot 보이스 클로닝)

존 님 목소리로 쇼핑 쇼츠 나레이션을 뽑는 경로입니다. 기존 `edge-tts`는 폴백으로 그대로 남아 있습니다.

```
녹음(m4a) ─▶ enroll ─▶ 전처리(험·럼블 제거, 무음 트림, 24kHz 정규화)
                       └▶ 톤별 레퍼런스(wav) + 대본(txt)
대본 입력 ─▶ say/batch ─▶ 로컬 CrispASR(CosyVoice3 0.5B) 또는 원격 GPU 서버(Qwen3-TTS 1.7B)
                       └▶ wav + ASR 왕복 검증(CER)
```

한 폴더가 그대로 CrispASR 서버의 `--voice-dir` 규약입니다(`hook.wav` + `hook.txt`).
그래서 같은 프로필을 로컬 CPU에서도, Colab GPU 서버에서도 그대로 씁니다.

---

## 1. 빠른 사용

```bash
# 0) 환경 점검
python3 voice_clone.py doctor

# 1) 녹음할 대본 출력 (존 님께 그대로 보여주면 됨)
python3 voice_clone.py scripts --set busan-ajossi

# 2) 녹음 파일 등록 (전처리 + 톤별 분리)
python3 voice_clone.py enroll --audio ~/rec.m4a --profile voices/john

# 3) 한 줄 합성 (+ ASR 역검증)
python3 voice_clone.py say --profile voices/john \
    --text "이거 뭐꼬? 이거 진짜 써 보고 깜짝 놀랬다 아이가." \
    --tone hook --check

# 4) 여러 줄 배치
python3 voice_clone.py batch --profile voices/john --lines lines.jsonl --outdir out/
```

`lines.jsonl`:

```json
{"id":"s01_hook","tone":"hook","text":"..."}
{"id":"s01_body","tone":"explain","text":"..."}
{"id":"s01_cta","tone":"cta","text":"..."}
```

### 파이프라인에 연결

```bash
SHORTS_VOICE_PROFILE=voices/john python3 studio/pipeline.py --short gisa-01-commute
```

`SHORTS_VOICE_PROFILE`이 없으면 기존 edge-tts로 렌더합니다. 설정이 잘못된 경로면
조용히 넘어가지 않고 바로 에러를 냅니다(무음 오디오로 렌더되는 사고 방지).

---

## 2. 레퍼런스 대본 = 3톤 (후킹 / 설명 / CTA)

`studio/voice/scripts.py`의 `busan-ajossi` 프리셋(존 님 확정 컨셉: 살림·쇼핑하는 부산 아저씨):

| 톤 | 대본 | 목적 |
|---|---|---|
| hook | 이거 뭐꼬? 이거 진짜 써 보고 깜짝 놀랬다 아이가. | 첫 3초 후킹 |
| explain | 가격 보고 바로 질렀는데, 크기도 딱 맞고 손에 착 감기네예. | 본문 설명 |
| cta | 자세한 건 프로필 링크 일 번, 거기서 확인하고 질러 버리이소. | 마무리 유도 |

`neutral` 프리셋도 있습니다(표준어 정보 전달 톤).

**왜 톤을 나누는가**: 제로샷 복제(ICL)는 `(레퍼런스 음성, 그 음성의 정확한 대본)` 쌍으로
목소리·억양·말속도를 함께 가져옵니다. 그래서 톤마다 따로 읽어 두면 쇼츠 대본의
훅→본문→CTA 구간에 그 톤의 레퍼런스를 그대로 매칭할 수 있습니다.

**녹음 요령**(대본을 그대로 읽되, 흉내 내지 말고 평소처럼):
1. 조용한 방, 폰을 입에서 20~30cm, 마이크 구멍을 손으로 막지 않기
2. 문장 사이에 **1초씩** 쉬기 (자동 분할이 이 침묵을 경계로 씁니다)
3. 한 번에 3문장, 총 15초 내외. 실패하면 지우고 다시
4. 48kHz면 충분합니다. 16kHz 이하는 복제 품질이 떨어집니다

---

## 3. 전처리에서 실제로 잡는 것

폰 녹음(m4a/3gp)에서 실측된 문제와 처리:

| 문제 | 처리 |
|---|---|
| 60Hz 전원 험 + 저역 럼블(에너지 90%가 150Hz 이하) | `highpass` 2단 + 60/120/180Hz `bandreject` |
| 숨소리·에어컨 잡음 | `afftdn` (12dB, 과하면 숨소리가 죽어 오히려 나빠짐) |
| 볼륨 들쭉날쭉 | `loudnorm I=-19` |
| 앞뒤 무음, 문장 사이 침묵 | 에너지 기반 트림/분할(30ms 프레임) |
| 클릭(터치음)·클리핑 | `clip_ratio` 측정 후 경고 |

`analyze()`가 남기는 지표: 길이, RMS/피크, 클리핑 비율, 말소리 대역(300~3400Hz) 비중,
150Hz 이하 비중, SNR, 발화 비중. `gate()`가 통과/주의를 판정합니다.

> 실측 교훈: 처음엔 60Hz 하이패스만 걸어서 "말소리 대역 2%"라는 잘못된 판정이 나왔습니다.
> 90Hz 하이패스 2단 + 60Hz 험 제거 후에는 같은 녹음이 13%로 올라갔고 ASR도 알아듣습니다.
> **판정 지표는 전처리 파이프라인과 한 몸으로 봐야 합니다.**

---

## 4. 엔진과 모델 선택 (2026-11 기준 조사·실측)

### 이 서버의 실제 제약 (실측)

| 항목 | 값 | 의미 |
|---|---|---|
| CPU | Xeon 8488C **2 vCPU** (AVX-512) | CPU 추론만 가능 |
| RAM | 4GB (여유 1.6~2.2GB) | 0.6B급 1개는 겨우, 1.7B급 불가 |
| GPU | 없음 (`/dev/nvidia*` 없음) | CUDA 경로 불가 |
| 프로세스당 데이터 | **2GiB** (RLIMIT_DATA) | 큰 모델은 `std::bad_alloc` |
| 파일 1개 최대 | **512MiB** (RLIMIT_FSIZE) | 986MB Q8 모델은 저장 자체가 안 됨 |
| 프로세스당 CPU 시간 | **300초** | 3.8초 오디오 ≈ 116초, 34자(≈7초)는 300초 초과 |

그래서 로컬 기본 모델은 **CosyVoice3 0.5B(Q4_K)** 입니다(파일 3개 합계 ~745MB, 각 512MiB 이하).

### 비교표

| 모델 | 라이선스 | 한국어 | 이 서버 실행 | 판정 |
|---|---|---|---|---|
| **Qwen3-TTS 12Hz 0.6B/1.7B Base** | Apache-2.0 | 10개 언어, 3초 복제. 한국어 오류율 0.94%(1.7B, 외부 실측) | 0.6B는 Q8 986MB로 **파일 한도 초과**. Q4_K 508MB는 저장되지만 KV 448MiB+코덱까지 2GiB 초과로 실패 | **GPU 경로 1순위** (Colab T4) |
| **CosyVoice3 0.5B (Fun-CosyVoice3)** | Apache-2.0 | 9개 언어, 자연스러움 우수(오류율 0.51% 외부 실측) | **성공** (로컬 CPU, RTF 15~30) | **로컬 기본** |
| ZONOS3-Mini 0.8B(활성 100M) | Apache-2.0 (런타임 MIT) | 43개 언어. RTF 0.01로 가장 빠름, 다만 한국어가 뉴스/더빙 톤으로 기계적(오류율 3.9%) | GGUF 1.03GB → **파일 한도 초과** | 사투리 억양 보존에 부적합 |
| VoxCPM2 2B | Apache-2.0 | 30개 언어, 48kHz, 품질 상위 | 2B는 4GB에서 불가 | GPU 후보(6.5GB VRAM) |
| FireRedTTS3 | 확인 필요 | 24개 언어, 한국어 CER 2.42% | 1.6GB Q4 → 한도 초과 | GPU 후보 |
| XTTS-v2 (Coqui) | **CPML — 비상업** | 한국어 지원, 품질 좋음 | 1.9GB | **상업용 부적합(라이선스)** |
| F5-TTS | 코드 MIT / **가중치 CC-BY-NC** | 한국어 커뮤니티 파인튜닝 | - | **상업용 부적합** |
| Fish-Speech / OpenAudio | 가중치 **CC-BY-NC-SA** | 한국어 강함 | - | **상업용 부적합** |
| OpenVoice v2 (MeloTTS) | **MIT (상업 OK)** | 6개 언어 네이티브 | 가능(수백 MB) | 음색 변환 방식, 품질은 CosyVoice3보다 낮음 → 예비 |
| GPT-SoVITS | MIT | 한국어 지원 | 모델 1.5GB+ | 한도 초과 |

**정리**: 라이선스가 깨끗한(상업 가능) 것만 남기면 실제 후보는
Qwen3-TTS(Apache) · CosyVoice3(Apache) · OpenVoice v2(MIT) · Zonos3(Apache)이고,
이 서버에서 지금 실제로 도는 건 **CosyVoice3 0.5B**입니다.
수익형 쇼츠(어필리에이트·광고)를 전제로 하니 CPML/CC-BY-NC 모델은 후보에서 뺐습니다.

### 사투리(경상도) 억양 보존

억양·말속도는 **ICL(레퍼런스 음성 + 그 대본)** 방식에서만 따라옵니다.
- 화자 임베딩(음색)만 쓰는 방식은 사투리 리듬이 사라집니다
- CosyVoice3의 교차언어(cross-lingual) 모드는 **대본을 버리고 음색만** 가져가므로 사투리가 평탄해집니다
- 따라서 **사투리로 읽은 레퍼런스 + 정확한 사투리 표기 대본**이 필수입니다
  (예: "아입니까", "하이소", "감기네예" 를 표준어로 적으면 말속도 추정이 틀어져 결과가 망가집니다)

---

### 긴 대본은 자동으로 쪼갠다

로컬 CPU는 프로세스당 CPU 300초 제한이 있어 7초짜리 한 문장이 이미 한도를 넘습니다.
그래서 `LocalCrispASR`은 글자 수 22자(≈3.5초)를 넘으면 **문장 → 절 → 글자** 순으로 나눠
따로 합성하고 120ms 쉼으로 이어 붙입니다. 실측: 2조각(1.8s + 1.24s) → 3.16s 결과,
총 239초. 한 줄이 길어도 실패하지 않지만, 20편 양산은 GPU 경로가 맞습니다.

## 5. 제약과 우회

| 제약 | 로컬(CPU) | Colab T4(무료 GPU) |
|---|---|---|
| 모델 | CosyVoice3 0.5B | Qwen3-TTS 1.7B Base / VoxCPM2 |
| 속도 | RTF 15~30 (4초 오디오 ≈ 1~2분) | RTF 0.1 이하 |
| 한 줄 길이 | **22자 단위로 자동 분할**(`SHORTS_TTS_MAX_CHARS`) 후 이어 붙임 | 제한 없음 |
| 비용 | 0원 | 0원(무료 티어) |

**이 서버에서 HTTP 서버 모드는 확인했지만 합성은 실패**했습니다: 서버가 LLM+flow+HiFT+s3tok를
모두 상주시켜 프로세스당 2GiB 한도를 넘습니다(`init_s3tok: load_weights failed`).
반면 `--voice-dir` 규약(우리 `voices/<이름>/` 폴더를 그대로 인식: `GET /v1/voices` →
`{"voices":[{"name":"default","format":"wav"}]}`)은 확인됐고, 클라이언트 오류 처리도 동작합니다.
즉 **로컬은 CLI(요청마다 프로세스 종료로 메모리 해제), 서버 모드는 GPU(Colab)** 가 맞습니다.

무료 Colab T4에서 CrispASR 서버를 띄우는 노트북: **`tools/colab_tts_server.ipynb`**
(같은 `voices/<이름>/` 폴더를 올리고 `--voice-dir`로 서빙, cloudflared 터널로 URL 발급).
클라이언트는 `SHORTS_TTS_URL`만 바꾸면 됩니다.

```bash
SHORTS_TTS_URL=https://xxxx.trycloudflare.com \
SHORTS_TTS_BACKEND=qwen3-tts-1.7b-base \
python3 voice_clone.py say --profile voices/john --text "..." --tone hook
```

---

## 6. 고지·동의 (지켜야 하는 것)

- **본인 목소리만** 등록합니다. CrispASR은 `--i-have-rights`(CLI) / `consent_attestation`(HTTP)
  없이는 복제를 거부하고, `[CONSENT]` 감사 로그를 남깁니다.
- 우리는 `--no-spoken-disclaimer --accept-marking-responsibility`로 **말로 하는 AI 고지문은 끄고**,
  오디오 워터마크는 켜 둡니다. 즉 "이 나레이션이 AI 합성임을 알릴 책임"은 운영자(존 님)에게 있습니다.
- 유튜브는 합성 음성에 대해 **AI 생성 콘텐츠 표시**를 요구합니다. 업로드 시 "변경/합성된 콘텐츠"에
  체크하고, 설명란에 "AI 음성(본인 목소리 복제)"을 한 줄 적는 것을 기본으로 합니다.

---

## 7. ASR 역검증의 한계

`--check`는 합성 결과를 ASR(SenseVoice-small)로 받아써 기대 대본과 글자 오류율(CER)을 냅니다.
- 표준어 ASR이라 **사투리 어미를 표준어로 정규화**합니다("아입니까"→"아닙니다"). CER 0.2 정도는 정상.
- 숫자·고유명사 오독을 잡는 용도이고, 억양의 자연스러움은 **사람이 들어야** 판정됩니다.
