"""AI 음성 프리셋 — edge-tts 한국어 실제 음성 + 속도·음높이 변형.

2026-12-01 이 환경 실측: `edge_tts.list_voices()` 의 ko-KR 은 **3종**뿐이다
(`ko-KR-InJoonNeural`·`ko-KR-SunHiNeural`·`ko-KR-HyunsuMultilingualNeural`).
BongJin·GookMin 등은 이 빌드(edge-tts 7.3.1)에 없어서 **없는 이름을 만들지 않는다.**
대신 실제로 존재하는 3종 음성에 속도·음높이를 달리한 6개 프리셋을 등록하고, 각 프리셋이
실제로 합성되는지 `test_all()` 로 검증한다. 복제 목소리(LocalCrispASR)와는 별개 층이다.

    python3 -m studio.voice.presets test          # 6프리셋 실제 합성 검증
    python3 -m studio.voice.presets list
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

#: id → (edge 음성, 속도, 음높이, 성별, 성격, 어울리는 카테고리)
PRESETS: dict[str, dict] = {
    "injoon-standard": dict(voice="ko-KR-InJoonNeural", rate="+8%", pitch="+0Hz",
                            gender="남", feel="차분·설명형", fit=["생활", "주방", "가전", "디지털"],
                            breath_min=22, breath_commas=2),
    "injoon-low": dict(voice="ko-KR-InJoonNeural", rate="-4%", pitch="-14Hz",
                       gender="남", feel="저음·신뢰", fit=["가전", "디지털", "스포츠"],
                       breath_min=24, breath_commas=2),
    "sunhi-bright": dict(voice="ko-KR-SunHiNeural", rate="+12%", pitch="+10Hz",
                         gender="여", feel="밝음·리뷰", fit=["뷰티", "패션", "식품"],
                         breath_min=20, breath_commas=3),
    "sunhi-calm": dict(voice="ko-KR-SunHiNeural", rate="-2%", pitch="-6Hz",
                       gender="여", feel="차분·정보", fit=["건강", "출산", "반려동물"],
                       breath_min=26, breath_commas=2),
    "hyunsu-friendly": dict(voice="ko-KR-HyunsuMultilingualNeural", rate="+6%", pitch="+0Hz",
                            gender="남", feel="친근·일상", fit=["생활", "식품", "반려동물"],
                            breath_min=24, breath_commas=2),
    "hyunsu-fast": dict(voice="ko-KR-HyunsuMultilingualNeural", rate="+20%", pitch="+8Hz",
                        gender="남", feel="빠름·훅", fit=["패션", "뷰티", "스포츠"],
                        breath_min=26, breath_commas=2),
}

#: 리뷰 유형(축이 아니라 개별 id) → 어울리는 톤. 6프리셋에만 매핑한다.
REVIEW_TONE: dict[str, set[str]] = {
    "sunhi-bright": {"season", "absorb", "design", "gift", "repurchase", "switch"},
    "sunhi-calm": {"sensitive", "family", "pet", "eco", "hygiene", "beginner"},
    "injoon-low": {"build", "safety", "power", "durability", "result", "as"},
    "injoon-standard": {"value", "compat", "bulk", "storage", "complain"},
    "hyunsu-friendly": {"single", "clean", "time", "delivery", "hygiene", "portable"},
    "hyunsu-fast": {"portable", "repurchase", "beginner", "time"},
}


def get(preset_id: str) -> dict:
    return dict(PRESETS.get(preset_id) or PRESETS["injoon-standard"], id=preset_id if preset_id in PRESETS else "injoon-standard")


def for_product(product: dict) -> dict:
    """카테고리 적합 + 상품ID 해시로 결정적 선택(같은 카테고리라도 상품마다 교차)."""
    cat = str(product.get("category_name") or product.get("category") or "")
    fits = [pid for pid, p in PRESETS.items() if any(f in cat for f in p["fit"])]
    pool = fits or list(PRESETS)
    key = str(product.get("id") or product.get("product_id") or product.get("name") or "")
    idx = sum(ord(c) for c in key) % len(pool)
    return get(pool[idx])


def for_review_types(intel: dict, product: dict) -> dict:
    """리뷰 유형·상품 성격으로 톤을 고른다 — 6프리셋 중 하나, 이유를 함께 남긴다.

    유형 적합(개수) → 카테고리 적합(0.5) 순으로 점수를 내고, 동점이면 상품ID 해시로
    결정적으로 교차한다(같은 상품은 항상 같은 목소리).
    """
    intel = intel or {}
    ids = [str(r.get("id") or "") for r in (intel.get("review_types") or [])]
    cat = str(product.get("category_name") or product.get("category") or "")
    scores: dict[str, float] = {}
    for pid, p in PRESETS.items():
        score = sum(1.0 for t in ids if t in REVIEW_TONE.get(pid, set()))
        score += 0.5 if any(f in cat for f in p["fit"]) else 0.0
        scores[pid] = score
    top = max(scores.values())
    if top <= 0:
        base = for_product(product)
        base["reason"] = "카테고리 기본값"
        return base
    pool = sorted([pid for pid, s in scores.items() if s == top])
    key = str(product.get("id") or product.get("product_id") or product.get("name") or "")
    pick = pool[sum(ord(c) for c in key) % len(pool)]
    preset = get(pick)
    matched = sorted({t for t in ids if t in REVIEW_TONE.get(pick, set())})
    preset["reason"] = f"리뷰 유형 적합: {', '.join(matched) or cat}"
    preset["scores"] = {k: round(v, 1) for k, v in scores.items()}
    return preset


def with_breath(text: str, preset: dict | None = None) -> str:
    """프리셋의 호흡 설정으로 TTS 문장을 다듬는다(쉼표는 뜻을 바꾸지 않는다)."""
    from studio import korean_text as K

    p = preset or {}
    return K.with_breath(text, min_chars=int(p.get("breath_min") or 22),
                         max_commas=int(p.get("breath_commas") or 2))


def apply_env(preset: dict) -> dict:
    """공유 엔진이 이 프리셋으로 말하도록 환경변수에 실어 준다(프로세스 단위).

    2026-12-02 수리 — 예전에는 여기서 `SHORTS_TTS_ENGINE=edge` 를 **기본값으로 박아**
    복제 목소리 프로필이 있어도 매 렌더가 edge(AI 음성)로 내려갔다. 그것이 존 님의
    "목소리가 너무 AI 같다 / 내 목소리 더빙이 전혀 안 된다"의 직접 원인이었다.
    이제 프리셋은 edge **폴백일 때만** 쓰이는 음성·속도·음높이를 적어 두고,
    엔진 선택은 프로필/`SHORTS_TTS_ENGINE`(명시했을 때만) 이 정한다.
    """
    os.environ["SHORTS_TTS_VOICE"] = preset["voice"]
    os.environ["SHORTS_TTS_RATE"] = preset["rate"]
    os.environ["SHORTS_TTS_PITCH"] = preset["pitch"]
    return dict(id=preset["id"], voice=preset["voice"], rate=preset["rate"], pitch=preset["pitch"])


SAMPLE = "이거 진짜 쓸 만할까? 직접 따져봤습니다."


def test_all(out_dir: str = "") -> list[dict]:
    """6프리셋을 실제로 한 줄씩 합성해 본다 — 실패한 프리셋은 실패로 남긴다."""
    from . import engines

    out = Path(out_dir or (Path.cwd() / "out" / "voice_presets"))
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for pid, p in PRESETS.items():
        wav = out / f"{pid}.wav"
        try:
            eng = engines.EdgeEngine(voice=p["voice"], rate=p["rate"], pitch=p["pitch"])
            res = eng.synthesize(None, SAMPLE, tone="hook", out_path=str(wav))
            rows.append(dict(id=pid, ok=bool(wav.exists()), voice=p["voice"], rate=p["rate"],
                             pitch=p["pitch"], gender=p["gender"], feel=p["feel"],
                             duration_s=res.get("duration_s"), bytes=wav.stat().st_size if wav.exists() else 0,
                             path=str(wav)))
        except Exception as exc:  # noqa: BLE001 — 실패를 숨기지 않는다
            rows.append(dict(id=pid, ok=False, voice=p["voice"], error=f"{type(exc).__name__}: {exc}"[:160]))
    (out / "report.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return rows


def main(argv=None) -> int:
    import sys

    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "list"
    if cmd == "list":
        for pid, p in PRESETS.items():
            print(f"{pid:16s} {p['voice']:32s} rate={p['rate']:5s} pitch={p['pitch']:6s} {p['gender']} {p['feel']}")
        return 0
    if cmd == "test":
        rows = test_all(argv[1] if len(argv) > 1 else "")
        for r in rows:
            print(json.dumps(r, ensure_ascii=False))
        ok = [r for r in rows if r["ok"]]
        print(f"\n검증: {len(ok)}/{len(rows)} 프리셋 실제 합성 성공")
        return 0 if len(ok) == len(rows) else 1
    if cmd == "for":
        print(json.dumps(for_product(dict(id=argv[1], category_name=argv[2] if len(argv) > 2 else "")), ensure_ascii=False))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
