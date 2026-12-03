from __future__ import annotations
import contextlib
from typing import Any, Generator
import copy

SHORTS = {
    "name": "shorts", "w": 1080, "h": 1920, "fps": 30, "min_s": 15.0, "max_s": 59.0, "aspect": "9:16",
    "qa": {"width": 1080, "height": 1920, "duration_min": 15.0, "duration_max": 59.0,
           "fps_min": 29.5, "fps_max": 30.5},
    "layout": {
        "margin": 80, "kicker_y": 190, "kicker_size": 40,
        "headline_y": 520, "headline_size": 84, "headline_lines": 2,
        "caption_y": 1442, "caption_size": 46, "caption_max_w": 900, "caption_lines": 2,
        "chapter": False, "hud": False, "credit": "bottom_right", "credit_size": 20,
        "safe_bottom": 1459,
    },
}

LONG = {
    "name": "long", "w": 1920, "h": 1080, "fps": 24, "min_s": 20.0, "max_s": 300.0, "aspect": "16:9",
    "qa": {"width": 1920, "height": 1080, "duration_min": 20.0, "duration_max": 300.0,
           "fps_min": 23.5, "fps_max": 24.5},
    "layout": {
        "margin": 96, "kicker_y": 716, "kicker_size": 30,
        "headline_y": 772, "headline_size": 66, "headline_lines": 2,
        "caption_y": 958, "caption_size": 44, "caption_max_w": 1520, "caption_lines": 2,
        "chapter": True, "chapter_y": 34, "chapter_size": 30, "progress_y": 92, "progress_h": 4,
        "hud": True, "hud_y": 140, "hud_size": 28,
        "credit": "bottom_right", "credit_text": "Imagery © Esri, Maxar", "credit_size": 20,
        "safe_bottom": 1044,
    },
}

_LOOKUP = {
    "shorts": SHORTS, "short": SHORTS, "vertical": SHORTS, "9:16": SHORTS, "reels": SHORTS,
    "long": LONG, "longform": LONG, "16:9": LONG, "horizontal": LONG, "youtube": LONG,
    "": SHORTS, None: SHORTS
}

def get(fmt: str | None = None) -> dict:
    """형식 이름에 따라 설정을 반환합니다."""
    if fmt not in _LOOKUP:
        raise ValueError(f"Unknown format: {fmt}. Valid: {list(set(_LOOKUP.keys()))}")
    return _LOOKUP[fmt] # type: ignore

def apply(fmt: str) -> dict:
    """
    기존 모듈(motion, aerial)의 전역 변수를 동적으로 수정합니다.
    레거시 코드 호환성을 위해 모듈 레벨 상태를 변경해야 하므로, 호출 시점에 명시적으로 수행합니다.
    """
    import studio.motion as motion
    import studio.aerial as aerial
    
    cfg = get(fmt)
    ly = cfg["layout"]
    
    motion.W, motion.H = cfg["w"], cfg["h"]
    motion.MARGIN = ly["margin"]
    motion.SAFE_BOTTOM = ly["safe_bottom"]
    motion.KICKER_Y = ly["kicker_y"]
    motion.CAPTION_TOP = ly["caption_y"]
    motion.CAPTION_MAX_W = ly["caption_max_w"]
    
    if cfg["name"] == "shorts":
        # 쇼츠의 제품 존 계약은 motion.py 원본 값 그대로 둔다(황금비 테스트가 이 값을 잰다).
        motion.TOP_ZONE = (110, 412)
    else:
        motion.TOP_ZONE = (ly["hud_y"] - 40, ly["headline_y"] + 80)
        
    aerial.W, aerial.H = cfg["w"], cfg["h"]
    try:
        aerial._sky.cache_clear()
    except AttributeError:
        pass
        
    return cfg

def restore() -> None:
    """기본값인 shorts로 복구합니다."""
    apply("shorts")

def qa_target(fmt: str) -> dict:
    """QA 검증을 위한 설정을 반환합니다."""
    res = copy.deepcopy(get(fmt)["qa"])
    res.update({
        "vcodec": "h264", "acodec": "aac", "asr": 44100, 
        "achannels": "stereo", "pix_fmt": "yuv420p",
        "lufs": -14.0, "lufs_tol": 1.5, "tp_max": -0.5
    })
    return res

def fps_of(fmt: str) -> int:
    return get(fmt)["fps"]

def size_of(fmt: str) -> tuple[int, int]:
    cfg = get(fmt)
    return (cfg["w"], cfg["h"])

def clamp_duration(fmt: str, seconds: float) -> float:
    cfg = get(fmt)
    return max(cfg["min_s"], min(cfg["max_s"], seconds))

@contextlib.contextmanager
def canvas(fmt: str) -> Generator[dict, None, None]:
    """형식을 변경하고 종료 시 복구하는 컨텍스트 매니저."""
    cfg = apply(fmt)
    try:
        yield cfg
    finally:
        restore()
