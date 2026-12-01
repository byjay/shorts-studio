#!/usr/bin/env python3
"""에피소드 1편에서 프레임 몇 장만 PNG 로 뽑는다 (렌더·인코딩 없이 육안 확인).

전체 MP4 를 3~5분 기다리지 않고 타이포·사진 배치를 확인하는 도구다. 실제 렌더와
**같은 코드 경로**(studio.pipeline.mount / compose_frame)를 쓰므로, 여기서 본
프레임이 곧 영상 프레임이다.

    python3 tools/preview_frames.py --prep state/factory/staging/7232503577/prep.json \
        --out /workspace/work/typo_fix/probe
    python3 tools/preview_frames.py --episode out/x/episode.json --times 1.0,4.5
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from studio import pipeline as SP  # noqa: E402

XFADE = 0.22
LEAD, GAP = 0.20, 0.06


def _wav_dur(path: str) -> float | None:
    try:
        with wave.open(path) as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:  # noqa: BLE001
        return None


def timeline_for(scenes: list[dict]) -> list[tuple[float, float, float]]:
    tl, t = [], 0.0
    for sc in scenes:
        dur = _wav_dur(str(sc.get("audio") or "")) or 1.6
        total = max(1.15, dur + LEAD + GAP)
        tl.append((t, t + total, total))
        t += total - XFADE
    return tl


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="preview_frames")
    ap.add_argument("--prep", default="", help="factory staging prep.json (episode 포함)")
    ap.add_argument("--episode", default="", help="episode dict JSON")
    ap.add_argument("--times", default="", help="초 단위 목록(쉼표). 없으면 각 장면 중반")
    ap.add_argument("--scene", default="", help="장면 지정 렌더 'i:p' 목록(예: 0:0.9,2:0.85) — 오디오 없이도 컷 확인")
    ap.add_argument("--dur", type=float, default=4.0, help="--scene 용 장면 길이(초)")
    ap.add_argument("--out", default="", help="출력 폴더")
    args = ap.parse_args(argv)

    if args.prep:
        data = json.loads(Path(args.prep).read_text(encoding="utf-8"))
        ep = data.get("episode") or data
    elif args.episode:
        data = json.loads(Path(args.episode).read_text(encoding="utf-8"))
        ep = data.get("episode") or data
    else:
        print("--prep 또는 --episode 가 필요하다", file=sys.stderr)
        return 2

    scenes = ep["scenes"]
    tl = timeline_for(scenes)
    if args.scene:
        # 오디오 파일 없이 특정 장면의 특정 진행률 프레임만 뽑는다(WAV 없이 비교 컷 만들 때).
        tl = [(i * args.dur, (i + 1) * args.dur, args.dur) for i in range(len(scenes))]
    out = Path(args.out or "/workspace/work/typo_fix/probe")
    out.mkdir(parents=True, exist_ok=True)
    staged, looks, cams = SP.mount(scenes)
    captions = ep.get("captions", True) is not False

    if args.scene:
        picks = []
        for item_s in args.scene.replace(" ", "").split(","):
            if not item_s:
                continue
            i_s, p_s = item_s.split(":")
            picks.append((int(i_s), float(p_s)))
        times = [round((s0 + p_s * d), 3) for i, p_s in picks for (s0, _s1, d) in [tl[i]]]
        labels = [f"cut{i:02d}" for i, _p in picks]
    elif args.times:
        times = [float(x) for x in args.times.replace(" ", "").split(",") if x]
        labels = None
    else:
        times = [round((s0 + s1) / 2 + (s1 - s0) * 0.18, 2) for s0, s1, _d in tl]
        labels = None

    written = []
    for i, t in enumerate(times):
        im = SP.compose_frame(t, tl, cams, scenes, staged, looks, captions=captions)
        tag = labels[i] if labels else f"{t:.2f}s"
        p = out / f"frame_{i:02d}_{tag}.png"
        im.save(p)
        written.append(dict(t=t, path=str(p)))
        print(f"{t:6.2f}s → {p}")
    print(json.dumps(dict(frames=written, timeline=tl), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
