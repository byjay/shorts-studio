#!/usr/bin/env python3
"""구간 병렬 렌더 — 2코어 박스에서 30초 편을 300초 안에 끝내기 위한 도구.

프레임은 `f` 의 순수 함수라 **구간으로 잘라 동시에 그린 뒤 이어붙여도 결과가 같다**.
이 도구는 구간 비디오만 만들고, 마지막에 오디오를 붙여 납품 MP4 로 합친다.

    # 4구간 중 0,1 을 한 프로세스씩(총 2) 병렬로
    python3 tools/render_parallel.py --episode out/ep/episode.json --out out/ep --seg 4 --run 0,1
    python3 tools/render_parallel.py --episode out/ep/episode.json --out out/ep --seg 4 --run 2,3
    # 합치기 + QA
    python3 tools/render_parallel.py --episode out/ep/episode.json --out out/ep --seg 4 --concat
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from studio import pipeline as SP  # noqa: E402
from studio import qa as QA  # noqa: E402


def load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("episode") or data


def write_srt(ep: dict, timeline: list, video: str) -> str:
    """합친 영상 옆에 자막을 쓴다 — 순차 렌더(`pipeline.render`)와 같은 규칙·같은 타임라인.

    2026-12-01 수리: 구간 병렬 경로는 자막 파일을 아예 만들지 않아, 무인 라인이
    낸 모든 상품 편에 .srt 가 없었다(업로드·감수 단계가 기다리는 산출물). 프레임에
    구운 자막과 같은 timeline 을 쓰므로 음성과 자막이 같은 시작·끝을 갖는다.
    """
    path = os.path.splitext(video)[0] + ".srt"
    with open(path, "w", encoding="utf-8") as fh:
        for i, ((s0, s1, _), sc) in enumerate(zip(timeline, ep["scenes"]), 1):
            line = str(sc.get("line") or "").strip()
            if not line:
                continue
            fh.write(f"{i}\n{SP.ts(s0)} --> {SP.ts(max(s0 + 0.4, s1 - SP.XFADE))}\n{line}\n\n")
    return path


def srt_sync(srt: str, duration_s: float | None) -> dict:
    """자막 마지막 끝과 영상 길이의 차이 — 음성/자막 싱크를 숫자로 남긴다."""
    if not srt or not os.path.exists(srt):
        return {}
    last = 0.0
    cues = 0
    for line in open(srt, encoding="utf-8", errors="replace"):
        if "-->" not in line:
            continue
        cues += 1
        try:
            last = max(last, float(line.split("-->")[1].strip().split(":")[2].replace(",", "."))
                       + int(line.split("-->")[1].strip().split(":")[0]) * 3600
                       + int(line.split("-->")[1].strip().split(":")[1]) * 60)
        except (ValueError, IndexError):
            continue
    return dict(cues=cues, last_end_s=round(last, 2),
                delta_s=round(abs(last - float(duration_s)), 2) if duration_s else None)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seg", type=int, default=4)
    ap.add_argument("--run", default="", help="이번 호출에서 만들 구간 번호(쉼표)")
    ap.add_argument("--concat", action="store_true")
    args = ap.parse_args(argv)

    ep = load(Path(args.episode))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    timeline, total, voices = SP.timeline_for(ep["scenes"], None)
    n_frames = int(round(total * SP.FPS))
    bounds = [round(i * n_frames / args.seg) for i in range(args.seg + 1)]

    if args.run:
        picks = [int(x) for x in args.run.replace(" ", "").split(",") if x != ""]
        procs = []
        for k in picks:
            seg_path = str(out / f"seg_{k:02d}.mp4")
            cmd = [sys.executable, __file__, "--episode", args.episode, "--out", args.out,
                   "--seg", str(args.seg), "--one", str(k)]
            procs.append(subprocess.Popen(cmd))
        rc = max(p.wait() for p in procs)
        return rc

    if args.concat:
        segs = [str(out / f"seg_{k:02d}.mp4") for k in range(args.seg)]
        missing = [s for s in segs if not os.path.exists(s)]
        if missing:
            print(json.dumps(dict(ok=False, missing=missing), ensure_ascii=False))
            return 2
        wav = SP.build_mix(ep, ep["scenes"], timeline, total, voices, str(out))
        video = str(out / f"{ep['id']}.mp4")
        SP.concat_segments(segs, wav, video)
        srt = write_srt(ep, timeline, video)
        res = QA.check(video)
        sync = srt_sync(srt, res.get("duration_s"))
        (out / "qa.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(dict(out=video, passed=res["passed"], duration_s=res.get("duration_s"),
                              size_bytes=os.path.getsize(video), srt=srt, srt_cues=sync.get("cues"),
                              srt_sync_delta_s=sync.get("delta_s"),
                              checks=res["checks"]), ensure_ascii=False))
        return 0 if res["passed"] else 1

    ap.error("--run 또는 --concat 이 필요하다")


def one(ep_path: str, out: Path, seg: int, k: int) -> int:
    """구간 하나만 렌더한다(자식 프로세스 진입점)."""
    ep = load(Path(ep_path))
    timeline, total, _voices = SP.timeline_for(ep["scenes"], None)
    n_frames = int(round(total * SP.FPS))
    bounds = [round(i * n_frames / seg) for i in range(seg + 1)]
    seg_path = str(out / f"seg_{k:02d}.mp4")
    info = SP.render_segment(ep, (bounds[k], bounds[k + 1]), seg_path)
    print(json.dumps(dict(seg=k, **info), ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    argv = sys.argv[1:]
    if "--one" in argv:
        i = argv.index("--one")
        k = int(argv[i + 1])
        del argv[i:i + 2]
        args = argparse.ArgumentParser()
        args.add_argument("--episode", required=True)
        args.add_argument("--out", required=True)
        args.add_argument("--seg", type=int, default=4)
        a = args.parse_args(argv)
        raise SystemExit(one(a.episode, Path(a.out), a.seg, k))
    raise SystemExit(main())
