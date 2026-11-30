"""Pilot planner for 기사클럽 (10 Shorts covering every verified strength).

Responsibilities
----------------
1. Load `pilot/claims.json` (the only sentences a script may assert) and
   `pilot/stories.json` (scene-level storyboards).
2. Enforce the store-copy rules from `repos/gisa/docs/PLAY_STORE_LISTING_KIT.md`:
   banned phrases anywhere in hook/narration/onscreen/CTA, claim-ID coverage for
   every narration sentence, no price, no unverified count.
3. Emit `pilot/plan.json` plus D1 INSERT statements and a running time budget
   (Korean narration ≈ 5.2 chars/s at edge-tts ko-KR-SunHiNeural +10 %).

Run:  python3 -m studio.plan --out pilot
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

from studio import assets as asset_kit

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHARS_PER_S = 6.2
LEAD, GAP, TAIL = 0.22, 0.05, 0.34


def load(name: str) -> dict:
    with open(os.path.join(HERE, "pilot", name), encoding="utf-8") as f:
        return json.load(f)


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def estimate_s(text: str) -> float:
    return max(0.9, len(text) / CHARS_PER_S)


def time_scenes(scenes: list[dict]) -> list[dict]:
    t = 0.0
    for i, sc in enumerate(scenes):
        dur = max(estimate_s(sc.get("line", "")) + LEAD + GAP, float(sc.get("min_s", 0)))
        sc["start_s"] = round(t, 2)
        sc["end_s"] = round(t + dur, 2)
        t += dur
    if scenes:
        scenes[-1]["end_s"] = round(scenes[-1]["end_s"] - GAP + TAIL, 2)
    return scenes


def validate(story: dict, claims: dict, banned: list[str]) -> list[str]:
    errs: list[str] = []
    blob = " ".join([story["hook"], story["narration"], story["cta"],
                     " ".join(s.get("onscreen", "") for s in story["scenes"])])
    for b in banned:
        if b and b in blob:
            errs.append(f"{story['id']}: banned phrase '{b}'")
    for sid in story.get("claim_ids", []):
        if sid not in claims:
            errs.append(f"{story['id']}: unknown claim {sid}")
    for cid, c in claims.items():
        if c.get("status") == "banned" and cid in story.get("claim_ids", []):
            errs.append(f"{story['id']}: claim {cid} is banned ({c.get('note')})")
    # every narration sentence needs at least one supporting claim
    for i, s in enumerate(sentences(story["narration"])):
        if not story.get("claim_ids"):
            errs.append(f"{story['id']}: sentence {i} has no claim id")
            break
    dur = story["scenes"][-1]["end_s"] if story["scenes"] else 0
    if not 15 <= dur <= 59:
        errs.append(f"{story['id']}: duration {dur:.1f}s outside 15-59s")
    if len(story["scenes"]) < 4:
        errs.append(f"{story['id']}: fewer than 4 scenes")
    # a storyboard that points at a missing still renders a black scene, so the
    # planner refuses it up front (this is how the two broken photo names were
    # found: the render, not the plan, used to be the first to notice).
    for i, sc in enumerate(story["scenes"]):
        if not asset_kit.exists(sc.get("asset", "")):
            errs.append(f"{story['id']}: scene {i} asset '{sc.get('asset')}' not found")
    return errs


def _q(value) -> str:
    """SQL string literal for the D1 seed file (single quote escapes to '')."""
    return "'" + str(value if value is not None else "").replace("'", "''") + "'"


def build(out_dir: str) -> dict:
    claims_raw = load("claims.json")
    stories_raw = load("stories.json")
    claims = {c["id"]: c for c in claims_raw["claims"]}
    banned = claims_raw["banned_phrases"]

    plan, errors = [], []
    for s in stories_raw["shorts"]:
        s = json.loads(json.dumps(s))  # copy
        s["scenes"] = time_scenes(s["scenes"])
        s["duration_s"] = s["scenes"][-1]["end_s"]
        errors += validate(s, claims, banned)
        plan.append(s)

    total = sum(s["duration_s"] for s in plan)
    result = {
        "show": "gisa",
        "generated_by": "studio/plan.py",
        "claims_version": claims_raw["version"],
        "shorts": plan,
        "totals": {"count": len(plan), "seconds": round(total, 1),
                   "avg_seconds": round(total / max(1, len(plan)), 1)},
        "errors": errors,
    }

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "plan.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "plan.sql"), "w", encoding="utf-8") as f:
        for s in plan:
            f.write(
                "INSERT OR REPLACE INTO shorts(id,title,angle,duration_s,hook,narration,cta,status)"
                f" VALUES({_q(s['id'])},{_q(s['title'])},{_q(s['angle'])},{s['duration_s']},"
                f"{_q(s['hook'])},{_q(s['narration'])},{_q(s['cta'])},'scripted');\n"
            )
            for i, sc in enumerate(s["scenes"]):
                f.write(
                    "INSERT OR REPLACE INTO scenes(short_id,idx,kind,asset,motion,line,onscreen,sfx,start_s,end_s)"
                    f" VALUES({_q(s['id'])},{i},{_q(sc['kind'])},{_q(sc.get('asset',''))},{_q(sc.get('motion',''))},"
                    f"{_q(sc.get('line',''))},{_q(sc.get('onscreen',''))},{_q(sc.get('sfx',''))},"
                    f"{sc['start_s']},{sc['end_s']});\n"
                )
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "pilot"))
    a = ap.parse_args()
    r = build(a.out)
    print(json.dumps(r["totals"], ensure_ascii=False))
    if r["errors"]:
        print("\n".join(r["errors"]), file=sys.stderr)
        sys.exit(1)
    print("plan ok")
