"""주소 → 상공 비행 + 거리뷰 통합 엔진.

    python3 -m studio.address_tour --address "부산광역시 해운대구 우동 1413" --format long --seconds 45
    python3 -m studio.address_tour --address "제주특별자치도 서귀포시 성산읍 일출로 284-12" --format shorts

동작
1) 지오코딩 — Kakao(키 있으면) → Google(키 있으면) → Nominatim(무료 폴백).
2) 1단계: 해당 좌표 상공 원형 선회 + 타깃 하강 비행(`aerial_fast` 고속 렌더).
3) 2단계: 거리뷰 전환 컷 — `GOOGLE_MAPS_API_KEY` 가 유효하면 Street View Static API 로
   좌→정면→우 다각도 이미지를 받아 지상 패닝 컷을 만든다. 키가 없거나 결제 미설정으로
   거절되면 **이유를 그대로 메타에 남기고**, 고배율 항공 줌인 클로즈업으로 폴백해 영상이
   끊기지 않게 한다(가짜 거리뷰를 만들지 않는다).
4) `split=True` 면 9:16 상하 50:50 — 위는 상공 비행, 아래는 거리뷰(또는 폴백 줌인)가
   동시에 움직인다.

외부로 나가는 것은 주소 문자열 하나뿐이다(좌표 변환). 개인정보를 함께 보내지 않는다.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request

from studio import aerial

NOMINATIM = "https://nominatim.openstreetmap.org/search"
GOOGLE_GEOCODE = "https://maps.googleapis.com/maps/api/geocode/json"
GOOGLE_STREETVIEW = "https://maps.googleapis.com/maps/api/streetview"
KAKAO_ADDRESS = "https://dapi.kakao.com/v2/local/search/address.json"


def _get_json(url: str, headers: dict | None = None, timeout: int = 15) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "shorts-studio/1.0 (travel factory)",
                                               **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def _kakao_key() -> str:
    return (os.environ.get("KAKAO_REST_API_KEY") or os.environ.get("KAKAO_API_KEY") or "").strip()


def _google_key() -> str:
    return (os.environ.get("GOOGLE_MAPS_API_KEY") or os.environ.get("GMAPS_API_KEY") or "").strip()


def geocode(address: str, provider: str = "auto", timeout: int = 15) -> dict:
    """주소 → 좌표. 실패는 예외가 아니라 `ok=False, reason` 으로 돌려준다."""
    address = (address or "").strip()
    if not address:
        return {"ok": False, "reason": "empty_address", "provider": ""}
    tried: list[str] = []
    order = [provider] if provider in ("kakao", "google", "nominatim") else ["kakao", "google", "nominatim"]

    for prov in order:
        try:
            if prov == "kakao" and _kakao_key():
                tried.append("kakao")
                d = _get_json(KAKAO_ADDRESS + "?" + urllib.parse.urlencode({"query": address}),
                              {"Authorization": f"KakaoAK {_kakao_key()}"}, timeout)
                docs = d.get("documents") or []
                if docs:
                    doc = docs[0]
                    lat, lng = float(doc["y"]), float(doc["x"])
                    return {"ok": True, "lat": lat, "lng": lng, "provider": "kakao",
                            "label": doc.get("address_name") or address,
                            "precision": "road" if doc.get("road_address") else "address"}
            elif prov == "google" and _google_key():
                tried.append("google")
                d = _get_json(GOOGLE_GEOCODE + "?" + urllib.parse.urlencode(
                    {"address": address, "language": "ko", "key": _google_key()}), None, timeout)
                if d.get("status") == "OK" and d.get("results"):
                    r0 = d["results"][0]
                    loc = r0["geometry"]["location"]
                    return {"ok": True, "lat": float(loc["lat"]), "lng": float(loc["lng"]),
                            "provider": "google", "label": r0.get("formatted_address") or address,
                            "precision": r0.get("geometry", {}).get("location_type", "").lower()}
            elif prov == "nominatim":
                tried.append("nominatim")
                d = _get_json(NOMINATIM + "?" + urllib.parse.urlencode(
                    {"q": address, "format": "json", "limit": 1, "accept-language": "ko"}), None, timeout)
                if d:
                    r0 = d[0]
                    return {"ok": True, "lat": float(r0["lat"]), "lng": float(r0["lon"]),
                            "provider": "nominatim", "label": r0.get("display_name") or address,
                            "precision": r0.get("type", "")}
        except Exception as exc:                       # noqa: BLE001 — 다음 제공자로 넘어간다
            tried.append(f"{prov}:{type(exc).__name__}")
            continue

    keys = bool(_kakao_key() or _google_key())
    return {"ok": False, "reason": "geocode_failed", "tried": tried,
            "hint": ("Nominatim 은 한글 도로명주소 커버리지가 낮다 — KAKAO_REST_API_KEY 또는 "
                     "GOOGLE_MAPS_API_KEY 를 넣으면 정확도가 올라간다") if not keys else "주소 표기를 도로명+번호로 바꿔 보라"}


def streetview_pan(lat: float, lng: float, headings=(0, 60, 120, 180), size: tuple[int, int] = (640, 640),
                   out_dir: str = "state/streetview", pitch: float = 0.0, fov: float = 90.0) -> dict:
    """Street View Static API 다각도 — 실패는 이유와 함께 정직하게 돌려준다."""
    key = _google_key()
    if not key:
        return {"ok": False, "reason": "no_GOOGLE_MAPS_API_KEY", "paths": [],
                "note": "Street View Static API 는 결제가 설정된 키가 필요하다"}
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for h in headings:
        q = urllib.parse.urlencode({"size": f"{size[0]}x{size[1]}", "location": f"{lat:.6f},{lng:.6f}",
                                    "heading": h, "pitch": pitch, "fov": fov, "key": key,
                                    "return_error_code": "true"})
        url = f"{GOOGLE_STREETVIEW}?{q}"
        path = os.path.join(out_dir, f"sv_{int(lat*1e5)}_{int(lng*1e5)}_{int(h)}.jpg")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "shorts-studio/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = r.read()
            ctype = r.headers.get("content-type", "")
            if "image" not in ctype or len(data) < 4096:
                return {"ok": False, "reason": "streetview_rejected", "paths": paths,
                        "http": getattr(r, "status", None), "note": data[:120].decode("utf-8", "ignore")}
            with open(path, "wb") as f:
                f.write(data)
            paths.append(path)
        except urllib.error.HTTPError as exc:          # 403 = 결제 미설정, 404 = 근처에 거리뷰 없음
            body = exc.read()[:200].decode("utf-8", "ignore")
            reason = ("billing_not_enabled" if exc.code == 403 else
                      "no_coverage" if exc.code == 404 else f"http_{exc.code}")
            return {"ok": False, "reason": reason, "paths": paths, "http": exc.code,
                    "note": "Street View Static API 응답: " + body}
        except Exception as exc:                      # noqa: BLE001
            return {"ok": False, "reason": f"{type(exc).__name__}", "paths": paths}
    return {"ok": len(paths) >= 2, "reason": "ok" if len(paths) >= 2 else "too_few_images",
            "paths": paths, "provider": "google-static", "fov": fov, "pitch": pitch}


def _fallback_closeup(lat: float, lng: float, alt: float = 220.0) -> dict:
    """거리뷰 폴백 — 고배율 항공(줌 18) 저고도 선회. 지상 디테일을 확대해 보여준다."""
    from studio import travel_routes as TR

    pts = TR.orbit(lat, lng, 260, 0.6, alt, alt - 40, landmark_name="")
    return TR.aerial_spec(pts, alt, zoom=18, tiles=10, pitch=(-42.0, -50.0))


def address_episode(address: str, fmt: str = "long", seconds: float = 45.0,
                    split: bool = True, use_streetview: bool = True,
                    geo: dict | None = None) -> dict:
    """주소 → 에피소드(선회 → 하강 → 거리뷰/폴백). 지오코딩 실패는 ValueError."""
    from studio import travel_routes as TR

    geo = geo or geocode(address)
    if not geo.get("ok"):
        raise ValueError(f"주소를 좌표로 바꾸지 못했다: {geo.get('reason')} / {geo.get('tried')}")
    lat, lng = float(geo["lat"]), float(geo["lng"])
    long = fmt != "shorts"
    total = max(12.0, min(300.0 if long else 59.0, float(seconds)))
    label = (geo.get("label") or address)[:60]

    sv = streetview_pan(lat, lng) if use_streetview else {"ok": False, "reason": "disabled", "paths": []}
    reason = "ok" if sv.get("ok") else sv.get("reason", "unavailable")

    orbit_hi = TR.orbit(lat, lng, 700, 1.0, 760, 520, landmark_name=label)
    descent = TR.orbit(lat, lng, 420, 0.85, 520, 260, landmark_name=label)
    glide = TR.orbit(lat, lng, 220, 0.6, 260, 190, landmark_name=label)

    top_aerial = TR.aerial_spec(orbit_hi, 700, pitch=(-40.0, -48.0))
    split_bottom = ({"images": sv["paths"], "pan": "left"} if sv.get("ok")
                    else {"aerial": _fallback_closeup(lat, lng, 220)})

    scenes: list[dict] = []
    n = 4 if long else 3
    durs = [round(total * r, 2) for r in ([0.18, 0.32, 0.28, 0.22] if long else [0.28, 0.4, 0.32])]
    durs[-1] = round(total - sum(durs[:-1]), 2)

    scenes.append({"kind": "aerial", "aerial": top_aerial, "onscreen": label.split(",")[0],
                   "line": "여기가 어디인지, 위에서부터 봅니다.", "kicker": "상공 비행",
                   "chapter": "01 상공", "hud_left": label[:24], "hud_right": "고도 700 m",
                   "min_s": durs[0]})
    if split:
        scenes.append({"kind": "split", "onscreen": "상공과 거리, 동시에",
                       "line": "위에서는 지형이, 아래에서는 골목이 보입니다.",
                       "kicker": "분할 화면", "chapter": "02 상하 분할",
                       "hud_left": label[:24], "hud_right": "위 · 상공 / 아래 · 지상",
                       "min_s": durs[1],
                       "top": {"aerial": TR.aerial_spec(descent, 400, pitch=(-42.0, -50.0))},
                       "bottom": split_bottom})
        scenes.append({"kind": "split", "onscreen": label,
                       "line": "목표 지점까지 천천히 내려갑니다.",
                       "kicker": "하강", "chapter": "03 하강",
                       "hud_left": label[:24], "hud_right": "고도 260 m",
                       "min_s": durs[2],
                       "top": {"aerial": TR.aerial_spec(glide, 220, pitch=(-46.0, -54.0))},
                       "bottom": split_bottom})
        if long:
            scenes.append({"kind": "image" if sv.get("ok") else "aerial",
                           "onscreen": "지상에서", "line": "이제 눈높이에서 확인합니다.",
                           "kicker": "거리뷰" if sv.get("ok") else "근접 항공",
                           "chapter": "04 지상", "hud_left": label[:24], "hud_right": reason,
                           "min_s": durs[3],
                           **({"asset": sv["paths"][0], "pan": "left"} if sv.get("ok")
                              else {"aerial": _fallback_closeup(lat, lng, 200)})})
    else:
        scenes.append({"kind": "aerial", "aerial": TR.aerial_spec(glide, 220, pitch=(-46.0, -54.0)),
                       "onscreen": label, "line": "목표 지점까지 천천히 내려갑니다.",
                       "kicker": "하강", "chapter": "02 하강", "hud_left": label[:24],
                       "hud_right": "고도 220 m", "min_s": durs[1]})
        if long:
            scenes.append({"kind": "image" if sv.get("ok") else "aerial",
                           "onscreen": "지상에서", "line": "이제 눈높이에서 확인합니다.",
                           "kicker": "거리뷰" if sv.get("ok") else "근접 항공",
                           "chapter": "03 지상", "hud_left": label[:24], "hud_right": reason,
                           "min_s": durs[-1],
                           **({"asset": sv["paths"][0], "pan": "left"} if sv.get("ok")
                              else {"aerial": _fallback_closeup(lat, lng, 200)})})

    return {
        "id": f"address-{int(lat * 1e4)}-{int(lng * 1e4)}-{fmt}",
        "title": f"{label.split(',')[0]} 상공 비행",
        "format": "long" if long else "shorts",
        "bpm": 80 if long else 92,
        "max_duration_s": 300.0 if long else 59.0,
        "route_label": label[:60],
        "scenes": scenes,
        "meta": {"address": address, "geo": geo, "streetview": {"ok": bool(sv.get("ok")), "reason": reason,
                                                                 "images": len(sv.get("paths") or []),
                                                                 "note": sv.get("note", "")},
                 "split": bool(split), "generated": time.strftime("%Y-%m-%dT%H:%M:%S")},
    }


def generate_address_tour(address: str, out_path: str | None = None, fmt: str = "long",
                          seconds: float = 45.0, split: bool = True, work_dir: str | None = None,
                          geo: dict | None = None) -> dict:
    """지오코딩 → 에피소드 → 실제 MP4. 반환값에 거리뷰 성패와 렌더 통계를 함께 담는다."""
    from studio import fastrender

    ep = address_episode(address, fmt=fmt, seconds=seconds, split=split, geo=geo)
    out_path = out_path or os.path.join("out", "address", f"{ep['id']}.mp4")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    res = fastrender.render_episode(ep, out_path, work_dir=work_dir)
    res["meta"] = ep["meta"]
    return res


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="주소 상공 비행 + 거리뷰")
    ap.add_argument("--address", required=True)
    ap.add_argument("--format", default="long", choices=["long", "shorts"])
    ap.add_argument("--seconds", type=float, default=45.0)
    ap.add_argument("--out", default="")
    ap.add_argument("--no-split", action="store_true")
    ap.add_argument("--episode-only", action="store_true", help="MP4 없이 에피소드 JSON 만")
    ns = ap.parse_args()
    if ns.episode_only:
        ep = address_episode(ns.address, ns.format, ns.seconds, split=not ns.no_split)
        print(json.dumps(ep, ensure_ascii=False, indent=1))
        return 0
    res = generate_address_tour(ns.address, ns.out or None, ns.format, ns.seconds,
                                split=not ns.no_split)
    print(json.dumps({k: res[k] for k in ("out", "duration_s", "frames", "elapsed_s", "meta")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
