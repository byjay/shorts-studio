"""Scene-by-Scene Director — 크롤링 데이터를 '연출 지시서'로 바꾼다.

입력: 상품 실물 사진 5~10장 + 상세페이지 스펙 + 실구매 리뷰 요약/장단점 + 가격
출력: ① 기계가 그대로 먹는 scene JSON ② 사람이 읽는 연출 리포트 MD

원칙
- 모든 문장·수치는 입력에 있는 것만. 없는 효능/1위/최저가 금지.
- 사진을 영상 내내 크게 돌린다(장면마다 photo 1컷, 텍스트만 장면은 최대 2개).
- 규칙은 director/rules.json 에서 읽고, REA 역분석 결과도 거기에만 쌓는다.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import client

ROOT = Path(os.environ.get('HQ_ROOT', Path(__file__).resolve().parents[1]))
RULES = ROOT / 'director' / 'rules.json'

SCENE_TYPES = ['hook', 'proof', 'photo_punch', 'review', 'price', 'cta']
MOVES = ['zoom_in', 'zoom_out', 'pan_left', 'pan_right', 'pan_up', 'parallax', 'static']
TRANSITIONS = ['cut', 'whip_left', 'whip_up', 'zoom_punch', 'dissolve']
SFX = ['whoosh', 'pop', 'click', 'riser', 'impact', 'cash']


# ---------------------------------------------------------------- vision
def describe_photos(photos: list[dict], cache: Path) -> dict:
    """사진에 실제로 인쇄된 텍스트·보이는 것만 뽑는다(추측 금지). 결과는 캐시."""
    if cache.exists():
        return json.loads(cache.read_text())
    out = {}
    batch = 2
    vis = ROOT / 'out' / 'director' / '_vis'
    vis.mkdir(parents=True, exist_ok=True)
    for i in range(0, len(photos), batch):
        chunk = photos[i:i + batch]
        small = []
        for ph in chunk:
            from PIL import Image
            dst = vis / f"{ph['key']}.jpg"
            if not dst.exists():
                im = Image.open(ph['file']).convert('RGB')
                im.thumbnail((720, 720), Image.LANCZOS)
                im.save(dst, quality=88)
            small.append({'key': ph['key'], 'file': str(dst)})
        prompt = (
            "너는 한국 쇼핑 상세페이지 사진 분석가다. 아래 사진 각각에 대해 화면에 실제로 보이는 것만 적어라. "
            "추측·일반상식으로 없는 스펙을 만들지 마라.\n"
            f"사진 번호: {', '.join(p['key'] for p in chunk)}\n"
            "JSON만 출력: {\"photos\":[{\"key\":\"g01\",\"subject\":\"한 줄\",\"printed_text\":[\"사진에 인쇄된 글자 그대로\"],"
            "\"spec_numbers\":[\"30시간\",\"BT 5.1\"],\"highlight\":\"강조해서 짚을 만한 영역 설명\","
            "\"crop_focus\":[0.0,0.0,1.0,1.0]}]}\n"
            "crop_focus 는 이 사진에서 가장 중요한 부분의 [x,y,w,h] (0~1)."
        )
        try:
            r = client.call(prompt, image_paths=[Path(p['file']) for p in small], temperature=0.1,
                            timeout=90, max_tokens=2048)
            for item in r.get('photos', []):
                out[item['key']] = item
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(out, ensure_ascii=False, indent=1))
        except Exception as e:  # noqa: BLE001
            for p in chunk:
                out.setdefault(p['key'], {'key': p['key'], 'subject': p.get('caption', ''),
                                          'printed_text': [], 'spec_numbers': [],
                                          'highlight': '', 'crop_focus': [0, 0, 1, 1],
                                          '_error': str(e)})
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return out


# ---------------------------------------------------------------- plan
def plan(episode: dict, notes: dict) -> dict:
    rules = json.loads(RULES.read_text())
    target = episode.get('duration_target_s', 30)
    photos_desc = '\n'.join(
        f"- {k}: {v.get('subject','')} | 인쇄문구 {v.get('printed_text', [])} | 스펙숫자 {v.get('spec_numbers', [])}"
        f" | 강조점 {v.get('highlight','')}"
        for k, v in notes.items())
    prompt = f"""너는 한국 쇼핑 숏폼(9:16, 30초) 연출 감독이다. 아래 '규칙'과 '입력 데이터'만으로 장면별 연출 지시서를 만든다.

[규칙]
{json.dumps(rules, ensure_ascii=False)}

[입력 데이터]
상품: {json.dumps(episode['product'], ensure_ascii=False)}
사진({len(notes)}장):
{photos_desc}
상세 스펙/주장: {json.dumps(episode.get('pdp', {}), ensure_ascii=False)}
리뷰: {json.dumps(episode.get('reviews', {}), ensure_ascii=False)}
목표 길이: {target}초

[요구]
- 장면 9~13개. 각 장면 길이 1.6~4.2초, 합계 {target}±3초.
- 사진은 5장 이상 서로 다르게 쓰고, 각 장면 photo 에 사진 key 를 넣는다(텍스트만 장면은 최대 2개, photo=null).
- 나레이션(narration)은 부산 아저씨 반말. 한 장면 18~34자. 리뷰의 단점을 최소 1회 언급. 없는 스펙 창작 금지.
- camera: move(허용 목록), from/to 는 사진 안 크롭 [x,y,zoom] (0~1, zoom 1.0~1.25).
- emphasis: 사진 위에 짚을 영역 최대 2개 [x,y,w,h,label(6자 이하)].
- headline(8~12자, 최대 2줄), kicker(선택), stat(숫자 하나), price(가격 장면만), review(리뷰 장면만), sfx(0~2), transition.
- 근거(evidence)에 그 장면이 쓰는 입력 수치를 적는다.

JSON만 출력:
{{"scenes":[{{"type":"hook","photo":"g01","camera":{{"move":"zoom_in","from":[0,0,1.0],"to":[0.05,0.05,1.12]}},
 "emphasis":[{{"x":0.1,"y":0.4,"w":0.3,"h":0.2,"label":"ENC"}}],"kicker":"리뷰 4만",
 "headline":["한 알이면 끝"],"sub":"","stat":null,"price":null,"review":null,
 "sfx":["whoosh"],"transition":"zoom_punch","narration":"...","min_dur":2.2,"evidence":["리뷰 42,202개"]}}]}}
"""
    raw = client.call(prompt, temperature=0.45, max_tokens=8192)
    scenes = raw.get('scenes') or []
    if not scenes:
        raise RuntimeError('디렉터가 장면을 만들지 못했다')
    return validate({'id': episode['id'], 'format': {'w': 1080, 'h': 1920, 'fps': 60},
                     'product': episode['product'], 'scenes': scenes}, episode)


def _num(v):
    import re
    m = re.search(r'[\d,]+(?:\.\d+)?', str(v))
    return float(m.group().replace(',', '')) if m else None


def _norm_stat(st):
    """'30시간' 같은 문자열도 {to, suffix, label} 로 정규화."""
    if not st:
        return None
    if isinstance(st, dict):
        st.setdefault('to', _num(st.get('value') or st.get('to') or 0) or 0)
        st['to'] = _num(st['to']) or 0
        return st
    txt = str(st)
    n = _num(txt)
    if n is None:
        return None
    suffix = txt.split(str(int(n)))[-1].strip() if str(int(n)) in txt else ''
    for cand in ('시간', '분', '원', '%', '개', 'g', 'mAh'):
        if cand in txt:
            suffix = cand
            break
    return {'to': n, 'suffix': suffix, 'label': ''}


def _norm_price(pr, product):
    if not pr:
        return None
    sale = pr.get('sale') or pr.get('current') or pr.get('price') or product.get('price')
    origin = pr.get('origin') or product.get('origin')
    disc = pr.get('discount') or pr.get('discount_rate') or product.get('discount')
    return {'sale': int(_num(sale) or product['price']), 'origin': int(_num(origin) or 0),
            'discount': int(_num(disc) or 0)}


def validate(plan: dict, episode: dict) -> dict:
    prod = episode['product']
    seen_photos: set[str] = set()
    total = 0.0
    for i, s in enumerate(plan['scenes']):
        s.setdefault('type', 'proof')
        if s['type'] not in SCENE_TYPES:
            s['type'] = 'proof'
        cam = s.get('camera') or {}
        if cam.get('move') not in MOVES:
            cam['move'] = 'zoom_in'
        fr = cam.get('from') or [0, 0, 1.0]
        to = cam.get('to') or [0, 0, 1.1]
        cam['from'] = [round(float(x), 3) for x in (fr + [1.0])[:3]]
        cam['to'] = [round(float(x), 3) for x in (to + [1.1])[:3]]
        s['camera'] = cam
        if s.get('transition') not in TRANSITIONS:
            s['transition'] = 'cut'
        s['sfx'] = [x for x in (s.get('sfx') or []) if x in SFX][:2]
        if s.get('photo') and s['photo'] in [p['key'] for p in episode['photos']]:
            seen_photos.add(s['photo'])
        elif s.get('photo'):
            s['photo'] = None
        s['stat'] = _norm_stat(s.get('stat'))
        s['price'] = _norm_price(s.get('price'), episode['product'])
        hl = s.get('headline') or []
        if isinstance(hl, str):
            hl = [hl]
        s['headline'] = [str(x)[:14] for x in hl][:2]
        s['narration'] = str(s.get('narration', '')).strip()
        s['min_dur'] = float(min(4.4, max(1.5, s.get('min_dur') or 2.2)))
        total += s['min_dur']
        s['i'] = i
    rv = episode.get('reviews') or {}
    aspects = []
    for line in (rv.get('pros') or []):
        import re
        m = re.search(r'([가-힣]+)\s*(\d+)%', str(line))
        if m:
            aspects.append([m.group(1), int(m.group(2))])
    cons = ' · '.join(x for x in (rv.get('cons') or []) if x)[:46]
    for s_ in plan['scenes']:
        if s_['type'] == 'review':
            s_['review'] = {'count': rv.get('count', ''), 'topPct': rv.get('topPct', ''),
                            'aspects': aspects[:3], 'cons': cons}
    if len(seen_photos) < 5:
        # 사진을 5장 이상 쓰도록 강제 보정: 사진 장면의 photo 를 순환 배정
        pool = [p['key'] for p in episode['photos']]
        k = 0
        for s in plan['scenes']:
            if s['type'] in ('hook', 'proof', 'photo_punch', 'cta', 'review'):
                s['photo'] = pool[k % len(pool)]
                k += 1
        seen_photos = set(pool[:max(5, k)])
    plan['photo_count'] = len(seen_photos)
    plan['planned_seconds'] = round(total, 1)
    plan['product_meta'] = {'name': prod.get('name'), 'price': prod.get('price'),
                            'origin': prod.get('origin'), 'discount': prod.get('discount'),
                            'linkNo': prod.get('linkNo', 1)}
    return plan


# ---------------------------------------------------------------- report
def report_md(plan: dict, notes: dict, episode: dict) -> str:
    p = plan['product_meta']
    L = [f"# {p['name']} — 장면별 연출 지시서",
         '',
         f"- 상품: {p['name']} / {p['price']:,}원 (정가 {p['origin']:,}원, {p['discount']}% 할인)"
         f" / 프로필 링크 {p['linkNo']}번",
         f"- 장면 {len(plan['scenes'])}개 · 예상 {plan['planned_seconds']}초 · 사용 사진 {plan['photo_count']}컷",
         f"- 규칙 버전: {json.loads(RULES.read_text())['version']} (director/rules.json)",
         '',
         '| # | 시간 | 유형 | 사진 | 카메라 | 자막/숫자 | 나레이션 | 근거 | 전환·효과음 |',
         '|---|---|---|---|---|---|---|---|---|']
    t = 0.0
    for s in plan['scenes']:
        d = s['min_dur']
        span = f"{t:.1f}–{t + d:.1f}s"; t += d
        cam = s['camera']
        camtxt = f"{cam['move']} z{cam['from'][2]}→{cam['to'][2]}"
        if s.get('emphasis'):
            camtxt += ' · 강조 ' + ', '.join(e['label'] for e in s['emphasis'])
        txt = ' / '.join(s['headline']) if s['headline'] else ''
        if s.get('stat'):
            st = s['stat']
            txt += f" · 숫자 {st.get('from', 0)}→{st.get('to')}{st.get('suffix', '')}"
        if s.get('price'):
            txt += f" · {s['price'].get('sale'):,}원"
        if s.get('review'):
            txt += f" · 리뷰 {s['review'].get('count')}"
        L.append(f"| {s['i'] + 1} | {span} | {s['type']} | {s.get('photo') or '—'} | {camtxt} | "
                 f"{txt or '—'} | {s['narration']} | {', '.join(s.get('evidence', [])[:2])} | "
                 f"{s['transition']} · {', '.join(s['sfx']) or '—'} |")
    L += ['', '## 사진별 사용 메모', '']
    for k, v in notes.items():
        used = sum(1 for s in plan['scenes'] if s.get('photo') == k)
        L.append(f"- **{k}** ({used}회): {v.get('subject','')} — 인쇄문구 {', '.join(v.get('printed_text', [])[:6]) or '없음'}")
    L += ['', '## 연출 의도(요약)', '',
          '- 첫 2초: 실물 사진 1컷 + 숫자/반전 문장으로 스크롤을 멈춘다.',
          '- 중반: 사진 속 인쇄 스펙을 강조 박스로 짚어 "설명"이 아니라 "증거"를 보여준다.',
          '- 리뷰: 개수 → 만족도 → 항목 % 순서. 단점 1개를 반드시 넣어 광고 냄새를 지운다.',
          '- 가격: 정가 취소선과 판매가를 같은 프레임에. 마지막 컷에서 프로필 링크 번호를 다시.',
          '']
    return '\n'.join(L)


def make(episode_path: Path, out_dir: Path) -> dict:
    episode = json.loads(Path(episode_path).read_text())
    out_dir.mkdir(parents=True, exist_ok=True)
    notes = describe_photos(episode['photos'], out_dir / 'photos.json')
    p = plan(episode, notes)
    (out_dir / 'director.json').write_text(json.dumps(p, ensure_ascii=False, indent=1))
    (out_dir / 'director.md').write_text(report_md(p, notes, episode))
    return p


if __name__ == '__main__':
    import sys
    ep = Path(sys.argv[1])
    od = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / 'out' / 'director' / ep.stem
    pl = make(ep, od)
    print(f"{len(pl['scenes'])} scenes, {pl['planned_seconds']}s, photos {pl['photo_count']} -> {od}")
