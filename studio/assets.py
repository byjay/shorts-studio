"""Asset resolution for the renderer — one place that knows where media lives.

`pilot/stories.json` refers to assets by a short scheme, never by an absolute
path, so the same storyboard renders on a laptop, inside GitHub Actions and
from a fresh clone:

    photo:<name>    stills        assets/photos/<name>   (png or jpg)
    cap:<name>      app captures  assets/captures/<name>
    shot:<name>     saved shots   assets/shots/<name>
    route:<hash>    live route    mapped to a saved shot (see ROUTE_MAP)

`SHORTS_ASSETS` may point at another media root (e.g. a checkout of the private
asset repo, or an R2 mirror unpacked by CI). Legacy working directories are
still accepted so the original /workspace tree keeps rendering unchanged; the
first match wins, repo assets first.
"""
from __future__ import annotations

import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# A live route is replaced by a saved, verified screenshot of the same screen.
# Phase 2 swaps this for a Playwright capture (ARCHITECTURE.md §7.3 lists the
# banned routes that must never be captured).
ROUTE_MAP = {
    "#/": "shot:01_home.png",
    "#/wrong": "shot:11_wrongnote.png",
    "#/stats": "shot:12_stats.png",
    "?mode=cbt": "shot:08_cbt_timer.png",
    "#/result": "shot:06_explanation_wrong.png",
}

_SUBDIR = {"photo": "photos", "cap": "captures", "capture": "captures", "shot": "shots"}

_LEGACY = {
    "photo": os.path.abspath(os.path.join(REPO, "..", "ad_shorts_v2", "photos")),
    "cap": os.path.abspath(os.path.join(REPO, "..", "gisa_subject_captures")),
    "shot": os.path.abspath(os.path.join(REPO, "..", "gisa_player_survey", "shots")),
}

_EXT_FALLBACK = (".jpg", ".jpeg", ".png", ".webp")


def asset_roots() -> list[str]:
    roots = [os.path.join(REPO, "assets")]
    extra = os.environ.get("SHORTS_ASSETS", "").strip()
    if extra:
        roots.insert(0, extra)
    return roots


def _candidates(scheme: str, name: str) -> list[str]:
    out: list[str] = []
    for root in asset_roots():
        base = os.path.join(root, _SUBDIR[scheme], name)
        out.append(base)
        stem, ext = os.path.splitext(base)
        for other in _EXT_FALLBACK:
            if other != ext.lower():
                out.append(stem + other)
    legacy = _LEGACY.get(scheme)
    if legacy:
        base = os.path.join(legacy, name)
        out.append(base)
        stem, ext = os.path.splitext(base)
        for other in _EXT_FALLBACK:
            if other != ext.lower():
                out.append(stem + other)
    return out


def resolve(asset: str) -> str:
    """Absolute path for a `photo:`/`cap:`/`shot:`/`route:` reference."""
    asset = (asset or "").strip()
    if not asset:
        raise FileNotFoundError("empty asset reference")

    if asset.startswith("route:"):
        route = asset.split(":", 1)[1]
        for key, shot in ROUTE_MAP.items():
            if key in route:
                return resolve(shot)
        raise FileNotFoundError(f"no saved shot for route {route}")

    if ":" in asset and not os.path.isabs(asset):
        scheme, name = asset.split(":", 1)
        if scheme in _SUBDIR:
            tried = _candidates(scheme, name)
            for path in tried:
                if os.path.exists(path):
                    return path
            raise FileNotFoundError(f"{asset} not found; tried {len(tried)} paths")
        raise FileNotFoundError(f"unknown asset scheme '{scheme}'")

    if os.path.isabs(asset) and os.path.exists(asset):
        return asset
    raise FileNotFoundError(asset)


def exists(asset: str) -> bool:
    try:
        resolve(asset)
        return True
    except FileNotFoundError:
        return False
