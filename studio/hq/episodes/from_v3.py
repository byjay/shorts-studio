"""v3 대본 데이터 → 디렉터 입력(episode JSON).

  python3 episodes/from_v3.py 02-qcy-t13

산출: episodes/<id>.json  (사진 절대경로 + 상품 + 리뷰 + 확인된 스펙만)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path('/workspace/work/shorts_hq')
V3 = ROOT.parent / 'shorts_v3'
sys.path.insert(0, str(V3))
from shows import SHOWS  # noqa: E402


def build(sid: str) -> dict:
    s = json.loads(json.dumps(SHOWS[sid]))
    p = s['product']
    gdir = V3 / 'assets' / 'gallery' / sid
    photos = []
    for n, idx in enumerate(s.get('gallery', []), start=1):
        f = gdir / f'{idx:02d}.jpg'
        if not f.exists():
            continue
        photos.append({'key': f'g{n:02d}', 'file': str(f),
                       'caption': (s.get('galleryCaptions') or [])[n - 1] if n - 1 < len(s.get('galleryCaptions', [])) else ''})
    rev = {}
    for b in s['beats']:
        if b['type'] == 'review':
            d = b['data']
            rev = {'count': d.get('count'), 'topPct': d.get('topPct'),
                   'dist': d.get('dist'), 'pros': d.get('pros'), 'cons': d.get('cons')}
        if b['type'] == 'spec':
            rev.setdefault('spec_line', b.get('voice'))
    cons = (rev.get('cons') or [''])
    return {
        'id': sid,
        'duration_target_s': 30,
        'product': {'name': p['name'], 'brand': p['brand'], 'price': p['price'],
                    'origin': p['origin'], 'discount': p['discount'],
                    'linkNo': p.get('linkNo', 1), 'slug': p.get('slug', ''),
                    'badgeName': p.get('badgeName', ''), 'model': p.get('model', '')},
        'photos': photos,
        'pdp': {
            'confirmed': [x for x in [rev.get('spec_line')] if x],
            'note': '상세페이지 인쇄 문구는 사진에서 추출해 쓴다. 여기에는 확인된 것만 넣는다.',
        },
        'reviews': {
            'count': rev.get('count'), 'topPct': rev.get('topPct'),
            'distribution': rev.get('dist'), 'pros': rev.get('pros'),
            'cons': cons,
            'source': '쿠팡 상품평 화면(2026-11-30)',
        },
        'theme': s.get('theme'),
    }


if __name__ == '__main__':
    sid = sys.argv[1]
    ep = build(sid)
    out = ROOT / 'episodes' / f'{sid}.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(ep, ensure_ascii=False, indent=1))
    print(f'{out}  photos={len(ep["photos"])}  reviews={ep["reviews"]["count"]}')
