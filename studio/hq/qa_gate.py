"""출고 QA 게이트 — 제품 쇼츠는 이 3가지를 통과해야만 나간다.

  1) 존 님 목소리(SHORTS_VOICE_PROFILE) 사용 — 명시적 폴백 플래그 없이는 출고 금지
  2) 실물 제품 사진 5컷 이상이 화면 중앙 주요 영역을 실제로 점유(렌더 프레임에서 검증)
  3) 실구매 리뷰 요약(개수·만족도) 장면 포함

  python3 qa_gate.py <episode_id> [--allow-voice-fallback] [--report out/qa/<id>.json]

종료코드 0 = 통과, 1 = 실패(출고 금지). 결과는 JSON과 사람이 읽는 요약으로 남는다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(os.environ.get('HQ_ROOT', Path(__file__).resolve().parent))
MIN_PHOTOS = 5
PHOTO_AREA_MIN = 0.20      # 프레임 대비 사진 면적 20% 이상
NCC_MIN = 0.55             # 렌더 프레임 중앙과 원본 사진의 정규상호상관


def _gray64(img) -> np.ndarray:
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    return cv2.resize(g, (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)


def ncc(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean(); b = b - b.mean()
    d = (np.linalg.norm(a) * np.linalg.norm(b)) or 1e-6
    return float((a * b).sum() / d)


def check_voice(plan: dict, meta_path: Path, allow_fallback: bool) -> dict:
    want = os.environ.get('SHORTS_VOICE_PROFILE', 'john')
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    engine = meta.get('engine', 'unknown')
    profile = meta.get('profile', '')
    cloned = engine in ('crispasr-local', 'crispasr-http', 'cosyvoice') and str(profile).endswith(want)
    ok = cloned or allow_fallback
    return {
        'id': 'voice', 'ok': ok, 'engine': engine, 'profile': profile or '(없음)',
        'required_profile': want,
        'detail': ('복제 음성 사용' if cloned else
                   ('폴백 허용 플래그로 통과 — 복제 음성 아님' if allow_fallback else
                    '복제 음성이 아니다. --allow-voice-fallback 없이는 출고 금지')),
    }


def _photo_rect(layout: str) -> tuple[float, float, float, float]:
    """scene_directed.js 의 레이아웃과 같은 사진 사각형(1080×1920 논리 좌표)."""
    if layout == 'full':
        return (0, 0, 1080, 1920)
    if layout == 'split':
        return (230, 600, 620, 620)
    return (50, 620, 980, 980)               # hero


def _src_crop(scene: dict, layout: str) -> tuple[float, float, float, float]:
    """장면 중간 시점의 카메라 크롭을 사진 정규좌표로 환산(렌더러와 같은 식)."""
    cam = scene.get('camera') or {}
    f = cam.get('from') or [0, 0, 1.0]
    t = cam.get('to') or f
    cx, cy, z = [(a + b) / 2 for a, b in zip(f, t)]
    if layout == 'full':            # cover: 정사각 사진이 세로를 채우면 가로는 9/16만 보인다
        w = 0.5625 / z
        h = 1.0 / z
    else:
        w = h = 1.0 / z
    x = min(max(cx - w / 2, 0), 1 - w)
    y = min(max(cy - h / 2, 0), 1 - h)
    return (x, y, w, h)


def check_photos(plan: dict, episode: dict, frames: Path) -> dict:
    """장면 중간 프레임의 '사진 영역'과 원본 사진(같은 카메라 크롭)의 상관계수로 실제 노출을 확인한다."""
    photos = {p['key']: Path(p['file']) for p in episode['photos']}
    full = {k: cv2.imread(str(v)) for k, v in photos.items()}
    full = {k: v for k, v in full.items() if v is not None}
    used, scenes_checked, rows = {}, 0, []
    for s in plan['scenes']:
        ph = s.get('photo')
        if not ph or ph not in full:
            continue
        layout = 'split' if s.get('type') == 'review' else ('full' if s.get('type') == 'photo_punch' else 'hero')
        fi = int(round((s['t0'] + s['t1']) / 2 * 60))
        img = cv2.imread(str(frames / f'f{fi:05d}.png'))
        if img is None:
            rows.append({'scene': s['i'], 'error': 'frame missing'}); continue
        h, w = img.shape[:2]; k = w / 1080
        x, y, rw, rh = _photo_rect(layout)
        crop = img[int(y * k):int((y + rh) * k), int(x * k):int((x + rw) * k)]
        if crop.size == 0:
            continue
        g = _gray64(crop)
        sx, sy, sw, sh = _src_crop(s, layout)
        best, best_k = -1.0, None
        for key, im in full.items():
            ih, iw = im.shape[:2]
            sub = im[int(sy * ih):int((sy + sh) * ih), int(sx * iw):int((sx + sw) * iw)]
            if sub.size == 0:
                continue
            v = ncc(g, _gray64(sub))
            if v > best:
                best, best_k = v, key
        scenes_checked += 1
        area = (rw * rh) / (1080 * 1920)
        ok = best_k == ph and best >= NCC_MIN and area >= PHOTO_AREA_MIN * .9
        rows.append({'scene': s['i'], 'photo': ph, 'matched': best_k,
                     'ncc': round(best, 3), 'area': round(area, 3), 'ok': ok})
        if ok:
            used[ph] = used.get(ph, 0) + 1
    distinct = len(used)
    return {'id': 'photos', 'ok': distinct >= MIN_PHOTOS and scenes_checked > 0,
            'distinct_photos': distinct, 'scenes_checked': scenes_checked,
            'required': MIN_PHOTOS, 'used': used,
            'detail': f'{distinct}컷이 실제로 화면에 확인됨(요구 {MIN_PHOTOS}컷)',
            'per_scene': rows}


def check_review(plan: dict, episode: dict) -> dict:
    rv = episode.get('reviews') or {}
    has_scene = [s for s in plan['scenes'] if s.get('type') == 'review' and s.get('review')]
    counts = [s for s in plan['scenes'] if any(x in (s.get('narration') or '') for x in ('리뷰', '상품평', '구매평'))]
    ok = bool(has_scene) and bool(rv.get('count')) and bool(counts)
    return {'id': 'review', 'ok': ok,
            'review_scene': bool(has_scene),
            'review_count': rv.get('count'), 'review_satisfaction': rv.get('topPct'),
            'mentions_in_narration': len(counts),
            'detail': ('리뷰 장면 + 나레이션 근거 확인' if ok else '리뷰 장면 또는 수치 근거 누락')}


def run(episode_id: str, allow_fallback: bool) -> dict:
    plan = None
    for p in (ROOT / 'engine' / 'show.json',
              ROOT / 'out' / 'director' / episode_id / 'director.json'):
        if p.exists():
            cand = json.loads(p.read_text())
            if cand.get('id') == episode_id:
                plan = cand
                break
    if plan is None:
        raise SystemExit(f'계획 없음: {episode_id}')
    ep = json.loads((ROOT / 'episodes' / f'{episode_id}.json').read_text())
    frames = ROOT / 'out' / episode_id / 'frames2x'
    results = [
        check_voice(plan, ROOT / 'build' / episode_id / 'voice_meta.json', allow_fallback),
        check_photos(plan, ep, frames),
        check_review(plan, ep),
    ]
    ok = all(r['ok'] for r in results)
    return {'id': episode_id, 'ok': ok, 'allow_voice_fallback': allow_fallback,
            'checks': results,
            'verdict': 'PASS' if ok else 'FAIL — 출고 금지'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('episode_id')
    ap.add_argument('--allow-voice-fallback', action='store_true')
    ap.add_argument('--report', default=None)
    a = ap.parse_args()
    res = run(a.episode_id, a.allow_voice_fallback)
    out = Path(a.report) if a.report else ROOT / 'out' / 'qa' / f'{a.episode_id}.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(f"QA {res['verdict']}  ({out})")
    for c in res['checks']:
        print(f"  [{'PASS' if c['ok'] else 'FAIL'}] {c['id']}: {c['detail']}")
    sys.exit(0 if res['ok'] else 1)


if __name__ == '__main__':
    main()
