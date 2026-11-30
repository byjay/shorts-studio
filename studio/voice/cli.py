"""`voice_clone.py` CLI.

    python3 voice_clone.py doctor
    python3 voice_clone.py scripts --set busan-ajossi        # 녹음할 대본 출력
    python3 voice_clone.py enroll --audio rec.m4a --profile voices/john
    python3 voice_clone.py say --profile voices/john --text "..." --tone hook --out a.wav
    python3 voice_clone.py say --profile voices/john --text "..." --check      # ASR 역검증까지
    python3 voice_clone.py batch --profile voices/john --lines lines.jsonl --outdir out/
    python3 voice_clone.py info --profile voices/john

종료코드: 0 성공, 1 실패, 2 설정/입력 오류.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import asr, engines, preprocess, profile, scripts


def _print_doctor() -> int:
    import platform

    print("== 환경 ==")
    print(" python  :", platform.python_version(), platform.machine())
    try:
        with open("/proc/meminfo") as f:
            mem = {ln.split(":")[0]: ln.split(":")[1].strip() for ln in f if ":" in ln}
        print(" 메모리  :", mem.get("MemTotal"), "/ 사용가능", mem.get("MemAvailable"))
    finally:
        pass
    print(" CPU 수  :", os.cpu_count())
    print(" ffmpeg  :", preprocess.ffmpeg_bin())

    binp = engines.find_crispasr()
    print(" crispasr:", binp or "없음 (CRISPASR_BIN 또는 models/crispasr/crispasr)")
    md = engines.find_models_dir()
    print(" 모델폴더:", md or "없음 (CRISPASR_MODELS 또는 models/tts)")
    if md:
        for fn in sorted(os.listdir(md)):
            if fn.endswith((".gguf", ".bin")):
                print(f"   - {fn} ({os.path.getsize(os.path.join(md, fn)) // 1048576}MB)")
    print(" 원격URL :", os.environ.get("SHORTS_TTS_URL") or "없음")
    print()
    print("== 엔진 선택 ==")
    tmp = profile.VoiceProfile(name="probe", root=".", script_set="busan-ajossi")
    print(" ->", type(engines.pick_engine(tmp)).__name__)
    return 0


def _cmd_scripts(a) -> int:
    print(scripts.format_for_recording(a.set))
    return 0


def _cmd_enroll(a) -> int:
    if not os.path.exists(a.audio):
        print(f"녹음 파일이 없습니다: {a.audio}", file=sys.stderr)
        return 2
    prof, warns = profile.enroll(a.audio, a.profile, name=a.name, script_set=a.set)
    print(f"등록 완료: {prof.root}")
    for tone, ref in prof.refs.items():
        q = ref.quality
        print(f"  [{tone}] {ref.wav}  {ref.duration_s}s  "
              f"SNR {q.get('snr_db')}dB  대본: {ref.text}")
    if prof.notes:
        print("  품질:", prof.notes)
    for w in warns:
        print("  ⚠ " + w, file=sys.stderr)
    return 0


def _cmd_say(a) -> int:
    prof = profile.VoiceProfile.load(a.profile)
    engine = (engines.LocalCrispASR(backend=a.backend, threads=a.threads)
              if a.engine == "local" else
              engines.EdgeEngine() if a.engine == "edge" else
              engines.HttpEngine(os.environ.get("SHORTS_TTS_URL", ""), backend=a.backend)
              if a.engine == "http" else engines.pick_engine(prof))
    out = a.out or os.path.join(prof.out_dir(), f"say_{a.tone}.wav")
    text = a.text
    if a.text_file:
        text = open(a.text_file, encoding="utf-8").read().strip()
    res = engine.synthesize(prof, text=text, tone=a.tone, out_path=out)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if a.check:
        rep = asr.check(text, out)
        print(json.dumps({"asr_check": rep}, ensure_ascii=False, indent=1))
        if not rep["ok"]:
            print("  ⚠ ASR 역검증 CER 높음 — 사투리 정규화 영향일 수 있으니 직접 들어 보세요.",
                  file=sys.stderr)
    return 0


def _cmd_batch(a) -> int:
    prof = profile.VoiceProfile.load(a.profile)
    engine = engines.pick_engine(prof)
    os.makedirs(a.outdir, exist_ok=True)
    items = []
    with open(a.lines, encoding="utf-8") as f:
        for i, ln in enumerate(f):
            ln = ln.strip()
            if not ln:
                continue
            if ln.startswith("{"):
                d = json.loads(ln)
                items.append((d.get("id", f"line{i:02d}"), d.get("text", ""), d.get("tone", "explain")))
            else:
                items.append((f"line{i:02d}", ln, "explain"))
    results = []
    for sid, text, tone in items:
        out = os.path.join(a.outdir, f"{sid}.wav")
        res = engine.synthesize(prof, text=text, tone=tone, out_path=out)
        if a.check:
            res["asr"] = asr.check(text, out)
        results.append(res)
        print(f"[{sid}] {res['duration_s']}s  {res['provider']}  {out}", flush=True)
    total = round(sum(r["duration_s"] for r in results), 2)
    json.dump({"profile": prof.name, "items": results, "total_s": total},
              open(os.path.join(a.outdir, "index.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print(f"총 {len(results)}줄 / {total}s")
    return 0


def _cmd_info(a) -> int:
    prof = profile.VoiceProfile.load(a.profile)
    print(json.dumps({
        "name": prof.name, "root": prof.root, "script_set": prof.script_set,
        "language": prof.language, "engine": prof.engine, "created": prof.created,
        "source_audio": prof.source_audio, "notes": prof.notes,
        "refs": {k: {"wav": v.wav, "duration_s": v.duration_s, "text": v.text}
                 for k, v in prof.refs.items()},
    }, ensure_ascii=False, indent=1))
    return 0


def _cmd_check(a) -> int:
    print(json.dumps(asr.check(a.text, a.wav), ensure_ascii=False, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="voice_clone.py", description="쇼츠 내레이션 — 내 목소리 복제(오픈소스)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="환경/엔진 점검").set_defaults(func=lambda a: _print_doctor())

    p = sub.add_parser("scripts", help="녹음할 레퍼런스 대본 출력")
    p.add_argument("--set", default="busan-ajossi")
    p.set_defaults(func=_cmd_scripts)

    p = sub.add_parser("enroll", help="녹음 파일 등록 + 전처리 + 톤별 레퍼런스 저장")
    p.add_argument("--audio", required=True)
    p.add_argument("--profile", default="voices/main")
    p.add_argument("--name")
    p.add_argument("--set", default="busan-ajossi")
    p.set_defaults(func=_cmd_enroll)

    p = sub.add_parser("say", help="한 줄 합성")
    p.add_argument("--profile", required=True)
    p.add_argument("--text")
    p.add_argument("--text-file")
    p.add_argument("--tone", default="explain", choices=list(profile.TONES) + ["default"])
    p.add_argument("--out")
    p.add_argument("--engine", default="auto", choices=["auto", "local", "http", "edge"])
    p.add_argument("--backend", default=os.environ.get("SHORTS_TTS_BACKEND", "cosyvoice3-tts"))
    p.add_argument("--threads", type=int, default=int(os.environ.get("SHORTS_TTS_THREADS", "1")))
    p.add_argument("--check", action="store_true", help="ASR 왕복 검증")
    p.set_defaults(func=_cmd_say)

    p = sub.add_parser("batch", help="여러 줄 한꺼번에 합성")
    p.add_argument("--profile", required=True)
    p.add_argument("--lines", required=True, help="txt(한 줄=한 문장) 또는 jsonl({id,text,tone})")
    p.add_argument("--outdir", required=True)
    p.add_argument("--check", action="store_true")
    p.set_defaults(func=_cmd_batch)

    p = sub.add_parser("info", help="프로필 정보")
    p.add_argument("--profile", required=True)
    p.set_defaults(func=_cmd_info)

    p = sub.add_parser("check", help="합성 결과 ASR 역검증만")
    p.add_argument("--wav", required=True)
    p.add_argument("--text", required=True)
    p.set_defaults(func=_cmd_check)

    a = ap.parse_args(argv)
    if a.cmd == "say" and not (a.text or a.text_file):
        print("--text 또는 --text-file 이 필요합니다.", file=sys.stderr)
        return 2
    try:
        return a.func(a)
    except engines.EngineError as e:
        print(f"합성 실패: {e}", file=sys.stderr)
        return 1
    except (FileNotFoundError, KeyError, ValueError) as e:
        print(f"설정 오류: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
