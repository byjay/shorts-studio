# 쇼츠 스튜디오 HQ — 4K60 화질 파이프라인

v3(`work/shorts_v3`)와 **같은 대본·같은 나레이션**으로 4K60 결과물을 내는 렌더러.
목표는 "Higgsfield MCP에 붙였을 때보다 선명하고 매끄러운 결과"를 비용 $0으로 내는 것.

## v3 대비 바뀐 것 (화질에 직접 영향)

| 항목 | v3 | HQ | 효과 |
|---|---|---|---|
| 해상도 | 1080×1920 | **2160×3840** (논리 좌표 ×2 트랜스폼) | 텍스트·도형이 4K 벡터로 래스터 |
| 프레임 저장 | JPEG q92 | **PNG 무손실** | 2차 압축 손실 제거 |
| 인코딩 | x264 **Constrained Baseline**, CRF20, veryfast, threads=1 | x264 **High profile**, CRF16, slow, B프레임 3, CABAC, trellis, bt709 | 같은 용량에서 더 선명 |
| 상품 사진 | 1000px 원본 그대로(스테이지에서 축소) | **Lanczos4 + 언샤프로 2160px** | 4K에서 상품컷이 뭉개지지 않음 |
| 프레임 전달 | page.screenshot(JPEG) | canvas.toBlob(PNG) → 로컬 HTTP POST | base64/CDP 전송 병목 제거 |

## 쓰는 법

```bash
# 1편 빌드(프레임 렌더 + 인코딩, 이어하기 가능)
python3 work/shorts_hq/build_hq.py 01-clean-drop

# 프레임만 / 인코딩만
python3 work/shorts_hq/engine/render.py frames work/shorts_hq/engine/show.json 300
python3 work/shorts_hq/engine/render.py encode work/shorts_hq/engine/show.json \
        work/shorts_v3/build/01-clean-drop/master.wav work/shorts_hq/out/01-clean-drop-4k.mp4

# v3와 실측 비교(SSIM·샤프니스·비트레이트)
python3 work/shorts_hq/compare.py \
  work/shorts_v3/out/01-clean-drop/01-clean-drop.mp4 \
  work/shorts_hq/out/01-clean-drop-4k.mp4 work/shorts_hq/out/compare_01
```

- `HQ_SCALE=1` 로 두면 같은 엔진이 1080p로 렌더된다(회귀 확인용).
- `HQ_BUDGET=240` — 한 번의 실행이 쓰는 최대 시간(초). 세그먼트 단위로 이어서 렌더/인코딩한다.
- 2코어/4GB 환경 실측: 4K 프레임 1장 ≈ 0.7~1.0초, 200프레임 세그먼트 인코딩 ≈ 90초.

## 구조

```
work/shorts_hq/
  engine/scene.js       1080×1920 논리 좌표 + SCALE 트랜스폼 (v3 엔진 확장)
  engine/render.py      프레임 렌더러(재개 가능) + 세그먼트 인코더
  engine/audio.py       나레이션/BGM/SFX (-14 LUFS) — v3 그대로
  assets_prep.py        1000px 원본 → 2160px Lanczos+언샤프, 카드/누끼 규칙
  build_hq.py           대본→프레임→MP4 오케스트레이터
  compare.py            SSIM·PSNR·Laplacian·에지 선명도·비트레이트 실측
  scripts/              codeb.app 도메인 연결·검증
```

## 정직한 한계

- 소스가 1000px 상품 사진이라 **진짜 4K 디테일은 생기지 않는다**. 확대는 리샘플 손실 복원
  수준이고, 없는 디테일을 만들지 않는다(Higgsfield 같은 생성 모델과 다른 점).
- 실사 촬영 푸티지·인물 연기는 이 파이프라인이 만들지 못한다. 그 축은 Higgsfield/Veo가 우위.
  이 파이프라인은 **텍스트·가격·제품컷이 또렷하고 60fps로 매끄러운 정보형 쇼츠**에 강하다.
