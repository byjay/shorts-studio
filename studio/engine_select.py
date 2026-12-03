# studio/engine_select.py
"""HQ 엔진은 조건(플레이라이트·크로미움·v3 쇼 타임라인)이 모두 갖춰질 때만 쓰고, 아니면 PIL 파이프라인으로 내려간다.
조건 미충족 이유를 문자열로 남겨 보고에 쓸 수 있게 한다.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

HQ_ENGINE = "hq"
PIL_ENGINE = "pil"

_REPO_ROOT = Path(__file__).resolve().parent.parent


def hq_status() -> dict:
    reasons: list[str] = []
    checks: dict[str, bool] = {}

    # 1. playwright
    try:
        pw_spec = importlib.util.find_spec("playwright")
        checks["playwright"] = pw_spec is not None
    except Exception:
        checks["playwright"] = False
    if not checks["playwright"]:
        reasons.append("playwright 미설치")

    # 2. chromium
    chromium_found = False
    try:
        env_chromium = os.environ.get("SHORTS_CHROMIUM")
        if env_chromium and Path(env_chromium).exists():
            chromium_found = True
        else:
            browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
            if browsers_path:
                base_dir = Path(browsers_path)
            else:
                base_dir = Path.home() / ".cache" / "ms-playwright"
            if base_dir.exists():
                for item in base_dir.iterdir():
                    if item.is_dir() and item.name.startswith("chromium-"):
                        chromium_found = True
                        break
    except Exception:
        chromium_found = False
    checks["chromium"] = chromium_found
    if not checks["chromium"]:
        reasons.append("chromium 실행 파일 없음")

    # 3. show_source
    show_source_found = False
    try:
        env_v3 = os.environ.get("SHORTS_V3")
        if env_v3:
            v3_dir = Path(env_v3)
        else:
            v3_dir = _REPO_ROOT.parent / "work" / "shorts_v3"
        
        build_dir = v3_dir / "build"
        if build_dir.exists():
            show_files = list(build_dir.glob("*/show.json"))
            if len(show_files) > 0:
                show_source_found = True
    except Exception:
        show_source_found = False
    checks["show_source"] = show_source_found
    if not checks["show_source"]:
        reasons.append("v3 쇼 타임라인 없음")

    # 4. renderer
    renderer_found = False
    try:
        renderer_path = _REPO_ROOT / "studio" / "hq" / "engine" / "render.py"
        renderer_found = renderer_path.exists()
    except Exception:
        renderer_found = False
    checks["renderer"] = renderer_found
    if not checks["renderer"]:
        reasons.append("hq renderer 없음")

    available = all(checks.values())
    return {
        "available": available,
        "reasons": reasons,
        "checks": checks,
    }


def select(preferred: str = "auto") -> tuple[str, str]:
    status = hq_status()
    if preferred == PIL_ENGINE:
        return PIL_ENGINE, ""
    
    if preferred == HQ_ENGINE:
        if status["available"]:
            return HQ_ENGINE, ""
        return PIL_ENGINE, ", ".join(status["reasons"])

    # "auto" or others
    if status["available"]:
        return HQ_ENGINE, ""
    return PIL_ENGINE, ", ".join(status["reasons"])


def render_hq(
    show_json: str,
    audio_wav: str,
    out_mp4: str,
    crf: int = 16,
    preset: str = "slow",
    max_frames: int | None = None,
) -> str:
    try:
        show_path = Path(show_json)
        if not show_path.exists():
            raise FileNotFoundError(f"Show JSON not found: {show_json}")

        with open(show_path, "r", encoding="utf-8") as f:
            show_data = json.load(f)

        hq_engine_dir = _REPO_ROOT / "studio" / "hq" / "engine"
        if str(hq_engine_dir) not in sys.path:
            sys.path.insert(0, str(hq_engine_dir))

        import render as R  # type: ignore

        R.render_frames(show_data, max_frames=max_frames)
        R.encode(show_data, audio_wav, out_mp4, crf=crf, preset=preset)
        return out_mp4
    except Exception as e:
        raise RuntimeError(f"HQ rendering failed: {e}") from e
