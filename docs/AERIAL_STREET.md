# 항공(드론) 컷 — byjay/Street 비행 경로 → 쇼츠

`studio/aerial.py` 는 **실제 위성/항공 타일 위를 나는 드론 컷**을 만든다.
`motion.Camera` 는 정지 이미지를 2D로 밀고, `cam3d.Camera3D` 는 화면과 평행한 빌보드만
찍는다. 이 모듈은 지면을 **진짜 수평면**으로 두고 핀홀 카메라의 지면 호모그래피를
계산하므로, 세로 프레임 하나가 곧 "항공 사진 한 장 + 실제 원근"이 된다.

## 연결 구조

```
byjay/Street  src/engine/flightSimulation.ts
   buildFlightTrajectory(nodes) → applyBankingRoll(...)          # 30샘플/구간
        │  {"waypoints":[{lat,lng,altitudeMeters,headingDeg,rollDeg}, ...]}
        ▼
work/…/lotte_path2.json        (예: npx esbuild work/build_lotte_path.mjs → node)
        ▼
studio/aerial.py     AerialCamera(spec, path)  ── frame(p) → PIL 1080×1920
   · build_mosaic(): Esri World Imagery 타일(디스크 캐시 state/aerial_tiles)
   · ground_homography(): 지면(z=0) → 화면 3×3 호모그래피 → cv2.warpPerspective 1회
   · 대기 원근(지평선 거리 기반 안개), 원경 z14 + 근경 z17 모자이크 합성
        ▼
studio/pipeline.py   stage()/mount() 에 kind="aerial" 분기 → 기존 렌더 경로 그대로
   타이포(motion.kinetic_type·caption_band) · 그레이드(finish35) · 믹서(mixer) · QA(10항목)
```

## 쓰는 법

```python
import json
from studio import aerial, pipeline

path = aerial.load_path("lotte_path2.json")
spec = {"center": [37.5125, 127.1025], "zoom": 17, "tiles": 24,
        "coarse_zoom": 14, "coarse_tiles": 8, "f": 2200, "pitch": [-76, -84]}
short = aerial.build_episode(path, spec, [
    {"line": "지금, 롯데월드타워 바로 위를 날고 있습니다.", "onscreen": "바로 위", "kicker": "DRONE · SEOUL"},
], "롯데월드타워 상공")
for sc in short["scenes"]:
    sc["aerial"]["path_file"] = "lotte_path2.json"      # pipeline 이 여기서 경로를 읽는다
result = pipeline.render_episode(short)
```

프레임만 미리 보려면:

```bash
python3 -m studio.aerial --path lotte_path2.json --preview 0.0,0.5,1.0
```

## 정직한 한계

- **타일 출처**: Esri World Imagery. 프레임에는 출처 표기를 넣는 것이 약관상 맞다
  (현재 렌더에는 미삽입 — 배포 전 추가 필요). 위성 촬영 시점은 계절·촬영일마다 다르다.
- **지면은 평평하다**: 건물 몸통은 그려지지 않는다. 그래서 컷은 위에서 내려다보는
  각도(하향 30~88도)에 강하고, 수평에 가까운 각도에서는 지붕만 보인다.
- **3D 압출(타워 몸통)은 제거됨**: Gemini가 세 차례 구현했지만 얇은 회색 띠로
  나와 2026-12-03 산출물에서 뺐다. 되살리려면 실루엣 접선 계산과 원근을 다시 검증해야 한다.
- 축척은 z17 ≈ 0.95 m/px, z18 ≈ 0.47 m/px. 낮게 내려갈수록 타일 업스케일이 커져
  선명도가 떨어진다(현재 UnsharpMask 1.6/85/3 로 보정).

## 전방 시점(front-view) 엔진 — 2026-12-04

이전 렌더(`busan-jeju-aerial-long.mp4`)는 (1) 6.5 km 순항 구간이 하늘색 빈 화면,
(2) 선회 구간이 진행 방향이 아니라 측면, (3) 장면이 300 km 를 횡단해 모자이크가
경로를 못 덮는 문제가 있었다. 원인과 수정:

| 원인(실측) | 수정 |
|---|---|
| yaw 를 웨이포인트 `headingDeg` 에 그대로 의존 → 선회 경로에서 접선과 90° 어긋남 | `AerialCamera.heading_at()` 이 경로 좌표를 앞뒤로 샘플링해 **접선 방위각**을 계산. yaw = 접선 + 스윙 |
| 헤이즈 구간이 900 m~5.2 km 고정 → 6.5 km 에서 가중치 0.94 포화, 프레임 전체가 하늘색 | `haze_range(alt)` = (1.1·alt, 7·alt), 최대 0.55 |
| 장면 하나가 노선 62%를 횡단 → 모자이크(타일 10장)가 경로를 못 덮어 위쪽이 하늘 | `travel_routes.forward_spec()` 이 **경로 길이 + 화면 위 모서리가 보는 거리×2** 를 덮는 줌을 계산. 장면은 5~12 km 짧은 직선 구간 |
| 피치가 얕으면(예: -12°) 지평선이 프레임 안으로 들어옴 | `safe_pitch(f, h)` 로 클램프 — 1080p·f1500 이면 -17.5°, 9:16 이면 -29.3° 보다 더 아래만 허용 |

spec 확장:

```python
{"swing": 45.0,          # 전방 기준 좌우 진폭(도). 기본 45
 "swing_cycles": 1.0,    # 장면당 사인파 주기
 "swing_phase": 180.0,   # p=0 정면 → 1/4 좌 → 1/2 정면 → 3/4 우
 "yaw_offset": 0.0}      # 해안 장면처럼 한쪽에 볼거리가 있을 때만 소폭
```

`pose()` 는 `pitch = min(pitch, safe_pitch(f, h))` 로 항상 지평선을 프레임 밖에 둔다
(대표 프레임 4장·30초 테스트 영상에서 하늘만 있는 프레임 0건).
바다처럼 좌우가 모두 빈 장면은 `yaw_offset` 과 `swing` 을 줄여 쓴다(순항 30°, 접근 28°).
