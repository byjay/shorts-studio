"""Regression tests for the 2026-11-30 upgrade layer (no network, ~2 s).

    python3 -m studio.test_upgrades

Covers the modules the Android-top-10 benchmark asked for:
    presets (looks · transitions · safe zones) · karaoke captions · multi-track
    mixer · auto-hook generator · revenue funnel gate · renderer wiring.

Kept separate from `studio/selftest.py` so it can be run by CI and by a parallel
workstream without touching that file.
"""
from __future__ import annotations

import inspect
import json
import os
import sys
import tempfile

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from studio import hooks, mixer, motion, presets, revenue  # noqa: E402
from studio import plan as planner  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, note: str = "") -> None:
    results.append((name, ok, note))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  ' + note) if note else ''}")


def t_presets() -> None:
    errs = presets.validate()
    check("looks: 8개 프리셋 정적 검증", not errs, "; ".join(errs[:3]))
    check("looks: 캡처 장면 → 앱 데모 룩",
          presets.look_for_scene({"kind": "cap"})["label"] == "앱 화면 데모")
    l, t, r, b = presets.safe_box("universal")
    check("safe-zone: 유니버설 박스", l > 0 and t > 0 and r < presets.W and b < presets.H, str((l, t, r, b)))
    lk = presets.look("hook_punch")
    ty = presets.type_y(lk, lines=3)
    check("safe-zone: 헤드라인 클램프", ty + int(lk["head_size"] * 1.13 * 3) <= presets.safe_bottom() + 2, f"y={ty}")


def t_transitions() -> None:
    a = Image.new("RGB", (270, 480), (10, 20, 30))
    b = Image.new("RGB", (270, 480), (200, 120, 40))
    means = {n: float(np.asarray(presets.mix_frames(a, b, n, 0.5), dtype=np.float32).mean())
             for n in presets.TRANSITIONS}
    check("transitions: 7종 렌더", len(means) == 7)
    check("transitions: 중간 프레임이 양끝과 구분", all(abs(v - 25.0) > 1.0 for v in means.values()))
    check("transitions: cut 은 k>=0.5 에서 B", presets.mix_frames(a, b, "cut", 0.9).getpixel((5, 5))[0] == 200)


def t_captions() -> None:
    cap = "지하철에서 폰만 꺼내면 됩니다"
    l0 = np.asarray(motion.kinetic_subtitle(cap, 0.05))
    l1 = np.asarray(motion.kinetic_subtitle(cap, 0.75))
    check("captions: 카라오케 진행에 따라 변함", not np.array_equal(l0, l1))
    box = motion.caption_box(cap, 60, presets.caption_y(60, lines=2))
    check("captions: 자막 박스가 세이프존 안", presets.inside_safe(box), str(box))
    wt = motion.word_times(cap)
    check("captions: 단어 타이밍 단조 증가", wt[0][2] == 0.0 and abs(wt[-1][3] - 1.0) < 1e-6
          and all(wt[i][2] <= wt[i + 1][2] for i in range(len(wt) - 1)))


def t_mixer() -> None:
    sr, total = mixer.SR, 3.0
    voice = np.zeros(int(total * sr), dtype=np.float32)
    voice[int(1.0 * sr):int(2.0 * sr)] = 0.4
    music = np.full(int(total * sr), 0.2, dtype=np.float32)
    out = mixer.mix_tracks(voice, total, music=music,
                           sfx=[(np.full(sr // 10, 0.1, dtype=np.float32), 0.05, 0.5)])
    rep = mixer.track_report(voice, out)
    check("mixer: 보이스 구간 덕킹", rep["duck_min"] < 0.5, f"min {rep['duck_min']:.2f}")
    check("mixer: 무음 구간 덕킹 해제", rep["duck_silence"] > 0.9, f"{rep['duck_silence']:.2f}")
    check("mixer: 피크 무클리핑", rep["peak"] <= 1.0, f"peak {rep['peak']:.2f}")
    snapped = mixer.snap_cuts([0.51, 1.02], 120, 2.0)
    check("mixer: 120bpm 컷 스냅", abs(snapped[0] - 0.5) < 1e-6, str(snapped))


def t_hooks() -> None:
    claims, banned = hooks.load_claims(os.path.join(HERE, "pilot", "claims.json"))
    slots = hooks.context_from_claims(claims)
    slots.update({"pain": "기출 정리, 아직도 헤매나요", "remedy": "한 번에 정리됩니다",
                  "belief": "유료", "situation": "이동 시간", "old": "두꺼운 요약집",
                  "new": "폰 한 대"})
    out = hooks.generate("기사클럽", slots, banned=banned, n=6)
    check("hooks: 6개 생성·전부 감사 통과", 0 < len(out) <= 6 and all(h["ok"] for h in out), f"{len(out)}개")
    bad = [h for h in hooks.generate("기사클럽", {**slots, "action": "AI 튜터"}, banned=banned)
           if "AI 튜터" in h["text"]]
    check("hooks: 금지 표현 차단", bool(bad) and all(not h["ok"] for h in bad), f"{len(bad)}개")
    check("hooks: 점수 내림차순", all(out[i]["score"] >= out[i + 1]["score"] for i in range(len(out) - 1)))


def t_revenue() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        doc = planner.build(tmp)
    gates = [revenue.audit(s) for s in doc["shorts"]]
    check("revenue: 파일럿 10편 퍼널 통과", all(g["ok"] for g in gates),
          "; ".join(i for g in gates for i in g["issues"])[:160])
    blocks = revenue.funnel_blocks(16.0)
    check("revenue: 훅 2초·CTA 마지막 20%", blocks[0]["end"] <= 2.0 and blocks[-1]["start"] >= 12.8)
    check("revenue: 훅·CTA 없으면 차단", not revenue.audit({"id": "x", "hook": "", "cta": "",
                                                          "scenes": [{"line": "a"}]})["ok"])
    p = revenue.plan({"id": "x", "hook": "h", "cta": "c", "duration_s": 16})
    check("revenue: 오퍼 사다리·KPI 포함", len(p["offer_ladder"]) >= 4 and "hold_3s" in p["kpi_targets"])


def t_wiring() -> None:
    from studio import pipeline
    src = inspect.getsource(pipeline)
    need = ("mix_frames", "caption_band", "safe_zone_overlay", "mix_tracks", "type_y")
    check("pipeline: 룩/전환/자막/믹서 배선", all(k in src for k in need),
          ",".join(k for k in need if k not in src))
    check("pipeline: 저메모리 인코더 프로파일", "veryfast" in src and "rc-lookahead" in src)


def main() -> int:
    t_presets()
    t_transitions()
    t_captions()
    t_mixer()
    t_hooks()
    t_revenue()
    t_wiring()
    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
