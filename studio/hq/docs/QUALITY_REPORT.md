# 쇼츠 공장 → 4K60 · 연출 엔진 · codeb.app — 작업 보고

2026-11-30 · `work/shorts_hq/` (신규) · 저장소 `byjay/shorts-studio` (private) · **비용 $0**

## 1. 한 줄 결론

v3(1080p/H.264 Constrained Baseline/JPEG 중간압축)를 **2160×3840 60fps / H.264 High / PNG 무손실 프레임**으로
다시 세우고, 크롤링 데이터를 **장면별 연출 지시서(JSON)** 로 바꾸는 디렉터를 붙였다.
같은 대본으로 v3와 HQ를 실측 비교했고(§4), QCY 편은 디렉터가 만든 11장면·8컷 사진·리뷰 근거 대본으로 렌더했다.

## 2. v3 → HQ 화질 파이프라인

| 항목 | v3 (실측) | HQ (실측) | 근거 |
|---|---|---|---|
| 해상도 | 1080×1920 | **2160×3840** | ffprobe/ffmpeg 출력 |
| fps | 60 | 60 | 동일 |
| 프로파일 | **Constrained Baseline** | **High** | Baseline은 B프레임·CABAC 없음 |
| 비트레이트 | 6.0 / 7.4 / 11.4 Mbps | **28.9 Mbps** (캡슐세제) | ffmpeg -i |
| 프레임 저장 | JPEG q92 → x264 CRF20 | **PNG 무손실 → x264 CRF16** | 2차 압축 제거 |
| 오디오 | AAC 192k, -14 LUFS | AAC 256k, **-13.9 LUFS** | loudnorm 측정 |
| 상품 사진 | 1000px 원본 그대로 | **Lanczos4+언샤프 2160px** | §3 |

- 렌더 방식: 1080×1920 논리 좌표를 `ctx.setTransform(2,0,0,2,0,0)`로 그려 **진짜 4K 벡터 텍스트**.
- 프레임 전달: `canvas.toBlob(PNG)` → 로컬 HTTP POST. (toDataURL은 base64 15MB를 CDP로 넘기느라 프레임당 +1.1초)
- 인코딩: 200프레임 세그먼트 × x264 High/CRF16/slow/B3/CABAC/trellis, `-c copy` 연결(재압축 없음).

## 3. 소스 화질 — 쿠팡 CDN의 함정(실측)

쿠팡 CDN은 `.../2000x2000ex/...` 같은 큰 사이즈를 준다. 그러나 1000px 원본과 비교하면:

| 요청 크기 | 원본 해상도 Laplacian 분산 | 1000px로 되돌린 뒤 | 1000px 원본과 PSNR |
|---|---:|---:|---:|
| 1000 | 1,178.5 | 1,178.5 | — |
| 2000 | 75.8 | 595.8 | 36.97 dB |
| 3000 | 19.5 | 579.4 | 36.74 dB |
| 4000 | 8.5 | 573.3 | 36.63 dB |

→ 큰 사이즈는 **서버 업스케일**이라 디테일이 늘지 않고 오히려 뭉갠다(1,178 → 596).
그래서 1000px 원본을 받아 **Lanczos4 + 언샤프(80%, r1.2)** 로 2160px까지 올리는 쪽을 택했다.

## 4. v3 vs HQ 실측 비교 (같은 대본·같은 나레이션)

`work/shorts_hq/compare.py` — 같은 타임스탬프 프레임에서 직접 측정.

| 지표 | v3 | HQ | 비고 |
|---|---|---|---|
| SSIM(구조 일치) | — | (아래 표) | HQ를 1080으로 줄여 비교 |
| Laplacian(샤프니스) | 486~687 | 4K 원본 168~280 / **1080 환산 498~705** | 해상도가 다르면 원본 수치 비교 불가 → 1080 환산으로 비교 |


**실측(캡슐세제 v3 0~9.4초 구간, 13프레임 표본)** — `out/compare_01_frames.json`

| 지표 | v3 (1080p) | HQ | 차이 |
|---|---:|---:|---|
| SSIM(구조 일치, HQ를 1080으로 축소 비교) | — | **0.9732** | 같은 그림 확인(대본·레이아웃 동일) |
| PSNR | — | 31.33 dB | 인코딩·업스케일 차이 |
| Laplacian(샤프니스) | **522.9** | 1,080 환산 **606.3** | **+15.9%** |
| Laplacian 4K 원본 | — | 229.6 | 해상도가 달라 직접 비교 불가 |
| 비트레이트 | 11.4 Mbps | 28.9 Mbps(01 4K 구간) / 16.5 Mbps(02) | 4배 픽셀 |
| 프로파일 | Constrained Baseline | **High** | B프레임·CABAC |

1:1 크롭 비교: `work/shorts_hq/out/preview_compare.png` (왼쪽 v3, 오른쪽 HQ).

**영상 대 영상 비교(9.13초 샘플, `out/compare_01/metrics.json`)**: SSIM 0.970 · PSNR 33.24 dB ·
Laplacian 538.7 → 569.9(1080 환산, +5.8%) · 비트레이트 11.4 → 38.1 Mbps(3.27배) · 해상도 4배.

## 4-1. 산출물 파일

| 파일 | 내용 |
|---|---|
| `work/shorts_hq/out/02-qcy-t13-directed-4k.mp4` | **36.4초 / 2160×3840 / 60fps / H.264 High / 76MB** — 디렉터 11장면·8컷 |
| `work/shorts_hq/out/01-clean-drop-4k-9s.mp4` | 캡슐세제 4K60 9.4초 샘플(562프레임) |
| `work/shorts_hq/out/preview_compare.png` | v3 vs HQ 1:1 크롭 |
| `work/shorts_hq/out/director/02-qcy-t13/director.json` / `.md` | 렌더러 계약 / 사람 검수용 연출표 |
| `work/shorts_hq/out/qa/02-qcy-t13.json` | QA 게이트 결과 |

## 5. 디렉터(연출) — `docs/DIRECTOR.md`

- 입력: 사진 8장 + 상세 스펙 + 리뷰(42,202개·84%·가성비 70/착용감 77/음질 62) + 가격
- 출력: `out/director/02-qcy-t13/director.json`(렌더러 계약) + `director.md`(사람 검수용 표)
- QCY 11장면: 훅 → 유닛 → 케이스 → 30시간 → 5분충전 → 블랙 → 화이트 → 구성품 → 리뷰 → 가격 → CTA
- 사진 8컷 전부 사용, 텍스트만 장면 0개, 카메라 무브 5종, 리뷰 장면에 단점 포함.

## 6. 존 님 목소리 — 실측과 한계

- 로컬 복제 엔진(CrispASR + CosyVoice3 0.5B, CPU)은 이 환경에 설치돼 있고 모델도 있다
  (`work/tts_clone/bin/.../crispasr`, `~/.cache/crispasr`).
- 다만 **24자 한 줄에 285초 초과**(타임아웃)가 걸렸다. 30초 대본(약 280자)이면 40분+.
  → 이번 QCY 편은 edge-tts(ko-KR-SunHiNeural, +22%)로 냈다. 복제 음성은 `SHORTS_TTS_URL`(GPU/Colab HTTP) 로
  붙이는 경로를 코드에 남겨 두었다(`voice_clone.py say --engine http`).
- 복제 품질 자체는 오늘 별도 데모(`work/voice_demo/`)에서 검증됨: ASR 왕복 CER 0.21, 숫자 오독 없음.

## 7. codeb.app 연동

`docs/CODEB_APP.md` — 실측 DNS 상태, 목표 레코드, 대시보드/API 절차, 검증 스크립트.
**DNS 변경은 미실행**(Cloudflare 토큰 없음). `scripts/connect_codeb_domain.sh`, `scripts/verify_codeb_domain.py` 포함.

## 7-1. QA 게이트 결과 (2026-12-01 00:3x 기준)

`python3 qa_gate.py 02-qcy-t13` — **FAIL (voice)**, 사진·리뷰는 PASS.

| 검사 | 결과 | 근거 |
|---|---|---|
| 존 님 목소리 | **FAIL → 폴백 플래그로만 통과** | 렌더 음성 = edge-tts. 복제 엔진은 24자 285초 초과로 30초 대본 불가 |
| 실물 사진 5컷 | **PASS (7컷)** | 11장면 중 10장면 프레임의 사진 영역 ↔ 원본 사진 NCC 0.72~0.95 |
| 리뷰 요약 | **PASS** | 리뷰 장면 + "42,202개·84%" 나레이션 근거 |

→ 이번 결과물은 **2/3 통과**. 목소리 축은 GPU/HTTP 복제 엔진 또는 서버 모드가 필요하다(§6).

## 8. 남은 일

- [ ] `shorts.codeb.app` 커스텀 도메인 활성화(계정 주인)
- [ ] 존 님 복제 음성: 레퍼런스 재녹음(3톤, 1초 침묵) 또는 GPU HTTP 엔진
- [ ] REA 분석 결과를 `director/rules.json` `rea_learnings`에 계속 누적
