"""미학 QA — 1:1 크롭 감사, 컷 팝 검출, 스쿼트(밝기 덩어리) 검사.

왜 필요한가
-----------
`studio/qa.py` 는 해상도·fps·코덱·LUFS 같은 **납품 규격**만 본다. 그런데 "이게 값싼
템플릿처럼 보인다"는 판정은 규격을 다 통과한 뒤에 나온다. 코드 애니메이션 쪽 작업 규율은
규격이 아니라 **눈으로 보는 감사**였다:

  ① 풀 프레임 + 서로 다른 3영역을 **1:1 실제 픽셀(600×450)** 로 잘라 본다
  ② "가장 목표와 안 닮은 3가지"를 정직하게 적는다
  ③ 연속 프레임 스트립으로 **모션**을 확인한다(정지 화면 3장은 모션을 못 본다)
  ④ 스쿼트 테스트: 눈을 가늘게 뜨면 **밝기 덩어리 3~5개**가 보여야 한다(0~2개면 밋밋, 6개+면 산만)

이 모듈은 ①③④ 중 **기계로 판정 가능한 부분**을 자동화한다. ②는 사람/모델의 몫이라
`honest_gaps` 로 넘겨 기록만 한다(추측으로 채우지 않는다).

사용:
    python3 -m studio.qa_aesthetic out/gisa-01-commute/gisa-01-commute.mp4
    python3 -m studio.qa_aesthetic --crops 5 --out /tmp/crops clip.mp4
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import numpy as np
from PIL import Image

PROBE_W, PROBE_H = 72, 128          # 팝 검출용 초소형 프레임(모션만 본다)


def _ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _meta(path: str) -> dict:
    """ffprobe 없이 ffmpeg -i 출력에서 폭·높이·fps 를 읽는다(이미지 의존 최소화)."""
    p = subprocess.run([_ffmpeg(), "-i", path], capture_output=True, text=True)
    txt = p.stderr
    w = h = fps = None
    for line in txt.splitlines():
        if "Video:" in line and "x" in line:
            part = line.split("Video:")[1]
            for tok in part.replace(",", " ").split():
                if tok.count("x") == 1 and tok.split("x")[0].isdigit() and tok.split("x")[1].isdigit():
                    w, h = int(tok.split("x")[0]), int(tok.split("x")[1])
                    break
            if "fps" in part:
                for tok in part.split():
                    if tok.endswith("fps"):
                        try:
                            num, den = tok[:-3].split("/")
                            fps = float(num) / float(den)
                        except Exception:
                            try:
                                fps = float(tok[:-3])
                            except Exception:
                                pass
    return {"width": w, "height": h, "fps": fps}


def luma_series(path: str, w: int = PROBE_W, h: int = PROBE_H) -> np.ndarray:
    """영상 전체를 초소형 luma 프레임 시퀀스로 디코드한다(스트리밍, 메모리 상수)."""
    cmd = [_ffmpeg(), "-v", "error", "-i", path, "-vf", f"scale={w}:{h}",
           "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n = w * h
    frames = []
    try:
        while True:
            buf = p.stdout.read(n)
            if not buf or len(buf) < n:
                break
            frames.append(np.frombuffer(buf, dtype=np.uint8).reshape(h, w))
    finally:
        p.stdout.close()
        p.wait()
    return np.stack(frames) if frames else np.zeros((0, h, w), dtype=np.uint8)


def frame_diffs(path: str) -> np.ndarray:
    """연속 프레임 평균 절대차(0..1). 컷 경계는 크고, 홀드는 0에 가깝다."""
    luma = luma_series(path).astype(np.float32) / 255.0
    if len(luma) < 2:
        return np.zeros(0, dtype=np.float32)
    return np.abs(np.diff(luma, axis=0)).mean(axis=(1, 2))


def pop_check(path: str, pop_max: float = 0.09, dead_hold_max: int = 24,
              severity: float = 0.25) -> dict:
    """컷 팝과 죽은 홀드 검출.

    pop     : 프레임 간 차이가 `pop_max`(휘도 평균절대차, 0..1)를 넘는 순간. 진단용 목록이다.
              의도적 플래시 컷(브랜드 전환)도 여기에 잡히므로 목록 자촴는 실패가 아니다.
    severe  : `severity` 를 넘는 차이 — 화면이 실제로 '번쩍'이는 사고. 이것만 실패로 본다.
    hold    : 차이가 1e-4 미만인 프레임이 `dead_hold_max` 를 넘게 이어지면 모션 없는 구간.
    """
    d = frame_diffs(path)
    if len(d) == 0:
        return {"frames": 0, "pops": [], "dead_holds": [], "max_diff": None,
                "median_diff": None, "ok": None, "reason": "프레임 없음"}
    pops = [{"frame": int(i) + 1, "diff": round(float(v), 4)}
            for i, v in enumerate(d) if v > pop_max]
    severe = [p for p in pops if p["diff"] > severity]
    holds, run_start = [], None
    for i, v in enumerate(d):
        if v < 1e-4:
            run_start = i if run_start is None else run_start
        else:
            if run_start is not None and i - run_start >= dead_hold_max:
                holds.append({"start": run_start, "end": i, "frames": i - run_start})
            run_start = None
    if run_start is not None and len(d) - run_start >= dead_hold_max:
        holds.append({"start": run_start, "end": len(d), "frames": len(d) - run_start})
    return {
        "frames": int(len(d) + 1),
        "pops": pops[:20],
        "pop_count": len(pops),
        "severe": severe[:10],
        "severe_count": len(severe),
        "dead_holds": holds[:10],
        "dead_hold_count": len(holds),
        "max_diff": round(float(d.max()), 4),
        "median_diff": round(float(np.median(d)), 4),
        "p95_diff": round(float(np.percentile(d, 95)), 4),
        "ok": (len(severe) == 0 and len(holds) == 0),
        "pop_max": pop_max,
        "severity": severity,
        "dead_hold_max": dead_hold_max,
    }


def value_masses(img: Image.Image, levels: int = 8, min_share: float = 0.02) -> dict:
    """스쿼트 테스트: 8×8로 줄여 밝기 덩어리가 몇 개인지 센다.

    각 칸의 휘도를 `levels` 단계로 나누고, 전체 면적의 `min_share` 이상을 차지하는
    단계만 '덩어리'로 센다. 목표는 3~5개. 2개 이하면 밋밋하고, 6개 이상이면 산만하다.
    """
    small = img.convert("L").resize((8, 8), Image.BOX)
    a = np.asarray(small, dtype=np.float32) / 255.0
    q = np.clip((a * levels).astype(int), 0, levels - 1)
    share = np.bincount(q.ravel(), minlength=levels) / float(q.size)
    masses = int((share >= min_share).sum())
    return {"masses": masses, "share": [round(float(s), 3) for s in share],
            "ok": 3 <= masses <= 5, "target": [3, 5]}


def grab(path: str, t: float, w: int | None = None, h: int | None = None) -> Image.Image:
    """영상의 한 시각 프레임을 이미지로. w/h 를 주면 그 크기로 스케일해 뽑는다."""
    vf = [] if not w else [f"scale={w}:{h}"]
    cmd = [_ffmpeg(), "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", path, "-frames:v", "1"]
    cmd += ["-vf", ",".join(vf)] if vf else []
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    p = subprocess.run(cmd, capture_output=True)
    raw = p.stdout
    if not raw:
        raise RuntimeError(f"프레임 추출 실패 t={t}")
    if not w:
        m = _meta(path)
        w, h = m["width"], m["height"]
    return Image.frombytes("RGB", (w, h), raw[: w * h * 3])


def crop_grid(path: str, times: list[float], out_dir: str, size=(600, 450),
              points=((0.5, 0.30), (0.5, 0.62), (0.5, 0.86))) -> list[str]:
    """지정 시각 × 지정 지점을 **1:1 실제 픽셀**로 잘라 PNG 로 저장한다.

    9:16 세로 영상의 1:1 크롭은 화면 폭을 넘으므로 폭 기준으로 자르고, 지점은
    (x_frac, y_frac) 로 준다. 저장 경로 목록을 돌려준다.
    """
    os.makedirs(out_dir, exist_ok=True)
    out = []
    for t in times:
        im = grab(path, t)
        cw, ch = size
        cw = min(cw, im.width)
        ch = min(ch, im.height)
        for i, (xf, yf) in enumerate(points):
            x = int(np.clip(xf * im.width - cw / 2, 0, im.width - cw))
            y = int(np.clip(yf * im.height - ch / 2, 0, im.height - ch))
            crop = im.crop((x, y, x + cw, y + ch))
            fp = os.path.join(out_dir, f"crop_t{t:05.1f}_p{i}.png")
            crop.save(fp)
            out.append(fp)
    return out


def report(path: str, crops: int = 3) -> dict:
    """팝·홀드 + (선택) 크롭·스쿼트. 판정 불가는 null 로 남긴다(추측 금지)."""
    m = _meta(path)
    fps = m["fps"] or 30.0
    pop = pop_check(path)
    out = {"file": os.path.basename(path), "width": m["width"], "height": m["height"],
           "fps": round(float(fps), 3), "pop": pop}
    if crops:
        dur = (pop.get("frames") or 1) / fps
        times = [dur * (i + 1) / (crops + 1) for i in range(crops)]
        squint = []
        for t in times:
            try:
                squint.append({"t": round(t, 2), **value_masses(grab(path, t))})
            except Exception as e:  # pragma: no cover
                squint.append({"t": round(t, 2), "masses": None, "ok": None, "reason": str(e)})
        out["squint"] = squint
        masses = [s.get("masses") for s in squint if s.get("masses") is not None]
        # 밝기 덩어리 3~5개가 목표다. 벗어나면 감점 사유로 기록하되, 실패 게이트는 아니다
        # (타입·제품 카드가 큰 프레임은 구조상 덩어리가 많아진다).
        out["squint_ok"] = (min(masses) >= 3 and max(masses) <= 5) if masses else None
        out["squint_note"] = ("3~5개 목표" if out["squint_ok"] else "목표 밖(감점 사유)") if masses else None
    out["ok"] = bool(pop.get("ok"))
    out["honest_gaps"] = []   # 사람/모델이 채우는 칸 — 비우면 '아직 안 봤다'는 뜻
    return out


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--crops", type=int, default=3, help="스쿼트 검사할 시각 수(0이면 생략)")
    ap.add_argument("--out", help="크롭 PNG 저장 폴더")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rep = report(a.video, a.crops)
    if a.out:
        fps = rep["fps"] or 30.0
        dur = rep["pop"]["frames"] / fps
        rep["crop_files"] = crop_grid(a.video, [dur * (i + 1) / (a.crops + 1)
                                                for i in range(max(1, a.crops))], a.out)
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
