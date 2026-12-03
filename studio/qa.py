"""Deliverable QA for a finished Short, using the ffmpeg that ships with imageio.

The QA agent must be able to fail a render without a human: a video that is
1080x1920 but 25 fps, or that peaks at -6 LUFS, is not shippable on Shorts.
Every check returns {"check", "passed", "observed"} so it can be written to
D1 qa_checks and shown on the review card.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys


def _ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def probe(path: str) -> dict:
    p = subprocess.run([_ffmpeg(), "-hide_banner", "-i", path], capture_output=True, text=True)
    err = p.stderr
    info: dict = {}

    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", err)
    if m:
        h, mi, s = m.groups()
        info["duration_s"] = round(int(h) * 3600 + int(mi) * 60 + float(s), 3)

    m = re.search(r"Stream #\d+:\d+.*?: Video: (\w+) \(([^)]+)\).*?, (\d+)x(\d+)", err)
    if m:
        info["vcodec"] = m.group(1)
        info["vprofile"] = m.group(2)
        info["width"] = int(m.group(3))
        info["height"] = int(m.group(4))
    m = re.search(r"Video:.*?, (\d+(?:\.\d+)?) fps", err)
    if m:
        info["fps"] = float(m.group(1))
    if "yuv420p" in err:
        info["pix_fmt"] = "yuv420p"
    m = re.search(r"Audio: (\w+) \(([^)]+)\).*?, (\d+) Hz, (\w+)", err)
    if m:
        info["acodec"] = m.group(1)
        info["asr"] = int(m.group(3))
        info["achannels"] = m.group(4)
    m = re.search(r"bitrate: (\d+) kb/s", err)
    if m:
        info["bitrate_kbps"] = int(m.group(1))
    return info


def loudness(path: str) -> dict:
    """Integrated loudness via one-pass loudnorm measurement."""
    p = subprocess.run(
        [_ffmpeg(), "-hide_banner", "-nostats", "-i", path, "-af",
         "loudnorm=I=-14:TP=-1.0:LRA=11:print_format=json", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p.stderr, re.S)
    if not m:
        return {}
    try:
        d = json.loads(m.group(0))
        return {"input_i": float(d["input_i"]), "input_tp": float(d["input_tp"]),
                "input_lra": float(d["input_lra"])}
    except (KeyError, ValueError):
        return {}


# Targets agreed for the channel (see ARCHITECTURE.md §5.4).
TARGET = {
    "width": 1080, "height": 1920, "fps_min": 29.5, "fps_max": 30.5,
    "vcodec": "h264", "pix_fmt": "yuv420p", "acodec": "aac",
    "asr": 44100, "achannels": "stereo",
    "duration_min": 15.0, "duration_max": 59.0,
    "lufs": -14.0, "lufs_tol": 1.5, "tp_max": -0.5,
}


def check(path: str, fmt: str = "shorts") -> dict:
    """납품 검사. `fmt` 로 포맷별 목표(해상도·fps·길이 상한)를 바꾼다 — 롱폼은 최대 300초."""
    info = probe(path)
    loud = loudness(path)
    target = TARGET
    if fmt and str(fmt).lower() not in ("shorts", "short"):
        try:
            from studio import formats

            target = dict(TARGET)
            target.update(formats.qa_target(fmt))
        except Exception:                     # formats 를 못 읽어도 쇼츠 기준으로는 검사한다
            target = TARGET
    out: list[dict] = []

    def add(name: str, passed: bool, observed) -> None:
        out.append({"check": name, "passed": bool(passed), "observed": observed})

    add("resolution", info.get("width") == target["width"] and info.get("height") == target["height"],
        {"w": info.get("width"), "h": info.get("height")})
    add("fps", target["fps_min"] <= info.get("fps", 0) <= target["fps_max"], info.get("fps"))
    add("vcodec", info.get("vcodec") == target["vcodec"], info.get("vcodec"))
    add("pix_fmt", info.get("pix_fmt") == target["pix_fmt"], info.get("pix_fmt"))
    add("acodec", info.get("acodec") == target["acodec"], info.get("acodec"))
    add("sample_rate", info.get("asr") == target["asr"], info.get("asr"))
    add("channels", info.get("achannels") == target["achannels"], info.get("achannels"))
    dur = info.get("duration_s", 0)
    add("duration", target["duration_min"] <= dur <= target["duration_max"], dur)
    if loud:
        add("loudness", abs(loud["input_i"] - target["lufs"]) <= target["lufs_tol"], loud["input_i"])
        add("true_peak", loud["input_tp"] <= target["tp_max"], loud["input_tp"])
    else:
        add("loudness", False, "unmeasured")
        add("true_peak", False, "unmeasured")

    info["checks"] = out
    info["passed"] = all(c["passed"] for c in out)
    return info


if __name__ == "__main__":
    print(json.dumps(check(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "shorts"),
                     ensure_ascii=False, indent=2))
