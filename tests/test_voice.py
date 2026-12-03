"""보이스 클로닝 모듈 단위 테스트 (모델·네트워크 불필요).

    python3 -m pytest tests/test_voice.py -q      # 또는
    python3 -m unittest tests.test_voice -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from studio.voice import asr, engines, preprocess, profile, scripts  # noqa: E402


def tone(freq: float, sec: float, sr: int = 24000, amp: float = 0.3) -> np.ndarray:
    t = np.arange(int(sr * sec)) / sr
    # 배음까지 넣어 말소리 대역(300~3400Hz)에 에너지가 있게 만든다
    return (amp * (np.sin(2 * np.pi * freq * t) + 0.5 * np.sin(2 * np.pi * freq * 3 * t))).astype(np.float32)


class TestScripts(unittest.TestCase):
    def test_presets_have_three_tones(self):
        for key in scripts.PRESETS:
            s = scripts.get(key)
            self.assertEqual(s.tones(), ["hook", "explain", "cta"], key)
            for ln in s.lines:
                self.assertGreater(len(ln.text), 5)

    def test_busan_preset_is_dialect(self):
        text = scripts.get("busan-ajossi").full_text
        self.assertTrue(any(w in text for w in ("아이가", "하이소", "네예", "뭐꼬")))
        self.assertNotIn("아닙니다", text)

    def test_recording_sheet_lists_all_lines(self):
        sheet = scripts.format_for_recording("busan-ajossi")
        for ln in scripts.get("busan-ajossi").lines:
            self.assertIn(ln.text, sheet)
        self.assertIn("녹음 대본", sheet)

    def test_unknown_preset_raises(self):
        with self.assertRaises(KeyError):
            scripts.get("nope")


class TestPreprocess(unittest.TestCase):
    def test_analyze_reports_band_ratio(self):
        sr = 24000
        x = tone(500, 2.0, sr)
        m = preprocess.analyze(x, sr)
        self.assertAlmostEqual(m["duration_s"], 2.0, places=2)
        self.assertGreater(m["voice_band_ratio"], 0.5)

    def test_gate_flags_short_clip(self):
        rep = preprocess.gate(preprocess.analyze(tone(200, 1.0), 24000), min_sec=3.0)
        self.assertFalse(rep.ok)
        self.assertTrue(any("짧" in i for i in rep.issues))

    def test_gate_flags_rumble(self):
        sr = 24000
        rumble = (0.5 * np.sin(2 * np.pi * 55 * np.arange(sr * 5) / sr)).astype(np.float32)
        rep = preprocess.gate(preprocess.analyze(rumble, sr))
        self.assertFalse(rep.ok)
        self.assertTrue(any("저역" in i or "말소리" in i for i in rep.issues))

    def test_split_utterances_counts_pauses(self):
        sr = 24000
        x = np.concatenate([tone(220, 1.5, sr), np.zeros(sr // 2, np.float32), tone(220, 1.5, sr)])
        segs = preprocess.split_utterances(x, sr)
        self.assertEqual(len(segs), 2)
        self.assertLess(segs[0][1], segs[1][0])

    def test_trim_silence_drops_edges(self):
        sr = 24000
        x = np.concatenate([np.zeros(sr, np.float32), tone(220, 1.0, sr), np.zeros(sr, np.float32)])
        y = preprocess.trim_silence(x, sr)
        self.assertLess(len(y), len(x))
        self.assertGreater(len(y), sr * 0.9)

    def test_roundtrip_wav(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.wav")
            preprocess.write_wav(p, tone(200, 0.5), 24000)
            x, sr = preprocess.read_wav(p)
            self.assertEqual(sr, 24000)
            self.assertEqual(len(x), 12000)


class TestProfile(unittest.TestCase):
    def test_save_load_roundtrip_and_paths(self):
        with tempfile.TemporaryDirectory() as d:
            preprocess.write_wav(os.path.join(d, "hook.wav"), tone(200, 1.0), 24000)
            with open(os.path.join(d, "hook.txt"), "w", encoding="utf-8") as f:
                f.write("테스트 대본\n")
            p = profile.VoiceProfile(name="t", root=d, script_set="busan-ajossi")
            p.refs["hook"] = profile.Ref("hook", "hook.wav", "테스트 대본", 1.0, {})
            p.save()
            q = profile.VoiceProfile.load(d)
            self.assertEqual(q.name, "t")
            self.assertEqual(q.ref_for("hook").text, "테스트 대본")
            self.assertTrue(os.path.exists(q.abs("hook.wav")))
            # 톤이 없으면 기본(explain→없으면 첫 번째)으로 폴백
            self.assertEqual(q.ref_for("cta").tone, "hook")
            with open(os.path.join(d, "profile.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["name"], "t")

    def test_missing_profile_raises(self):
        with self.assertRaises(FileNotFoundError):
            profile.VoiceProfile.load("/nonexistent/profile")


class TestASR(unittest.TestCase):
    def test_cer_identical_is_zero(self):
        self.assertEqual(asr.cer("이거 진짜 좋다 아이가", "이거 진짜 좋다 아이가!"), 0.0)

    def test_cer_partial(self):
        c = asr.cer("이거 진짜 좋다 아이가", "이거 진짜 좋다")
        self.assertGreater(c, 0.1)
        self.assertLess(c, 0.6)

    def test_normalize_strips_punct_space(self):
        self.assertEqual(asr.normalize("가격 보고, 질렀다!"), "가격보고질렀다")


class TestEngines(unittest.TestCase):
    def test_build_cmd_has_required_consent_flags(self):
        e = engines.LocalCrispASR(binary="/bin/true", backend="cosyvoice3-tts")
        cmd = e.build_cmd("ref.wav", "대본", "안녕하세요", "out.wav")
        self.assertIn("--i-have-rights", cmd)
        self.assertIn("--accept-marking-responsibility", cmd)
        self.assertIn("--ref-text", cmd)
        self.assertIn("cosyvoice3-tts", cmd)
        self.assertEqual(cmd[cmd.index("-tl") + 1], "ko")

    def test_build_cmd_adds_codec_for_qwen3(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "qwen3-tts-tokenizer-12hz.gguf"), "wb") as f:
                f.write(b"x")
            e = engines.LocalCrispASR(binary="/bin/true", backend="qwen3-tts", models_dir=d)
            cmd = e.build_cmd("r.wav", "t", "x", "o.wav")
            self.assertIn("--codec-model", cmd)

    def test_split_text_keeps_chunks_short(self):
        long = ("이거 뭐꼬? 이거 진짜 써 보고 깜짝 놀랬다 아이가. "
                "자세한 건 프로필 링크 일 번, 거기서 확인하고 질러 버리이소.")
        chunks = engines.split_text(long, max_chars=22)
        self.assertGreater(len(chunks), 1)
        for c in chunks:
            self.assertLessEqual(len(c), 22)
        self.assertEqual("".join(chunks).replace(" ", ""), long.replace(" ", ""))

    def test_split_text_never_splits_numbers(self):
        # 2026-12-03: "7,150원" 이 "7," / "150원", "2.5L" 이 "2." / "5L" 로 갈려 따로 읽혔다.
        line = "같은 세제 49개 중 중간값은 7,150원이고, 2.5L이 13개예요"
        chunks = engines.split_text(line, max_chars=12)
        for c in chunks:
            self.assertLessEqual(len(c), 12)
            self.assertFalse(c.endswith(("7,", "2.")), chunks)
        self.assertTrue(any("7,150원이고" in c for c in chunks), chunks)
        self.assertTrue(any("2.5L이" in c for c in chunks), chunks)
        self.assertEqual("".join(chunks).replace(" ", ""), line.replace(" ", ""))
        # 어절 한가운데를 자르지 않는다(공백으로 나눌 수 있는 한)
        words = set(line.replace(",", " ").split())
        for c in chunks:
            for w in c.replace(",", " ").split():
                self.assertIn(w, words, chunks)

    def test_split_text_short_passthrough(self):
        self.assertEqual(engines.split_text("짧은 문장", 22), ["짧은 문장"])

    def test_pick_engine_falls_back_to_edge(self):
        old = {k: os.environ.get(k) for k in ("SHORTS_TTS_URL", "CRISPASR_BIN")}
        os.environ.pop("SHORTS_TTS_URL", None)
        os.environ["CRISPASR_BIN"] = "/nonexistent/crispasr"
        try:
            p = profile.VoiceProfile(name="p", root=".", script_set="busan-ajossi")
            self.assertIsInstance(engines.pick_engine(p), engines.EdgeEngine)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_pick_engine_prefers_remote_when_url_set(self):
        old = os.environ.get("SHORTS_TTS_URL")
        os.environ["SHORTS_TTS_URL"] = "https://example.invalid"
        try:
            p = profile.VoiceProfile(name="p", root=".", script_set="busan-ajossi")
            self.assertIsInstance(engines.pick_engine(p), engines.HttpEngine)
        finally:
            if old is None:
                os.environ.pop("SHORTS_TTS_URL", None)
            else:
                os.environ["SHORTS_TTS_URL"] = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
