"""HQ 빌드 오케스트레이터.

  python3 build_hq.py 01-clean-drop            # 자산 준비 → 4K60 프레임 → x264 High
  python3 build_hq.py 01-clean-drop --frames 120 --crf 16   # 부분 렌더(프리뷰/벤치)
  python3 build_hq.py --all                    # STORY 1주일치 일괄(배치 스크립트가 호출)

타임라인·나레이션은 v3(work/shorts_v3)에서 이미 확정된 값을 그대로 쓴다 —
같은 대본으로 v3와 HQ를 A/B 비교하기 위해서다. 새 대본은 v3/shows.py에 추가한 뒤
`python3 work/shorts_v3/build.py tts <id>`로 나레이션만 먼저 뽑으면 된다.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
V3 = Path(os.environ.get('SHORTS_V3', ROOT.parent / 'shorts_v3'))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'engine'))

import assets_prep  # noqa: E402
import render as R  # noqa: E402


def load_show(show_id: str) -> dict:
    p = V3 / 'build' / show_id / 'show.json'
    if not p.exists():
        raise SystemExit(f'타임라인 없음: {p}  (먼저 work/shorts_v3/build.py tts {show_id})')
    return json.load(open(p))


def prepare(show: dict) -> Path:
    assets_prep.stage(show)
    (ROOT / 'engine' / 'show.json').write_text(json.dumps(show, ensure_ascii=False))
    master = V3 / 'build' / show['id'] / 'master.wav'
    if not master.exists():
        raise SystemExit(f'마스터 오디오 없음: {master}')
    return master


def build(show_id: str, max_frames: int | None = None, crf: int = 16, preset: str = 'slow'):
    show = load_show(show_id)
    master = prepare(show)
    out = ROOT / 'out' / f'{show_id}-4k.mp4'
    print(f"[{show_id}] {show['cfg']['total']}s → {out}")
    R.render_frames(show, max_frames)
    R.encode(show, master, out, crf=crf, preset=preset)
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('show_id', nargs='*')
    ap.add_argument('--frames', type=int, default=None)
    ap.add_argument('--crf', type=int, default=16)
    ap.add_argument('--preset', default='slow')
    ap.add_argument('--all', action='store_true')
    a = ap.parse_args()
    ids = a.show_id or ([p.name for p in sorted((V3 / 'build').iterdir()) if (p / 'show.json').exists()] if a.all else [])
    if not ids:
        raise SystemExit('show id를 주세요 (또는 --all)')
    for sid in ids:
        build(sid, a.frames, a.crf, a.preset)
