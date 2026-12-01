"""Look presets, transitions and platform safe zones for Shorts Studio.

The top-10 editors on Google Play (CapCut, VLLO, KineMaster, VITA, Edits,
YouTube Create …) all sell the same thing to a phone user: a *look* you can
apply in one tap and a transition that lands on the beat. Our engine already
knows how to move a still like a camera (``motion.Camera``); what it lacked was
a named layer above it, so a writer agent could say "use the hook_punch look"
instead of guessing five separate numbers.

This module is that layer, kept as data so it can be unit-tested and exported
to the web app:

    LOOKS        named bundles: camera move + grade + type layout + transition
    TRANSITIONS  pure frame-to-frame functions (cut, whip, punch, wipe, glitch)
    SAFE_ZONES   where platform UI covers the 9:16 canvas (TikTok / Reels / Shorts)

Everything here is offline: PIL + numpy only, no ffmpeg, no network.
"""
from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

W, H = 1080, 1920

# --------------------------------------------------------------------- looks
# camera: key in motion.PRESETS   transition: key in TRANSITIONS
LOOKS: dict[str, dict] = {
    "clean_typography": dict(
        label="실사 + 타이포",
        camera="push_in", transition="crossfade",
        head_size=92, kicker_size=40, type_y=1180, accent=(255, 214, 64),
        scrim=(0.55, 0.45), capture=False,
    ),
    "app_demo": dict(
        label="앱 화면 데모",
        camera="dolly_right", transition="whip_left",
        head_size=70, kicker_size=30, type_y=1345, accent=(120, 220, 255),
        scrim=(0.62, 0.64), capture=True,
    ),
    "hook_punch": dict(
        label="3초 훅 펀치",
        camera="crash_zoom", transition="zoom_punch",
        head_size=104, kicker_size=44, type_y=1120, accent=(255, 82, 82),
        scrim=(0.50, 0.40), capture=False,
    ),
    "proof_stack": dict(
        label="근거 스택",
        camera="pull_out", transition="luma_wipe",
        head_size=80, kicker_size=34, type_y=1240, accent=(140, 255, 170),
        scrim=(0.58, 0.50), capture=False,
    ),
    "comparison": dict(
        label="비교/체크리스트",
        camera="parallax_u", transition="glitch_cut",
        head_size=86, kicker_size=36, type_y=1160, accent=(255, 170, 60),
        scrim=(0.56, 0.46), capture=False,
    ),
    "tutorial_step": dict(
        label="단계 튜토리얼",
        camera="push_in", transition="crossfade",
        head_size=78, kicker_size=34, type_y=1320, accent=(120, 200, 255),
        scrim=(0.60, 0.60), capture=True,
    ),
    "testimonial": dict(
        label="후기/인터뷰",
        camera="handheld", transition="crossfade",
        head_size=84, kicker_size=36, type_y=1220, accent=(255, 255, 255),
        scrim=(0.58, 0.48), capture=False,
    ),
    "finale_cta": dict(
        label="엔딩 CTA",
        camera="pull_out", transition="fade_black",
        head_size=96, kicker_size=40, type_y=1160, accent=(255, 214, 64),
        scrim=(0.66, 0.40), capture=False,
    ),
    # --- 2026-11-30 실측 상위 포맷용 룩 (docs/YOUTUBE_CTR_PATTERNS.md §4)
    # 조회 1억 이상 실측 영상의 첫 프레임을 프레임 단위로 보고 맞춘 값이다.
    "macro_asmr": dict(
        label="매크로 ASMR (얇은 심도·고채도·얼굴 없음)",
        camera="push_in", transition="cut",
        head_size=64, kicker_size=28, type_y=1420, accent=(255, 255, 255),
        scrim=(0.18, 0.10), capture=False,
    ),
    "top_down_flatlay": dict(
        label="탑다운 플랫레이 (재료·색 라벨)",
        camera="parallax_u", transition="cut",
        head_size=72, kicker_size=30, type_y=1320, accent=(255, 245, 200),
        scrim=(0.30, 0.20), capture=False,
    ),
    "fact_label": dict(
        label="상단 라벨 팩트카드",
        camera="crash_zoom", transition="glitch_cut",
        head_size=92, kicker_size=38, type_y=1060, accent=(255, 244, 120),
        scrim=(0.52, 0.28), capture=False,
    ),
    "split_compare": dict(
        label="좌우 비교 (A vs B)",
        camera="dolly_right", transition="whip_left",
        head_size=74, kicker_size=30, type_y=1120, accent=(120, 230, 255),
        scrim=(0.34, 0.22), capture=False,
    ),
    "loop_reveal": dict(
        label="비포→애프터 루프",
        camera="pull_out", transition="zoom_punch",
        head_size=80, kicker_size=32, type_y=1240, accent=(255, 150, 90),
        scrim=(0.40, 0.30), capture=False,
    ),
    "surreal_character": dict(
        label="단일 캐릭터·심리스 배경",
        camera="push_in", transition="cut",
        head_size=70, kicker_size=28, type_y=1360, accent=(255, 210, 150),
        scrim=(0.24, 0.16), capture=False,
    ),
    # 2026-12-01: 쿠팡 제휴 제품 편 — 실물 사진 카드 + 타이포. 플레이트가 이미 어두운
    # 스튜디오 배경이라 스크림은 약하게, 전환은 '컷'으로 리텐션을 만든다.
    #
    # 2026-12-01 황금비 재조정(존 님: "글자가 너무 비율이 안 맞다") — 헤드라인은
    # 중앙 카드 위(1100)가 아니라 **상단 존**(type_zone="top", 252)으로 올리고 88→58 px,
    # 키커 34→32 px, 자막은 76→46 px·2줄 · 1338 에 고정한다. 중앙 제품 존(430~1330)은
    # 카드만 쓰고 글자는 한 글자도 얹지 않는다(motion.TOP_ZONE/PRODUCT_ZONE 참고).
    "product_studio": dict(
        label="제품 스튜디오 카드 (실물 사진 + 타이포)",
        camera="dolly_zoom", transition="cut",
        head_size=58, kicker_size=32, type_y=252, type_zone="top",
        caption_size=46, caption_max=46, caption_y=1360, caption_lines=2,
        camera3d="orbit_card",
        accent=(255, 205, 60), scrim=(0.46, 0.34), capture=False,
    ),
}

DEFAULT_LOOK = "clean_typography"


def look(name: str | None) -> dict:
    """A copy of one look, so a caller can tweak it without mutating the table."""
    return dict(LOOKS.get(name or DEFAULT_LOOK) or LOOKS[DEFAULT_LOOK])


def look_for_scene(scene: dict) -> dict:
    """Resolve a scene's look: explicit ``look`` wins, then capture kind, then default."""
    name = scene.get("look")
    if not name:
        kind = str(scene.get("kind") or "still")
        name = "app_demo" if kind in ("capture", "route", "cap") else DEFAULT_LOOK
    return look(name)


# ---------------------------------------------------------------- transitions
def _f32(im: Image.Image) -> np.ndarray:
    return np.asarray(im.convert("RGB"), dtype=np.float32)


def _u8(a: np.ndarray) -> Image.Image:
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def t_cut(a: Image.Image, b: Image.Image, k: float) -> Image.Image:
    return b if k >= 0.5 else a


def t_crossfade(a: Image.Image, b: Image.Image, k: float) -> Image.Image:
    return Image.blend(a.convert("RGB"), b.convert("RGB"), min(1.0, max(0.0, k)))


def t_whip_left(a: Image.Image, b: Image.Image, k: float, blur: float = 0.35) -> Image.Image:
    """Camera-whip: both frames slide out/in with horizontal motion blur."""
    k = min(1.0, max(0.0, k))
    w, h = a.size
    shift = int(w * (1 - k) * 0.9)
    out = Image.new("RGB", (w, h), (0, 0, 0))
    fa = a.convert("RGB").filter(ImageFilter.GaussianBlur(blur * (1 - k) * 6))
    fb = b.convert("RGB").filter(ImageFilter.GaussianBlur(blur * k * 6))
    out.paste(fa, (-shift, 0))
    out.paste(fb, (w - shift, 0))
    return out


def t_zoom_punch(a: Image.Image, b: Image.Image, k: float, strength: float = 0.22) -> Image.Image:
    """Punch-in: the incoming frame starts zoomed and settles, so the cut hits."""
    k = min(1.0, max(0.0, k))
    w, h = a.size
    z = 1 + strength * (1 - k)
    cw, ch = int(w / z), int(h / z)
    left, top = (w - cw) // 2, (h - ch) // 2
    zb = b.convert("RGB").resize((w, h), Image.BILINEAR)
    zb = zb.crop((left, top, left + cw, top + ch)).resize((w, h), Image.BILINEAR)
    return Image.blend(a.convert("RGB"), zb, min(1.0, k * 1.4))


def t_luma_wipe(a: Image.Image, b: Image.Image, k: float, softness: float = 0.22) -> Image.Image:
    """Soft horizontal luma wipe via an 8-bit mask (C-level composite, low RAM)."""
    k = min(1.0, max(0.0, k))
    w, h = a.size
    x = np.arange(w, dtype=np.float32) / max(1, w - 1)
    edge = k * (1 + softness)
    m = np.clip((edge - x) / max(1e-6, softness), 0, 1) * 255
    mask = Image.fromarray(np.tile(m.astype(np.uint8), (h, 1)))
    return Image.composite(b.convert("RGB"), a.convert("RGB"), mask)


def t_glitch_cut(a: Image.Image, b: Image.Image, k: float) -> Image.Image:
    """RGB-split rows on the middle third of the cut — a 'comparison' beat."""
    k = min(1.0, max(0.0, k))
    if k < 0.2 or k > 0.8:
        return b if k >= 0.5 else a
    arr = np.array(b.convert("RGB"), dtype=np.uint8)  # copy, no float round-trip
    h, w = arr.shape[:2]
    rng = np.random.RandomState(int(k * 1000))
    arr[:, :, 0] = np.roll(arr[:, :, 0], 7, axis=1)
    bands = 6
    for i in range(bands):
        y0 = int(h * (0.25 + 0.5 * i / bands))
        y1 = int(h * (0.25 + 0.5 * (i + 1) / bands))
        arr[y0:y1] = np.roll(arr[y0:y1], int(rng.randint(-24, 25)), axis=1)
    return Image.fromarray(arr)


def t_flash_punch(a: Image.Image, b: Image.Image, k: float, strength: float = 0.30) -> Image.Image:
    """Retention cut: 하드 컷 + 인커밍 프레임 위의 흰 플래시(감쇠 0.06초).

    처음 구현은 줌펀치 블렌드라 전환 프레임에 두 장이 이중 노출됐다(제품 카드가
    두 장 겹쳐 보이던 문제). 지금은 **컷은 하드하게**, 플래시만 짧게 — 그래서
    프레임 하나하나가 깨끗하고 '번쩍'은 움직임에서만 느껴진다.
    """
    k = min(1.0, max(0.0, k))
    if k < 0.5:
        return a
    out = b
    fade = max(0.0, 1.0 - (k - 0.5) / 0.12)
    flash = strength * fade * fade
    if flash <= 0.004:
        return out
    arr = np.asarray(out.convert("RGB"), dtype=np.float32)
    arr = arr + (255.0 - arr) * flash
    return _u8(arr)


def t_fade_black(a: Image.Image, b: Image.Image, k: float) -> Image.Image:
    k = min(1.0, max(0.0, k))
    if k < 0.5:
        f = 1 - k * 2
        return _u8(_f32(a) * f)
    f = (k - 0.5) * 2
    return _u8(_f32(b) * f)


TRANSITIONS = {
    "cut": t_cut,
    "crossfade": t_crossfade,
    "whip_left": t_whip_left,
    "zoom_punch": t_zoom_punch,
    "luma_wipe": t_luma_wipe,
    "glitch_cut": t_glitch_cut,
    "fade_black": t_fade_black,
    "flash_punch": t_flash_punch,
}


def transition(name: str | None):
    return TRANSITIONS.get(str(name or "crossfade"), t_crossfade)


def mix_frames(a: Image.Image, b: Image.Image, name: str, k: float) -> Image.Image:
    """Apply one transition at progress k (0=a … 1=b)."""
    return transition(name)(a, b, k)


# ---------------------------------------------------------------- safe zones
# Fractions of the 9:16 canvas covered by each platform's own UI. Copy must
# stay inside the remainder or TikTok's caption rail eats the punchline.
SAFE_ZONES: dict[str, dict] = {
    "tiktok": dict(top=0.10, bottom=0.24, left=0.05, right=0.14,
                   note="오른쪽 액션 레일 + 하단 캡션/음악"),
    "reels": dict(top=0.14, bottom=0.22, left=0.05, right=0.10,
                  note="상단 프로필/하단 캡션"),
    "shorts": dict(top=0.08, bottom=0.18, left=0.05, right=0.08,
                   note="하단 제목·구독 버튼"),
    "universal": dict(top=0.14, bottom=0.24, left=0.06, right=0.14,
                      note="세 플랫폼 교집합(가장 안전)"),
}


def safe_box(platform: str = "universal", size: tuple[int, int] = (W, H)) -> tuple[int, int, int, int]:
    """Pixel rect (l, t, r, b) that stays visible on every target platform."""
    z = SAFE_ZONES.get(platform) or SAFE_ZONES["universal"]
    w, h = size
    return (int(w * z["left"]), int(h * z["top"]),
            int(w * (1 - z["right"])), int(h * (1 - z["bottom"])))


def safe_bottom(platform: str = "universal", size: tuple[int, int] = (W, H)) -> int:
    return safe_box(platform, size)[3]


def type_y(look_def: dict, lines: int = 2, platform: str = "universal") -> int:
    """Clamp a look's headline y so the whole block stays above platform UI.

    `lines` 는 **줄바꿈 후 실제 줄 수**여야 한다(motion.head_layout 결과). 소스
    문장 수를 넣으면 두 줄로 접힌 헤드라인이 자막 밴드에 가려진다(2026-12-01 실사고).
    행간은 motion.LINE_H(1.18)와 같은 값을 쓴다.

    `type_zone="top"` 룩(제품 카드 편)은 자막이 아니라 **상단 존**이 기준이다:
    블록(+액센트 바 26 px)이 motion.TOP_ZONE[1] 위에서 끝나도록 y 를 당긴다.
    """
    head = int(look_def.get("head_size") or 92)
    want = int(look_def.get("type_y") or 1180)
    if str(look_def.get("type_zone") or "bottom") == "top":
        from studio import motion as M                     # 순환 import 회피(지연 import)

        lo, hi = M.TOP_ZONE
        return max(lo, min(want, hi - int(head * 1.18 * max(1, lines)) - 26))
    room = safe_bottom(platform) - int(head * 1.18 * max(1, lines)) - 34
    return max(900, min(want, room))


def caption_y(size: int = 60, lines: int = 2, platform: str = "universal") -> int:
    """Top of a caption block of `lines` lines, seated just above platform UI."""
    return max(1180, safe_bottom(platform) - int(size * 1.22 * max(1, lines)) - 10)


def inside_safe(rect: tuple[int, int, int, int] | tuple[float, float],
                platform: str = "universal", size: tuple[int, int] = (W, H)) -> bool:
    """True when a text box (l,t,r,b) or point (x,y) sits inside the safe area."""
    l, t, r, b = safe_box(platform, size)
    if len(rect) == 2:
        x, y = rect  # type: ignore[misc]
        return l <= x <= r and t <= y <= b
    rl, rt, rr, rb = rect  # type: ignore[misc]
    return rl >= l and rt >= t and rr <= r and rb <= b


def safe_zone_overlay(platform: str = "universal", label: str | None = None,
                      color=(255, 60, 60)) -> Image.Image:
    """Editor-only guide: dims everything outside the safe area."""
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    l, t, r, b = safe_box(platform, (W, H))
    d.rectangle([0, 0, W, t], fill=(0, 0, 0, 110))
    d.rectangle([0, b, W, H], fill=(0, 0, 0, 110))
    d.rectangle([0, t, l, b], fill=(0, 0, 0, 110))
    d.rectangle([r, t, W, b], fill=(0, 0, 0, 110))
    d.rectangle([l, t, r, b], outline=color + (220,), width=4)
    if label:
        d.text((l + 12, t + 10), label, fill=color + (235,))
    return layer


# ------------------------------------------------------------------ validate
# ------------------------------------------------------------------- formats
# 2026-11-30 실측(YouTube 조회순 정렬 수집 + 공식 알고리즘 문서) 기준 포맷 레지스터.
# evidence = 우리가 직접 긁은 조회수(2026-11-30). auto = 0원 자동생산 가능 비율(%).
# money = 현금화 경로 키. 자세한 근거는 docs/YOUTUBE_CTR_PATTERNS.md.
FORMATS: dict[str, dict] = {
    "satisfying_loop": dict(
        label="만족 루프 (미니어처·슬라임·키네틱샌드)",
        look="macro_asmr", length_s=15,
        evidence=("Hokitoy 미니어처 도시락 ASMR 3억 2,508만 / 42초",
                  "DIY 슬라임 2억 6,411만 / 30초",
                  "Satisfying Artwork 2억 1,703만 / 15초"),
        auto=95, needs=("이미지 8~12장", "촬영 없음", "자체 합성 foley"),
        money=("ypp_engaged_views", "series_brand"),
        hook="첫 프레임에 완성형 결과물을 보여주고, 마지막 0.4초를 첫 프레임과 같게 붙여 루프를 만든다",
    ),
    "ai_surreal_character": dict(
        label="AI 초현실 캐릭터 (과일 베이비·침실 컨셉)",
        look="surreal_character", length_s=30,
        evidence=("Melty ASMR AI 과일베이비 1억 287만 / 136초",
                  "MessyLab 'Which bed would you sleep in' 2,477만 / 117초"),
        auto=100, needs=("이미지 생성", "느린 푸시", "foley", "라벨 자막"),
        money=("ypp_engaged_views", "affiliate_decor"),
        hook="한 컷에 한 캐릭터만, 배경은 단색 심리스 — 무엇인지 0.5초 만에 판단되게"),
    "life_hack_reveal": dict(
        label="생활 꿀팁 반전 (스퀘어에그형)",
        look="loop_reveal", length_s=30,
        evidence=("Mini Yum Chef 'Square Eggs?' 4억 2,858만 / 31초",
                  "Blusher DIY 마스크 3억 6,643만 / 213초"),
        auto=70, needs=("이미지 6~8장", "손 소품(선택)", "자막 규칙"),
        money=("ypp_engaged_views", "affiliate_living"),
        hook="'이렇게 되는 게 말이 돼?' 싶은 결과를 0.3초에 먼저 보여주고 과정을 역순으로"),
    "animal_compare": dict(
        label="동물·사물 비교 (A vs B, 라벨)",
        look="split_compare", length_s=16,
        evidence=("TURTLE REFLEX VS CAT REFLEX 1억 4,741만 / 16초",
                  "DarDar Animal Fact Time 9,564만 / 24초",
                  "World's Most Chill Animal 9,438만 / 59초"),
        auto=90, needs=("이미지 4~6장", "비교 라벨", "한 줄 팩트"),
        money=("ypp_engaged_views", "send_rate_reels"),
        hook="상단에 비교 라벨을 고정하고 좌우를 0.2초 간격으로 번갈아 — 판정을 끝까지 미룬다"),
    "fact_label_card": dict(
        label="팩트 라벨 카드 (숫자·1위·충격 사실)",
        look="fact_label", length_s=25,
        evidence=("톰토미 '태정태세문단세' 6,488만 (한국 상위권)",
                  "Zack D. Films 'Greatest FBI Mystery' 3,340만 / 58초",
                  "최강 동물·최고 기록 계열 1억 이상 다수"),
        auto=85, needs=("이미지 6~10장", "숫자 라벨", "내레이션"),
        money=("ypp_engaged_views", "app_funnel"),
        hook="첫 프레임에 숫자 하나(1위·99%·3초)만 크게, 나머지는 비운다"),
    "story_recap": dict(
        label="1분 실화·사건 요약",
        look="proof_stack", length_s=55,
        evidence=("Catching Killers 4,032만 / 59초", "Storytime 8,589만 / 31초"),
        auto=45, needs=("실제 사건 자료(라이선스)", "얼굴 또는 재현 이미지", "검증"),
        money=("ypp_engaged_views", "news_risk"),
        hook="결말을 한 문장 먼저 던지고('아버지는 알고 있었다') 시간을 거꾸로 되감는다"),
}


def format_of(name: str) -> dict | None:
    return FORMATS.get(name)


def formats_by_auto(min_auto: int = 0) -> list[tuple[str, dict]]:
    """0원 자동생산 가능 비율 기준 정렬 — 실행 순서를 정할 때 쓴다."""
    return sorted(((k, v) for k, v in FORMATS.items() if v.get("auto", 0) >= min_auto),
                  key=lambda kv: (-kv[1].get("auto", 0), -max_kv(kv[1])))


def max_kv(f: dict) -> float:
    """편의: evidence 문자열에서 첫 조회수(만 단위)만 뽑아 정렬 키로 쓴다."""
    import re
    for e in f.get("evidence", ()):
        m = re.search(r"(\d+)만", e.replace(" ", ""))
        if m:
            return float(m.group(1))
        m = re.search(r"(\d+)억", e.replace(" ", ""))
        if m:
            return float(m.group(1)) * 10000
    return 0.0


def validate() -> list[str]:
    """Static sanity check used by selftest and the web app's preset picker."""
    from studio import motion  # local import keeps this module import-light

    errs: list[str] = []
    for name, p in LOOKS.items():
        cam = p.get("camera")
        if cam not in motion.PRESETS and cam not in motion.ALIASES:
            errs.append(f"{name}: unknown camera {cam}")
        if p.get("transition") not in TRANSITIONS:
            errs.append(f"{name}: unknown transition {p.get('transition')}")
        zone = str(p.get("type_zone") or "bottom")
        if zone == "top":
            # 황금비 상단 존 룩(제품 카드 편): 헤드라인은 콤팩트(44~72 px), y 도 상단 존,
            # 자막은 44~50 px 상한. 중앙 제품 카드를 글자가 덮지 않는다는 계약을 숫자로 건다.
            if not (44 <= int(p.get("head_size") or 0) <= 72):
                errs.append(f"{name}: head_size out of range for top zone")
            if not (motion.TOP_ZONE[0] <= int(p.get("type_y") or 0) <= motion.TOP_ZONE[1]):
                errs.append(f"{name}: type_y outside top zone")
            if int(p.get("caption_max") or 0) > 50:
                errs.append(f"{name}: caption_max over 50 px for top zone")
        else:
            if not (60 <= int(p.get("head_size") or 0) <= 140):
                errs.append(f"{name}: head_size out of range")
            if int(p.get("type_y") or 0) < 900 or int(p.get("type_y") or 0) > 1500:
                errs.append(f"{name}: type_y outside lower third")
        b, s = p.get("scrim") or (0, 0)
        if not (0 <= b <= 1 and 0 <= s <= 1 and s <= 1):
            errs.append(f"{name}: bad scrim")
    missing = set(TRANSITIONS) - {"cut", "crossfade", "whip_left", "zoom_punch",
                                  "luma_wipe", "glitch_cut", "fade_black", "flash_punch"}
    if missing:
        errs.append(f"transitions missing: {sorted(missing)}")
    for name, f in FORMATS.items():
        if f.get("look") not in LOOKS:
            errs.append(f"format {name}: unknown look {f.get('look')}")
        if not (10 <= int(f.get("length_s") or 0) <= 120):
            errs.append(f"format {name}: length_s out of range")
        if not (0 <= int(f.get("auto") or 0) <= 100):
            errs.append(f"format {name}: auto out of range")
        if not f.get("evidence") or not f.get("hook"):
            errs.append(f"format {name}: evidence/hook missing")
    return errs
