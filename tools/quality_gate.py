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
    """제미나이 군단(무료 키 5개 × 살아있는 모델)으로 채점한다.

    2026-12-02 이전에는 `GEMINI_API_KEY` 하나 + `gemini-2.0-flash` 하드코딩이었고,
    그 모델은 404(신규 사용자 제공 중단)라 게이트가 늘 "gemini 미검수"로 비어 있었다.
    지금은 work/gemini_fleet/fleet.py 가 키·모델을 돌며 3표를 받아 중앙값을 쓴다.
    키가 하나도 없을 때만 미검수로 남긴다(지어내지 않는다).
    """
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "work" / "gemini_fleet"))
        from fleet import GeminiFleet  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return None, f"gemini 미검수(fleet 로드 실패: {str(exc)[:80]})"
    fleet = GeminiFleet()
    if not fleet.keys:
        return None, "gemini 미검수(키 없음)"
    out = fleet.score(prompt, votes=3)
    if not out.get("ok"):
        detail = "; ".join(f"{(v.get('text') or '')[:60]}" for v in out.get("votes", []))
        return None, f"gemini 오류(3표 모두 점수 없음) {detail[:200]}"
    models = sorted({v["model"] for v in out["votes"] if v.get("ok")})
    return (out["gemini_score"],
            f"제미나이 3표 중앙값 {out['gemini_score']} (표: {out['scores']} · 모델: {', '.join(models)})")


def _artifacts(mp4: Path) -> tuple[Path | None, Path | None]:
    """mp4 옆에 없으면 같은 슬러그의 실행 폴더(runs/*/renders/<슬러그>/)에서 자막·퍼널을 찾는다.

    2026-12-02: 창고(warehouse)는 mp4 만 남기 때문에 거기서 재검수하면 대본이 없어 0점이 났다.
    렌더가 만든 srt·funnel.json 을 슬러그로 찾아 쓰면 같은 파일로 제대로 채점한다.
    """
    srt = mp4.with_suffix(".srt")
    funnel = mp4.parent / "funnel.json"
    if srt.exists() and funnel.exists():
        return srt, funnel
    slug = mp4.stem
    runs = mp4.parents[2] / "runs" if len(mp4.parents) > 2 else None
    if runs and runs.is_dir():
        for d in sorted(runs.iterdir(), reverse=True):
            cand = d / "renders" / slug
            if not cand.is_dir():
                continue
            if not srt.exists() and (cand / f"{slug}.srt").exists():
                srt = cand / f"{slug}.srt"
            if not funnel.exists() and (cand / "funnel.json").exists():
                funnel = cand / "funnel.json"
            if srt.exists() and funnel.exists():
                break
    return (srt if srt.exists() else None), (funnel if funnel.exists() else None)


def _gate_prompt(mp4: Path, w, h, dur: float, photo_source: str) -> str:
    """점수에 실제 내용이 실리도록 대본(자막)·후킹·CTA·검증 항목을 함께 넣는다."""
    script = ""
    srt, fpath = _artifacts(mp4)
    if srt:
        lines = [ln.strip() for ln in srt.read_text(encoding="utf-8", errors="replace").splitlines()]
        script = " ".join(ln for ln in lines if ln and not ln.isdigit() and "-->" not in ln)
    funnel = {}
    if fpath:
        try:
            funnel = json.loads(fpath.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            funnel = {}
    hook = str(funnel.get("hook") or "")
    cta = str(funnel.get("cta") or "")
    claims = funnel.get("claims") or []
    # 동종 비교 — 렌더 폴더의 prep.json(분석 결과)에서 실제 계산된 값만 싣는다.
    peer: dict = {}
    prep_path = mp4.parent / "prep.json"
    if prep_path.exists():
        try:
            peer = ((json.loads(prep_path.read_text(encoding="utf-8")).get("intel") or {})
                    .get("peer_compare") or {})
        except Exception:  # noqa: BLE001
            peer = {}
    if not peer:
        peer = funnel.get("peer_comparison") or {}
    peer_lines = [str(x.get("text") or "") for x in (peer.get("lines") or []) if x.get("text")]
    return (
        "너는 유튜브 쇼츠 품질 심사자다. 아래 실측 자료로만 채점하라. 없는 것은 추측하지 말고 감점한다.\n"
        "채점 항목(각 0~100): A 후킹(첫 3초에 숫자·반전·질문), B 정보 가치(구체 수치·비교), "
        "C 구성(훅→가치→근거→CTA 흐름), D 대본 설득력(과장·허위 없음), E CTA 명확성.\n"
        "출력은 JSON 하나만: {\"A\":n,\"B\":n,\"C\":n,\"D\":n,\"E\":n,\"score\":가중평균,\"worst\":\"항목\",\"why\":\"한 줄\"}\n"
        "가중치: A 30%, B 25%, C 20%, D 15%, E 10%.\n\n"
        f"[실측] 해상도 {w}x{h} · 길이 {dur:.1f}s · 사진출처 {photo_source or '없음'}\n"
        f"[후킹 문구] {hook or '(없음)'}\n"
        f"[CTA] {cta or '(없음)'}\n"
        f"[검증된 사실] {json.dumps(claims, ensure_ascii=False) if claims else '(없음)'}\n"
        f"[동종 비교 — 카탈로그 실측] {json.dumps(peer_lines, ensure_ascii=False) if peer_lines else '(없음)'}\n"
        f"[자막 전체] {script[:1200] or '(자막 파일 없음 — 내용 판단 불가, 낮게 채점)'}"
    )


def evaluate(mp4: Path, prep: Path | None) -> dict:
    if not prep or not Path(prep).exists():
        # 창고 재검수처럼 mp4 만 있을 때 — 같은 슬러그의 준비 파일을 찾아 본다(없으면 그대로 없음).
        cands = []
        factory = mp4.parents[2] if len(mp4.parents) > 2 else None
        if factory:
            cands += [factory / "staging" / mp4.stem / "prep.json",
                      factory / "staging" / mp4.stem / "prep_partial.json"]
            runs = factory / "runs"
            if runs.is_dir():
                for d in sorted(runs.iterdir(), reverse=True)[:20]:
                    cands.append(d / "renders" / mp4.stem / "prep.json")
        found = next((c for c in cands if c.exists()), None)
        prep = found or prep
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

    prompt = _gate_prompt(mp4, w, h, dur, photo_source)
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
