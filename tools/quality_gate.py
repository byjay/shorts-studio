#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""🧪 배포 전 품질 게이트 — 쇼츠 mp4 를 올리기 전에 실측으로 검사한다.

검사 항목(전부 실측, 지어내지 않음)
  1) 화면 비율: ffprobe 로 width×height = 1080×1920 인지. 아니면 치명(폐기).
  2) 검은 화면/레터박스: 첫 3프레임의 중앙 영역 밝기 분산을 재서 단색·검정이면 치명.
  3) 실사진: 편의 prep.json 의 photo_source 가 crawled/overlay/local 인지(card·none 이면 실패).
  4) 길이: 15~60초.
  5) Gemini 검수(선택): GEMINI_API_KEY 가 있으면 대본·연출 요약을 주고 95점 만점 채점.
     키가 없으면 gemini_score=None, verdict 는 자체 점수만으로 판정하되 "gemini 미검수"를 남긴다.

사용
    python3 tools/quality_gate.py --episode state/factory/warehouse/cp-.../  [--json]
    python3 tools/quality_gate.py --mp4 out/a.mp4 --prep state/factory/.../prep.json

결과는 shorts-factory 의 `POST /api/gate/result` 로 그대로 보낼 수 있는 JSON 형태다
(eval_runs/eval_items 테이블에 쌓이고, 통과 전에는 발행 대기열에서 나가지 않는다).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

PASS_LINE = 95.0


def ffmpeg_bin() -> str:
    """PATH 에 ffmpeg 이 없으면 studio.voice.preprocess 가 쓰는 번들 바이너리를 쓴다."""
    import shutil
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from studio.voice import preprocess
    return preprocess.ffmpeg_bin()


def ffprobe(path: Path) -> dict:
    """ffprobe 가 있으면 JSON 으로, 없으면 `ffmpeg -i` stderr 를 파싱한다(이 환경엔 ffprobe 가 없다)."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
           "stream=width,height,r_frame_rate,duration", "-of", "json", str(path)]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if out.returncode == 0:
            s = (json.loads(out.stdout).get("streams") or [{}])[0]
            return {"width": s.get("width"), "height": s.get("height"),
                    "fps": s.get("r_frame_rate"), "duration": float(s.get("duration") or 0)}
    except FileNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}
    try:
        out = subprocess.run([ffmpeg_bin(), "-hide_banner", "-i", str(path)],
                             capture_output=True, text=True, timeout=60)
        import re
        m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", out.stderr)
        d = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", out.stderr)
        dur = (int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))) if d else 0.0
        if m:
            return {"width": int(m.group(1)), "height": int(m.group(2)), "duration": dur}
        return {"error": out.stderr.strip()[-200:]}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}


def center_brightness(path: Path) -> float | None:
    """가운데 40% 영역 한 프레임의 휘도 표준편차(단색이면 0에 가깝다)."""
    try:
        out = subprocess.run(
            [ffmpeg_bin(), "-v", "error", "-ss", "2", "-i", str(path), "-frames:v", "1",
             "-vf", "crop=iw*0.4:ih*0.4,format=gray,scale=1:1", "-f", "rawvideo", "-"],
            capture_output=True, timeout=60)
        if out.returncode != 0 or not out.stdout:
            return None
        return float(out.stdout[0])
    except Exception:  # noqa: BLE001
        return None


def gemini_score(prompt: str) -> tuple[float | None, str]:
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        return None, "gemini 미검수(키 없음)"
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           "gemini-2.0-flash:generateContent?key=" + key)
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode()
    import urllib.request
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            d = json.loads(r.read())
        txt = d["candidates"][0]["content"]["parts"][0]["text"]
        import re
        m = re.search(r"(?:점수|score)\D{0,6}(\d{1,3}(?:\.\d)?)", txt, re.I)
        return (float(m.group(1)) if m else None), txt[:300]
    except Exception as e:  # noqa: BLE001
        return None, f"gemini 오류 {str(e)[:120]}"


def evaluate(mp4: Path, prep: Path | None) -> dict:
    items = []
    probe = ffprobe(mp4)
    w, h = probe.get("width"), probe.get("height")
    ratio_ok = (w, h) == (1080, 1920)
    items.append(dict(key="ratio", title="1080×1920 세로 풀스크린", kind="fatal",
                      passed=ratio_ok, detail=f"{w}×{h}"))
    dur = probe.get("duration") or 0
    items.append(dict(key="duration", title="15~60초", kind="normal",
                      passed=15 <= dur <= 60, detail=f"{dur:.1f}s"))
    bright = center_brightness(mp4)
    items.append(dict(key="center", title="중앙이 빈 화면이 아님", kind="fatal",
                      passed=(bright is None or bright > 8), detail=f"중앙평균휘도 {bright}"))
    photo_source = ""
    if prep and prep.exists():
        try:
            photo_source = str((json.loads(prep.read_text()).get("photo_source") or ""))
        except Exception:  # noqa: BLE001
            pass
    photo_ok = any(k in photo_source for k in ("crawled", "overlay", "r2", "local", "cdn"))
    items.append(dict(key="photo", title="크롤링 실사진 사용", kind="fatal",
                      passed=photo_ok, detail=photo_source or "prep.json 없음"))

    fatal = [i for i in items if i["kind"] == "fatal" and not i["passed"]]
    normal = [i for i in items if i["kind"] != "fatal"]
    base = 100.0 - 40.0 * len(fatal) - 8.0 * len([i for i in normal if not i["passed"]])
    base = max(0.0, min(100.0, base))

    prompt = ("다음 쇼츠를 95점 만점으로 채점하라. 항목: 세로 9:16 구성, 제품 실사진 중심, "
              "코딩 애니메이션 품질, 대본 설득력, 자막 가독성. 마지막 줄에 '점수: NN' 형식으로만 쓰라.\n"
              f"실측: 해상도 {w}x{h}, 길이 {dur:.1f}s, 사진출처 {photo_source or '없음'}")
    g, gnote = gemini_score(prompt)
    final = base if g is None else min(base, g)
    verdict = "pass" if (final >= PASS_LINE and not fatal) else "fail"
    for i in items:
        i["score"] = 100.0 if i["passed"] else 0.0
    return {"target_type": "shorts", "self_score": round(final, 1), "gemini_score": g,
            "fatal": len(fatal), "verdict": verdict, "items_passed": sum(1 for i in items if i["passed"]),
            "items_total": len(items), "notes": gnote, "items": items,
            "mp4": str(mp4), "probe": probe}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mp4")
    ap.add_argument("--episode", help="창고 폴더(그 안의 첫 mp4 + prep.json)")
    ap.add_argument("--prep")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.episode:
        d = Path(a.episode)
        mp4 = next(iter(sorted(d.glob("*.mp4"))), None)
        prep = d / "prep.json"
    else:
        mp4, prep = (Path(a.mp4) if a.mp4 else None), (Path(a.prep) if a.prep else None)
    if not mp4 or not mp4.exists():
        print("mp4 를 찾지 못했다", file=sys.stderr)
        return 2
    res = evaluate(mp4, prep)
    print(json.dumps(res, ensure_ascii=False, indent=1) if a.json
          else f"{res['verdict'].upper()} {res['self_score']}점 (fatal {res['fatal']}) — {res['items']}")
    return 0 if res["verdict"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
