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
