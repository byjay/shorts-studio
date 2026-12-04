"""도시 → 도시 비행 여행 에피소드 편성 엔진.

`byjay/Street` 의 `buildFlightTrajectory` 와 같은 웨이포인트 스키마를 쓴다
(lat, lng, altitudeMeters, distanceFromStartMeters, headingDeg, pitchDeg, rollDeg, landmarkName).
`studio.aerial.AerialCamera` 가 그대로 읽고, `studio.fastrender` 가 16:9 롱폼/9:16 쇼츠로 그린다.

    from studio import travel_routes as TR
    ep = TR.build_episode("busan", "jeju", fmt="long", seconds=90)
    TR.save_episode(ep, "state/episodes/busan-jeju-long.json")

설계 원칙
- 좌표는 전부 구면(slerp) 보간 — 선형 보간은 서울→뉴욕 같은 장거리에서 지구를 뚫는다.
- 고도는 이륙 18% / 순항 57% / 하강 25% 프로파일. 순항 고도는 거리로 정한다.
- 장면마다 모자이크 중심(`center`)을 그 장면 웨이포인트의 중간점으로 둔다. 타일은 그 중심에만 받는다.
"""
from __future__ import annotations

import json
import math
import os
import time
from typing import Iterable

from studio import travel_data as TD

R_EARTH_M = 6371008.8


# ------------------------------------------------------------------ geometry
def bearing(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """방위각(0=북, 시계방향)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lng2 - lng1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def slerp(lat1: float, lng1: float, lat2: float, lng2: float, t: float) -> tuple[float, float]:
    """구면 보간(단위 벡터 lerp 후 정규화). t=0 → 출발, t=1 → 도착."""
    p1, l1 = math.radians(lat1), math.radians(lng1)
    p2, l2 = math.radians(lat2), math.radians(lng2)
    a = (math.cos(p1) * math.cos(l1), math.cos(p1) * math.sin(l1), math.sin(p1))
    b = (math.cos(p2) * math.cos(l2), math.cos(p2) * math.sin(l2), math.sin(p2))
    dot = max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b))))
    if dot > 0.999999:                       # 사실상 같은 점
        return lat1 + (lat2 - lat1) * t, lng1 + (lng2 - lng1) * t
    omega = math.acos(dot)
    s = math.sin(omega)
    w1, w2 = math.sin((1 - t) * omega) / s, math.sin(t * omega) / s
    x = a[0] * w1 + b[0] * w2
    y = a[1] * w1 + b[1] * w2
    z = a[2] * w1 + b[2] * w2
    return math.degrees(math.atan2(z, math.hypot(x, y))), math.degrees(math.atan2(y, x))


def great_circle(lat1: float, lng1: float, lat2: float, lng2: float, n: int = 64) -> list[tuple[float, float]]:
    return [slerp(lat1, lng1, lat2, lng2, i / n) for i in range(n + 1)]


def _smooth(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def with_metrics(points: list[dict]) -> list[dict]:
    """웨이포인트에 누적거리·방위·뱅크(roll)·피치를 채운다."""
    out: list[dict] = []
    dist = 0.0
    prev_heading = None
    for i, p in enumerate(points):
        lat, lng = float(p["lat"]), float(p["lng"])
        if out:
            dist += TD.haversine_km(out[-1]["lat"], out[-1]["lng"], lat, lng) * 1000.0
        nxt = points[i + 1] if i + 1 < len(points) else None
        heading = bearing(lat, lng, float(nxt["lat"]), float(nxt["lng"])) if nxt else (prev_heading or 0.0)
        dh = 0.0 if prev_heading is None else ((heading - prev_heading + 540.0) % 360.0) - 180.0
        out.append({
            "lat": round(lat, 6),
            "lng": round(lng, 6),
            "altitudeMeters": round(max(30.0, float(p.get("altitudeMeters") or 600.0)), 1),
            "distanceFromStartMeters": round(dist, 1),
            "headingDeg": round(heading, 2),
            "pitchDeg": round(float(p.get("pitchDeg") or -5.0), 2),
            "rollDeg": round(max(-12.0, min(12.0, dh * 0.8)), 2),
            "landmarkName": str(p.get("landmarkName") or ""),
        })
        prev_heading = heading
    return out


def orbit(lat: float, lng: float, radius_m: float = 2500.0, turns: float = 1.0,
          alt0: float = 700.0, alt1: float = 500.0, n: int | None = None,
          clockwise: bool = True, landmark_name: str = "", aim_center: bool = True) -> list[dict]:
    """도심 상공 선회 — 경도는 1/cos(lat) 로 늘려 지상에서 원이 되게 한다.

    `aim_center=True` 면 기수(heading)를 원 중심(=랜드마크)으로 돌린다. 경로 접선을
    바라보면 780 m 상공에서도 앞바다만 보인다(2026-12-03 실측) — 랜드마크를 화면에
    담으려면 중심을 조준해야 한다. 살짝 옆(+18°)을 조준해 구도가 정지화면처럼
    딱 맞지 않게 한다.
    """
    n = n or max(48, int(72 * max(0.5, turns)))
    dlat = radius_m / 111320.0
    dlng = radius_m / (111320.0 * max(0.15, math.cos(math.radians(lat))))
    pts = []
    for i in range(n + 1):
        t = i / n
        a = (2 * math.pi * turns * t) * (1 if clockwise else -1)
        pts.append({"lat": lat + dlat * math.cos(a), "lng": lng + dlng * math.sin(a),
                    "altitudeMeters": alt0 + (alt1 - alt0) * _smooth(t),
                    "landmarkName": landmark_name})
    out = with_metrics(pts)
    if aim_center:
        prev = None
        for p in out:
            h = (bearing(p["lat"], p["lng"], lat, lng) + 18.0) % 360.0
            p["headingDeg"] = round(h, 2)
            dh = 0.0 if prev is None else ((h - prev + 540.0) % 360.0) - 180.0
            p["rollDeg"] = round(max(-10.0, min(10.0, dh * 0.7)), 2)
            prev = h
    return out


def cruise_altitude(distance_km: float) -> float:
    if distance_km < 120:
        return 3000.0
    if distance_km < 500:
        return 6500.0
    if distance_km < 1500:
        return 9000.0
    if distance_km < 4000:
        return 10500.0
    return 11500.0


def flight_path(from_key: str, to_key: str, cruise_m: float | None = None, n: int = 96) -> list[dict]:
    """이륙 → 순항 → 하강. 거리로 순항 고도를 정한다."""
    a, b = TD.city(from_key), TD.city(to_key)
    return flight_path_coords(a["lat"], a["lng"], b["lat"], b["lng"], cruise_m=cruise_m, n=n)


def flight_path_coords(lat1: float, lng1: float, lat2: float, lng2: float,
                       cruise_m: float | None = None, n: int = 96,
                       landmark_name: str = "") -> list[dict]:
    """좌표 두 점 사이의 이륙→순항→하강 경로(도시 키 없이 랜드마크끼리도 잇는다)."""
    dist = TD.haversine_km(lat1, lng1, lat2, lng2)
    cruise = float(cruise_m or cruise_altitude(dist))
    pts = []
    for i, (lat, lng) in enumerate(great_circle(lat1, lng1, lat2, lng2, n)):
        t = i / n
        if t < 0.18:
            alt = 900.0 + (cruise - 900.0) * _smooth(t / 0.18)
        elif t < 0.75:
            alt = cruise
        else:
            alt = cruise + (1200.0 - cruise) * _smooth((t - 0.75) / 0.25)
        pts.append({"lat": lat, "lng": lng, "altitudeMeters": alt,
                    "landmarkName": landmark_name})
    return with_metrics(pts)


def leg_from(lat: float, lng: float, bearing_deg_: float, length_m: float,
             alt0: float, alt1: float, n: int = 48, landmark_name: str = "") -> list[dict]:
    """한 점에서 방위각 방향으로 뻗는 직선 구간 — 전방 시점 장면의 기본 단위."""
    pts = []
    for i in range(n + 1):
        t = i / n
        d = length_m * t
        la, ln = _offset(lat, lng, bearing_deg_, d)
        pts.append({"lat": la, "lng": ln, "altitudeMeters": alt0 + (alt1 - alt0) * t,
                    "landmarkName": landmark_name})
    return with_metrics(pts)


def leg_to(lat: float, lng: float, bearing_deg_: float, length_m: float,
           alt0: float, alt1: float, n: int = 48, landmark_name: str = "") -> list[dict]:
    """목적지(lat,lng)로 **들어가는** 직선 구간. bearing 은 접근 방위(목적지에서 본 반대).

    `bearing_deg_` 방향으로 length_m 떨어진 점에서 출발해 목적지에 닿는다. 랜드마크가
    화면 정면에 계속 커지므로 "저 앞으로 다가옵니다" 나레이션과 화면이 맞는다.
    """
    la, ln = _offset(lat, lng, (bearing_deg_ + 180.0) % 360.0, length_m)
    return leg_from(la, ln, bearing_deg_, length_m, alt0, alt1, n=n,
                    landmark_name=landmark_name)


def _offset(lat: float, lng: float, bearing_deg_: float, dist_m: float) -> tuple[float, float]:
    """구면 위 한 점에서 방위각·거리만큼 이동한 좌표."""
    br = math.radians(bearing_deg_)
    la1, ln1 = math.radians(lat), math.radians(lng)
    dr = dist_m / R_EARTH_M
    la2 = math.asin(math.sin(la1) * math.cos(dr) + math.cos(la1) * math.sin(dr) * math.cos(br))
    ln2 = ln1 + math.atan2(math.sin(br) * math.sin(dr) * math.cos(la1),
                           math.cos(dr) - math.sin(la1) * math.sin(la2))
    return math.degrees(la2), (math.degrees(ln2) + 540.0) % 360.0 - 180.0


def _coast_spec(points: list[dict], alt_mid: float, size: tuple[int, int],
                pitch: tuple[float, float] = (-30.0, -36.0)) -> dict:
    """해안 접근 — 바다와 육지가 같이 걸리게 살짝 틀고 스윙을 줄인다(빈 바다 프레임 방지)."""
    spec = forward_spec(points, alt_mid, pitch=pitch, tiles=16, size=size, swing=28.0)
    spec["yaw_offset"] = 12.0
    return spec


def _sea_spec(points: list[dict], alt_mid: float, size: tuple[int, int]) -> dict:
    """바다 위 순항 — 좌우가 모두 바다라 ±45° 스윙은 절반이 빈 바다가 된다.

    해안이 화면 오른쪽에 걸리도록 10° 틀고 스윙은 30°로 줄인다. 엔진 기본값은 45° 그대로다.
    """
    spec = forward_spec(points, alt_mid, pitch=(-28.0, -32.0), tiles=16, size=size, swing=30.0)
    spec["yaw_offset"] = 10.0
    return spec


def path_length_m(points: list[dict]) -> float:
    return float(points[-1].get("distanceFromStartMeters", 0.0)) if points else 0.0


def forward_spec(points: list[dict], alt_mid: float, pitch: tuple[float, float] = (-36.0, -42.0),
                 tiles: int = 16, swing: float = 45.0, extra_m: float = 0.0,
                 size: tuple[int, int] = (1920, 1080), f: float = 1500.0) -> dict:
    """전방 시점 장면 spec — 화면이 실제로 보는 지상 폭을 덮게 줌을 정한다.

    예전처럼 고도만 보고 줌을 정하면 300 km 횡단 장면에서 모자이크가 경로를 못 덮어
    프레임 위쪽이 하늘로 떴다(2026-12-03 영상의 빈 화면). 덮어야 할 폭은
    **경로 길이 + 화면 위쪽 모서리가 보는 거리×2** 다.

    화면 위쪽 모서리의 시선이 지평선 아래로 내려간 각도는
        θ = |pitch| - atan(h/2 / f)
    이므로(지평선이 프레임 밖에 있을 때), 위성 타일은 alt/tan(θ) 너머까지 필요하다.
    코너는 좌우로도 벌어져 그만큼 더 멀리 본다.
    """
    w, h = size
    p_shallow = min(abs(float(x)) for x in pitch) if not isinstance(pitch, (int, float)) else abs(float(pitch))
    top_deg = p_shallow - math.degrees(math.atan2(h / 2.0, f))
    top_deg = max(3.0, min(80.0, top_deg))
    far_corner = alt_mid / math.tan(math.radians(top_deg)) / math.cos(math.atan2(w / 2.0, f))
    span = (path_length_m(points) + 2.0 * far_corner + extra_m) * 1.06
    spec = aerial_spec(points, alt_mid, span_m=span, tiles=tiles, pitch=pitch)
    spec["swing"] = float(swing)
    spec["swing_cycles"] = 1.0
    spec["f"] = f
    return spec



def zoom_for_alt(alt_m: float) -> tuple[int, int]:
    """고도 → (zoom, tiles). 한 장면이 화면을 덮을 만큼만 타일을 받는다."""
    if alt_m <= 800:
        return 17, 10
    if alt_m <= 1500:
        return 16, 10
    if alt_m <= 3200:
        return 15, 10
    if alt_m <= 7000:
        return 13, 10
    if alt_m <= 10000:
        return 11, 8
    return 9, 8


def _center_of(points: list[dict]) -> list[float]:
    return [round(sum(p["lat"] for p in points) / len(points), 6),
            round(sum(p["lng"] for p in points) / len(points), 6)]


def zoom_for_span(span_m: float, tiles: int = 12) -> int:
    """장면이 담아야 하는 지상 폭(span_m)을 12타일(256px)이 덮는 줌.

    곡면 위성 해상도 ≈ 127000/2^z m/px(위도 35°). 카메라가 선회 반경만큼
    움직이므로 모자이크는 '반경 + 시야 거리'를 덮어야 한다 — 모자라면 화면이 하늘로 뜬다.
    """
    span = max(2500.0, float(span_m))
    z = math.log2(tiles * 256 * 127000.0 / span)
    return max(6, min(18, int(math.floor(z))))


def aerial_spec(points: list[dict], alt: float, *, zoom: int | None = None, tiles: int | None = None,
                span_m: float | None = None, pitch: tuple[float, float] = (-38.0, -46.0),
                t0: float = 0.0, t1: float = 1.0) -> dict:
    """에피소드 장면용 aerial 설정 — center·타일 캐시가 이 값으로 결정된다."""
    tl = int(tiles or 12)
    z = int(zoom) if zoom else (zoom_for_span(span_m, tl) if span_m else zoom_for_alt(alt)[0])
    spec = {
        "path": points, "center": _center_of(points),
        "zoom": int(z), "tiles": tl,
        "f": 1500, "pitch": list(pitch), "wobble": 0.10, "ease_p": 1.0,
        "t0": t0, "t1": t1,
    }
    if alt > 2500:
        spec["coarse_zoom"] = max(6, spec["zoom"] - 3)
        spec["coarse_tiles"] = 8
    return spec


# ------------------------------------------------------------------- routing
def route_profile(a_key: str, b_key: str) -> str:
    a, b = TD.city(a_key), TD.city(b_key)
    tags = set(a.get("tags", [])) | set(b.get("tags", []))
    dist = TD.haversine_km(a["lat"], a["lng"], b["lat"], b["lng"])
    if dist < 500 and a.get("country") == b.get("country"):
        return "domestic"
    if "beach" in tags or "island" in tags:
        return "beach"
    if "winter" in tags:
        return "winter"
    if dist < 2500:
        return "asia_short"
    return "longhaul"


def route(a_key: str, b_key: str) -> dict:
    a, b = TD.city(a_key), TD.city(b_key)
    if not a or not b:
        raise KeyError(f"도시 없음: {a_key if not a else b_key}")
    dist = TD.haversine_km(a["lat"], a["lng"], b["lat"], b["lng"])
    return {
        "from": a_key, "to": b_key, "from_name": a["name_ko"], "to_name": b["name_ko"],
        "distance_km": round(dist, 1), "cruise_m": cruise_altitude(dist),
        "profile": route_profile(a_key, b_key),
        "landmark_from": a["landmark"]["name"], "landmark_to": b["landmark"]["name"],
    }


# -------------------------------------------------------------------- episode
def _lines_for(a: dict, b: dict, dist_km: float, cruise_m: float) -> list[str]:
    """나레이션 4줄 — 각 30자 이하(CPU 보이스 복제 합성 시간을 줄인다).

    2026-12-03 개편: 안내방송체("~을 떠납니다")를 버리고, **멈추게 하는 훅 → 이어지는 장면 묘사
    → 도착의 여운 → 자연스러운 준비물 연결**로 바꿨다. 화면 장면(이륙·순항·하강·도착)과
    문장이 1:1로 대응하므로 자막과 음성이 어긋나지 않는다.
    """
    tags = set(a.get("tags", [])) | set(b.get("tags", []))
    mood = ("파란 해변이" if ("beach" in tags or "island" in tags)
            else "눈 덮인 거리가" if "winter" in tags
            else "오래된 골목이" if "history" in tags
            else "도시의 불빛이")
    km = f"{cruise_m / 1000:.1f}"
    return [
        f"{a['name_ko']} 상공, 딱 한 번만 보세요.",
        f"바다 위 {round(dist_km)}킬로미터, 고도 {km}킬로미터.",
        f"{b['landmark']['name']}, 저 앞으로 다가옵니다.",
        f"{b['name_ko']} 도착. 챙길 건 고정 댓글에.",
    ]


def _product_for(a_key: str, b_key: str, dist: float, profile: str, idx: int) -> dict | None:
    try:
        from studio import travel_products as TP

        items = TP.recommend(a_key, b_key, dist, profile)
        if not items:
            return None
        item = items[idx % len(items)]
        return {"note": "여행 준비물", "name": item["name"]}
    except Exception:                     # 상품 카탈로그가 없어도 영상은 만든다
        return None


def build_episode(a_key: str = "busan", b_key: str = "jeju", fmt: str = "long",
                  seconds: float | None = None, narration: bool = True,
                  products: bool = True) -> dict:
    """도시 2곳 → 편집 가능한 에피소드 JSON(fastrender 스키마)."""
    r = route(a_key, b_key)
    a, b = TD.city(a_key), TD.city(b_key)
    long = fmt != "shorts"
    total = float(seconds or (90.0 if long else 30.0))
    total = max(12.0 if long else 10.0, min(300.0 if long else 59.0, total))
    ratios = [0.30, 0.34, 0.22, 0.14] if long else [0.40, 0.30, 0.30]
    floor = 5.0 if long else 3.0
    durs = [max(floor, round(total * x, 2)) for x in ratios[:-1]]
    durs.append(round(total - sum(durs), 2))
    if durs[-1] < floor:                  # 마지막 장면이 바닥 아래면 앞에서 당겨 온다
        need = floor - durs[-1]
        durs[1] = max(floor, durs[1] - need)
        durs[-1] = round(total - sum(durs[:-1]), 2)

    lines = _lines_for(a, b, r["distance_km"], r["cruise_m"])
    alt_km = f"{r['cruise_m'] / 1000:.1f}"
    # ── 장면 궤적: "전방 시점" 으로 다시 짰다(2026-12-04).
    # 예전에는 300 km 노선 전체를 30초에 횡단하는 궤적 + 랜드마크 중심 선회를 썼다.
    # 결과: (1) 모자이크가 경로를 못 덮어 하늘만 보이는 프레임, (2) 선회 중 접선이 계속
    # 돌아 측면만 보이는 구간. 이제 장면마다 **짧은 직선 구간**을 날고, 카메라는 그 접선을
    # 기준으로 ±45° 스윙한다. 모자이크는 "구간 길이 + 시야 거리"로 크기를 잡아 항상 덮는다.
    dep_name = a["landmark"]["name"]
    arr_name = b["landmark"]["name"]
    dep_lat, dep_lng = a["landmark"]["lat"], a["landmark"]["lng"]
    arr_lat, arr_lng = b["landmark"]["lat"], b["landmark"]["lng"]
    route_bearing = bearing(dep_lat, dep_lng, arr_lat, arr_lng)
    approach_bearing = 245.0          # 제주 동해안 쪽(바다)에서 해안으로 들어오는 각

    dep = leg_from(dep_lat, dep_lng, route_bearing, 5000.0, 780.0, 1150.0,
                   landmark_name=dep_name)
    cruise_key = "mid" if long else "in"
    cruise_len = 9000.0 if long else 7000.0
    cruise_from_t = 0.95 if long else 0.96
    # 노선(랜드마크→랜드마크) 위 한 점에서 목적지 쪽으로 직선 순항 — 제주 해안이 정면에 걸리게
    clat, clng = slerp(dep_lat, dep_lng, arr_lat, arr_lng, cruise_from_t)
    cruise = leg_from(clat, clng, bearing(clat, clng, arr_lat, arr_lng), cruise_len,
                      r["cruise_m"], r["cruise_m"] - 300.0, n=64,
                      landmark_name=f"{a['name_ko']} → {b['name_ko']}")
    desc = leg_to(arr_lat, arr_lng, approach_bearing, 4000.0, 2600.0, 1100.0,
                  n=64, landmark_name=arr_name)
    glide_start = _offset(arr_lat, arr_lng, (approach_bearing + 180.0) % 360.0, 600.0)
    glide = leg_from(glide_start[0], glide_start[1], approach_bearing, 300.0, 340.0, 325.0,
                     n=48, landmark_name=arr_name)

    size = (1920, 1080) if long else (1080, 1920)
    scenes: list[dict] = []
    if long:
        scenes.append({"kind": "aerial",
                       "aerial": forward_spec(dep, 950, pitch=(-40.0, -46.0), tiles=16, size=size),
                       "line": lines[0], "onscreen": f"{a['name_ko']} → {b['name_ko']}",
                       "kicker": "이륙", "chapter": f"01 {a['name_ko']} 출발",
                       "hud_left": f"{a['name_ko']} · {dep_name}", "hud_right": "고도 0.9 km · 0 km",
                       "min_s": durs[0]})
        scenes.append({"kind": "aerial",
                       "aerial": _sea_spec(cruise, r["cruise_m"], size),
                       "line": lines[1], "onscreen": f"바다 위 {round(r['distance_km'])} km",
                       "kicker": "순항", "chapter": f"02 {a['name_ko']}에서 {b['name_ko']}로",
                       "hud_left": f"{a['name_ko']} → {b['name_ko']}",
                       "hud_right": f"고도 {alt_km} km · {round(r['distance_km'] * 0.5)} km",
                       "min_s": durs[1]})
        scenes.append({"kind": "aerial",
                       "aerial": _coast_spec(desc, 1700, size),
                       "line": lines[2], "onscreen": arr_name,
                       "kicker": "하강", "chapter": f"03 {b['name_ko']} 도착",
                       "hud_left": f"{b['name_ko']} · 접근",
                       "hud_right": f"고도 1.7 km · {round(r['distance_km'])} km",
                       "min_s": durs[2]})
        scenes.append({"kind": "aerial",
                       "aerial": forward_spec(glide, 330, pitch=(-40.0, -42.0), tiles=16, size=size),
                       "line": lines[3], "onscreen": f"{b['name_ko']}의 아침",
                       "kicker": "도착", "chapter": f"04 {b['name_ko']}",
                       "hud_left": f"{b['name_ko']} · {arr_name}", "hud_right": "고도 330 m",
                       "min_s": durs[3]})
        if products:
            p1 = _product_for(a_key, b_key, r["distance_km"], r["profile"], 0)
            p2 = _product_for(a_key, b_key, r["distance_km"], r["profile"], 1)
            if p1:
                scenes[1]["product"] = p1
            if p2:
                scenes[2]["product"] = p2
    else:
        scenes.append({"kind": "aerial",
                       "aerial": forward_spec(dep, 950, pitch=(-40.0, -46.0), tiles=16, size=size),
                       "line": lines[0], "onscreen": f"{a['name_ko']} → {b['name_ko']}",
                       "kicker": "이륙", "chapter": f"01 {a['name_ko']}",
                       "hud_left": f"{a['name_ko']}", "hud_right": "고도 950 m", "min_s": durs[0]})
        scenes.append({"kind": "aerial",
                       "aerial": _sea_spec(cruise, r["cruise_m"], size),
                       "line": lines[1], "onscreen": f"{round(r['distance_km'])} km",
                       "kicker": "순항", "chapter": "02 이동",
                       "hud_left": f"{a['name_ko']} → {b['name_ko']}",
                       "hud_right": f"고도 {alt_km} km", "min_s": durs[1]})
        scenes.append({"kind": "aerial",
                       "aerial": _coast_spec(desc, 1600, size, pitch=(-30.0, -34.0)),
                       "line": lines[3], "onscreen": arr_name,
                       "kicker": "도착", "chapter": f"03 {b['name_ko']}",
                       "hud_left": f"{b['name_ko']}", "hud_right": "고도 1.6 km", "min_s": durs[2]})
        if products:
            p1 = _product_for(a_key, b_key, r["distance_km"], r["profile"], 0)
            if p1:
                scenes[1]["product"] = p1

    if not narration:
        for s in scenes:
            s.pop("line", None)

    return {
        "id": f"{a_key}-{b_key}-{fmt}",
        "title": f"{a['name_ko']}에서 {b['name_ko']}까지",
        "format": "long" if long else "shorts",
        "bpm": 84 if long else 96,
        "max_duration_s": 300.0 if long else 59.0,
        "route_label": f"{a['name_ko']} → {b['name_ko']} · {round(r['distance_km'])} km",
        "scenes": scenes,
        "meta": {**r, "generated": time.strftime("%Y-%m-%dT%H:%M:%S")},
    }


def jeju_coast_episode(spots: int | Iterable[str] | None = None, fmt: str = "shorts",
                       per_spot_s: float = 5.0, seconds: float | None = None,
                       start: int = 0) -> dict:
    """제주 해안도로 스팟 연속 — 배치 양산용(기본 5곳 × 5초 = 25초)."""
    coast = TD.JEJU_COAST
    total = float(seconds or 30.0)
    n = max(1, min(len(coast), int(spots) if isinstance(spots, int) else 5))
    n = max(1, min(n, int(total // max(2.0, per_spot_s))))
    picked = [coast[(start + i) % len(coast)] for i in range(n)]
    ask = f"제주 해안도로, {picked[0]['name']}부터 {picked[-1]['name']}까지."
    scenes = []
    for i, s in enumerate(picked):
        path = orbit(s["lat"], s["lng"], 700, 0.55, 380, 300, landmark_name=s["name"])
        scenes.append({
            "kind": "aerial", "aerial": aerial_spec(path, 340, span_m=2.4 * 700 + 3.0 * 340, tiles=12,
                                                     pitch=(-34.0, -42.0)),
            "line": f"{s['name']}. {s['note']}.",
            "onscreen": s["name"], "kicker": "제주 해안도로",
            "chapter": f"{i + 1:02d} {s['name']}",
            "hud_left": "제주 · 해안도로", "hud_right": f"고도 340 m · {i + 1}/{n}",
            "min_s": round(max(2.5, total / n), 2),
        })
    if scenes:
        scenes[0]["line"] = ask
    return {
        "id": f"jeju-coast-{picked[0]['name']}-{fmt}",
        "title": f"제주 해안도로 {picked[0]['name']} → {picked[-1]['name']}",
        "format": "long" if fmt != "shorts" else "shorts",
        "bpm": 92, "max_duration_s": total if fmt != "shorts" else 59.0,
        "route_label": f"제주 해안도로 · {n}곳",
        "scenes": scenes,
        "meta": {"kind": "jeju-coast", "spots": [s["name"] for s in picked]},
    }


def batch_plan(fmt: str = "shorts", routes: list[tuple[str, str]] | None = None,
               out_dir: str = "state/episodes") -> list[dict]:
    """여러 노선을 한 번에 JSON 으로 떨어뜨린다 — 렌더는 호출자(fastrender)가 한다."""
    routes = routes or [("busan", "jeju"), ("jeju", "seoul"), ("seoul", "shanghai"),
                        ("busan", "osaka"), ("jeju", "tokyo")]
    os.makedirs(out_dir, exist_ok=True)
    out = []
    for a, b in routes:
        ep = build_episode(a, b, fmt)
        path = save_episode(ep, os.path.join(out_dir, f"{ep['id']}.json"))
        out.append({"id": ep["id"], "path": path, "title": ep["title"],
                    "scenes": len(ep["scenes"]), "seconds": ep["max_duration_s"],
                    "from": a, "to": b})
    return out


def save_episode(ep: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(ep, f, ensure_ascii=False, indent=1)
    return path


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="여행 노선 에피소드 편성")
    ap.add_argument("--from", dest="a", default="busan")
    ap.add_argument("--to", dest="b", default="jeju")
    ap.add_argument("--format", default="long")
    ap.add_argument("--seconds", type=float, default=90)
    ap.add_argument("--out", default="state/episodes")
    ns = ap.parse_args()
    epi = build_episode(ns.a, ns.b, ns.format, ns.seconds)
    print(save_episode(epi, os.path.join(ns.out, f"{epi['id']}.json")))
