"""디렉터 지시서(director.json) → 4K60 MP4.

  python3 build_directed.py out/director/02-qcy-t13/director.json

하는 일
 1) 장면별 나레이션 TTS(edge-tts, 존 님 복제 엔진은 SHORTS_TTS_URL/CRISPASR_BIN 있으면 자동)
 2) 장면 길이 = max(지시 최소 길이, 나레이션+0.5초) → 타임라인
 3) 사진 2160px 업스케일 + 배경용 블러 썸네일 생성
 4) BGM·SFX 믹스(-14 LUFS) → 프레임 렌더(index_directed.html) → x264 High 세그먼트 인코딩
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'engine'))

import audio as A  # noqa: E402
import render as R  # noqa: E402

FPS = 60
MAX_W = 2160


def upscale(im: Image.Image) -> Image.Image:
    w, h = im.size
    if max(w, h) >= MAX_W:
        return im
    k = MAX_W / max(w, h)
    big = im.resize((round(w * k), round(h * k)), Image.LANCZOS)
    return big.filter(ImageFilter.UnsharpMask(radius=1.2, percent=80, threshold=2))


def stage(plan: dict, episode: dict) -> dict:
    d = ROOT / 'assets' / plan['id']
    d.mkdir(parents=True, exist_ok=True)
    photos, bg = {}, {}
    for p in episode['photos']:
        dst = d / f"{p['key']}.png"
        if not dst.exists():
            upscale(Image.open(p['file']).convert('RGB')).save(dst)
        photos[p['key']] = f"img/{p['key']}.png"
        bdst = d / f"{p['key']}_bg.jpg"
        if not bdst.exists():
            im = Image.open(p['file']).convert('RGB')
            im.thumbnail((120, 120), Image.LANCZOS)
            im.filter(ImageFilter.GaussianBlur(6)).save(bdst, quality=82)
        bg[p['key']] = f"img/{p['key']}_bg.jpg"
    link = ROOT / 'engine' / 'img'
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(d)
    (ROOT / 'engine' / 'assets.json').write_text(json.dumps({'photos': photos, 'bg': bg}))
    return {'photos': photos, 'bg': bg}


def tts(plan: dict, voice='ko-KR-SunHiNeural', rate='+22%') -> dict:
    vdir = ROOT / 'build' / plan['id'] / 'voice'
    vdir.mkdir(parents=True, exist_ok=True)
    for i, s in enumerate(plan['scenes']):
        wav = vdir / f'v{i:02d}.wav'
        meta = vdir / f'v{i:02d}.json'
        txt = s['narration'].strip()
        if not txt:
            s['voiceDur'] = 0.0
            continue
        if wav.exists() and meta.exists() and json.loads(meta.read_text()).get('text') == txt:
            s['voiceDur'] = float(json.loads(meta.read_text())['dur'])
            continue
        dur = A.tts_line(txt, voice, rate, str(wav))
        meta.write_text(json.dumps({'dur': dur, 'text': txt}, ensure_ascii=False))
        s['voiceDur'] = round(dur, 3)
        print(f'  tts {i} {dur:.2f}s {txt[:24]}', flush=True)
    meta_out = ROOT / 'build' / plan['id'] / 'voice_meta.json'
    meta_out.write_text(json.dumps({
        'engine': 'edge-tts', 'profile': voice,
        'cloned': False,
        'fallback': '로컬 복제(CrispASR) 24자 285초 초과 — 30초 대본은 GPU/HTTP 엔진 필요',
        'shorts_voice_profile': os.environ.get('SHORTS_VOICE_PROFILE', 'john'),
    }, ensure_ascii=False, indent=1))
    return vdir


def timeline(plan: dict) -> dict:
    t = 0.0
    for s in plan['scenes']:
        d = max(float(s.get('min_dur', 2.2)), float(s.get('voiceDur', 0)) + 0.55)
        d = max(1.5, d)   # 나레이션이 길면 장면도 늘린다(겹침 방지)
        s['t0'] = round(t, 3)
        s['t1'] = round(t + d, 3)
        s['dur'] = round(d, 3)
        t += d
    plan['cfg'] = {'total': round(t + 0.35, 3), 'fps': FPS}
    return plan


def main(director_path: str):
    plan = json.loads(Path(director_path).read_text())
    episode = json.loads((ROOT / 'episodes' / f"{plan['id']}.json").read_text())
    stage(plan, episode)
    vdir = tts(plan)
    timeline(plan)
    (ROOT / 'engine' / 'show.json').write_text(json.dumps(plan, ensure_ascii=False))
    build = ROOT / 'build' / plan['id']
    build.mkdir(parents=True, exist_ok=True)
    A.build_audio(plan, plan['scenes'], plan['cfg']['total'], str(build / 'mix.wav'), str(vdir))
    A.master(str(build / 'mix.wav'), str(build / 'master.wav'))
    print('  LUFS', A.measure_lufs(str(build / 'master.wav')))
    out = ROOT / 'out' / f"{plan['id']}-directed-4k.mp4"
    os.environ['HQ_PAGE'] = '/engine/index_directed.html'
    R.render_frames(plan)
    R.encode(plan, build / 'master.wav', out)
    return out


if __name__ == '__main__':
    print(main(sys.argv[1]))
