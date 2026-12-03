import os, json, subprocess, sys, wave, struct, tempfile, time, numpy as np
from studio import formats, layouts, aerial, pipeline, audio_bed, mixer
from studio.aerial_fast import FastAerialCamera

def srt_time(t: float) -> str:
    h, m = divmod(int(t), 3600)
    m, s = divmod(m, 60)
    return f"{h:02}:{m:02}:{s:02},{int((t-int(t))*1000):03}"

class _ImageSource:
    """정지 이미지 → 팬/슬로우 줌. 프레임마다 PIL 없이 슬라이스만 한다."""
    def __init__(self, path, size, pan: str = "left"):
        import cv2
        img = cv2.imread(path)
        if img is None:
            raise FileNotFoundError(path)
        h, w = img.shape[:2]
        self.sw, self.sh = size
        scale = max(self.sw / w, self.sh / h) * 1.06
        self.img = cv2.resize(img, (max(self.sw, int(w * scale)), max(self.sh, int(h * scale))))
        self.pan = pan or "none"
    def frame_np(self, p: float):
        span_x = self.img.shape[1] - self.sw
        span_y = self.img.shape[0] - self.sh
        if self.pan == "left":
            off_x = int(span_x * p)
        elif self.pan == "right":
            off_x = int(span_x * (1 - p))
        else:
            off_x = span_x // 2
        off_y = span_y // 2
        view = self.img[off_y:off_y + self.sh, off_x:off_x + self.sw]
        return np.ascontiguousarray(view[:, :, ::-1])   # BGR → RGB 복사본(오버레이가 원본을 더럽히지 않게)

class _TitleSource:
    """텍스트 전용 컷의 배경 — 짙은 남색 그라디언트(캐시)."""
    def __init__(self, size):
        w, h = size
        ramp = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        top, bot = np.array([22, 30, 44], np.float32), np.array([6, 8, 12], np.float32)
        col = (top[None, :] * (1 - ramp) + bot[None, :] * ramp).astype(np.uint8)
        self.frame = np.ascontiguousarray(np.repeat(col[:, None, :], w, axis=1))
    def frame_np(self, p): return self.frame.copy()

class _PanoSource:
    """거리뷰 파노라마 — 여러 장을 진행도에 따라 이어 붙이고, 장마다 살짝 팬한다."""
    def __init__(self, paths, size, pan: str = "left"):
        import cv2
        self.sw, self.sh = size
        self.images = []
        for p in paths:
            img = cv2.imread(p)
            if img is None:
                continue
            h, w = img.shape[:2]
            sc = max(self.sw / w, self.sh / h) * 1.05
            self.images.append(cv2.resize(img, (max(self.sw, int(w * sc)), max(self.sh, int(h * sc)))))
        if not self.images:
            raise FileNotFoundError("파노라마 이미지가 없다")
        self.pan = pan or "left"

    def frame_np(self, p: float):
        n = len(self.images)
        idx = min(n - 1, int(p * n * 0.999))
        img = self.images[idx]
        span_x = img.shape[1] - self.sw
        local = (p * n) - idx
        off = int(span_x * (local if self.pan == "left" else 1 - local)) if span_x > 0 else 0
        off_y = (img.shape[0] - self.sh) // 2
        view = img[off_y:off_y + self.sh, off:off + self.sw]
        return np.ascontiguousarray(view[:, :, ::-1])


class _SplitSource:
    """상하 50:50 분할 — 위는 상공 비행, 아래는 거리뷰(또는 근접 항공)."""
    def __init__(self, top, bottom, size):
        self.top, self.bottom = top, bottom
        self.w, self.h = size
        self.buf = np.zeros((self.h, self.w, 3), dtype=np.uint8)

    def frame_np(self, p: float):
        half = self.h // 2
        t = self.top.frame_np(p)
        b = self.bottom.frame_np(p)
        self.buf[:half] = t[:half]
        self.buf[half:] = b[self.h - half - (self.h - 2 * half):][:self.h - half] if False else b[:self.h - half]
        return self.buf


_CAM_CACHE = {}
def _source_from_spec(spec: dict, size, wdir):
    """{"aerial": {...}} | {"images": [paths]} | {"asset": path} → 프레임 소스."""
    if not spec:
        raise ValueError("빈 scene spec")
    if spec.get("aerial"):
        return _aerial_source(spec["aerial"], size)
    if spec.get("images"):
        return _PanoSource(spec["images"], size, spec.get("pan", "left"))
    if spec.get("asset") or spec.get("path"):
        return _ImageSource(spec.get("asset") or spec.get("path"), size, spec.get("pan", "left"))
    raise ValueError(f"알 수 없는 scene spec: {list(spec)[:4]}")


def _aerial_source(s: dict, size):
    key = (id(s), size)
    if key not in _CAM_CACHE:
        path = s.get("path")
        if not path and s.get("path_file"):
            path = aerial.load_path(s["path_file"])
        if not path:
            raise ValueError("aerial scene 에 path/path_file 이 없다")
        spec = {k: v for k, v in s.items() if k not in ("path", "path_file")}
        _CAM_CACHE[key] = FastAerialCamera(spec, path, size, coarse=bool(spec.get("coarse_zoom")))
    return _CAM_CACHE[key]


def source_for(scene, cfg, wdir):
    if scene.get("kind") == "split" or scene.get("split"):
        w, h = cfg["w"], cfg["h"]
        top = _source_from_spec(scene.get("top") or {"aerial": scene.get("aerial_top")}, (w, h // 2))
        bottom = _source_from_spec(scene.get("bottom") or {}, (w, h - h // 2))
        return _SplitSource(top, bottom, (w, h))
    s = scene.get("aerial")
    if s:
        return _aerial_source(s, (cfg["w"], cfg["h"]))
    if scene.get("kind") == "image":
        return _ImageSource(scene.get("asset") or scene.get("path"), (cfg["w"], cfg["h"]), scene.get("pan", "left"))
    return _TitleSource((cfg["w"], cfg["h"]))

def plan_timeline(episode, wdir, cfg):
    timeline, total, voices, warnings, dropped = [], 0.0, [], [], []
    for i, sc in enumerate(episode["scenes"]):
        dur = sc.get("min_s", 3.0)
        pcm, adur = None, 0.0
        try:
            if sc.get("audio"): pcm, adur = pipeline.load_audio(sc["audio"])
            elif (sc.get("line") or "").strip(): pcm, adur = pipeline.synth(sc["line"], wdir, i)
        except Exception as e: warnings.append(f"Scene {i} audio fail: {e}")
        if adur > 0: dur = max(dur, adur + 0.65)
        if total + dur > episode.get("max_duration_s", 300):
            dropped.append(i); continue
        timeline.append((i, total, dur, pcm))
        if pcm is not None: voices.append((pcm, total + 0.35))
        total += dur
    if total < cfg["min_s"]: timeline[-1] = (timeline[-1][0], timeline[-1][1], timeline[-1][2] + (cfg["min_s"] - total), timeline[-1][3])
    return timeline, max(total, cfg["min_s"]), voices, warnings, dropped

def build_audio(episode, timeline, voices, total, wdir):
    path = os.path.join(wdir, "audio.wav")
    bed = audio_bed.make_bed(total, bpm=episode.get("bpm", 92))
    v_track = np.zeros(int(total * 44100) + 44100, dtype=np.float32)
    for pcm, start in voices:
        idx = int(start * 44100)
        v_track[idx:idx+len(pcm)] += pcm
    mix = mixer.mix_tracks(v_track[:int(total*44100)], total, music=audio_bed.duck(bed, v_track[:int(total*44100)]))
    mix = np.asarray(mix, dtype=np.float32)
    if mix.ndim == 1:
        mix = np.repeat(mix[:, None], 2, axis=1)
    mix = mix[:int(total * 44100)]
    def _write(buf):
        with wave.open(path, 'wb') as f:
            f.setnchannels(2); f.setsampwidth(2); f.setframerate(44100)
            f.writeframes((np.clip(buf, -1, 1) * 32767).astype(np.int16).tobytes())
    cur = mix
    _write(cur)
    # 라우드니스 목표(-14 LUFS) — 측정→게인→재측정을 두 번까지. 소프트 리미터(tanh)로
    # 피크만 눌러 true peak 를 지키므로 게인이 다시 깎이지 않는다.
    try:
        from studio import qa
        for _ in range(2):
            m = qa.loudness(path)
            if not m:
                break
            diff = -14.0 - float(m["input_i"])
            if abs(diff) < 0.5:
                break
            gain = min(4.0, max(0.25, 10 ** (diff / 20.0)))
            cur = np.tanh(cur * gain / 0.95) * 0.95
            _write(cur)
    except Exception:
        pass
    return path

def _render_impl(episode, out_path, work_dir=None):
    wdir = work_dir or tempfile.mkdtemp(prefix="fastrender_")
    os.makedirs(wdir, exist_ok=True)
    cfg = formats.apply(episode.get("format", "long"))
    tl, total, voices, warns, dropped = plan_timeline(episode, wdir, cfg)
    wav = build_audio(episode, tl, voices, total, wdir)
    lay = {"name": cfg["name"], "w": cfg["w"], "h": cfg["h"], **cfg["layout"]}
    layers = {idx: layouts.build_overlay(episode["scenes"][idx], lay, episode, idx, len(tl))
              for idx, _s, _d, _p in tl}
    
    vid_tmp = os.path.join(wdir, "tmp.mp4")
    cmd = [pipeline.ffmpeg(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{cfg['w']}x{cfg['h']}", "-r", str(cfg["fps"]), "-i", "-", "-c:v", "libx264",
           "-preset", os.environ.get("SHORTS_X264_PRESET", "superfast" if cfg["name"] == "long" else "veryfast"),
           "-crf", os.environ.get("SHORTS_X264_CRF", "25" if cfg["name"] == "long" else "22"),
           "-profile:v", "high",
           "-pix_fmt", "yuv420p", "-threads", os.environ.get("SHORTS_X264_THREADS", "1"),
           "-movflags", "+faststart", vid_tmp]
    # 타일·모자이크·이미지·오버레이는 인코더를 띄우기 전에 모두 준비한다.
    # 첫 프레임에서 타일 300장을 받으면 렌더 시간이 몇 배로 보이고 실제로도 느려진다.
    sources = {idx: source_for(episode["scenes"][idx], cfg, wdir) for idx, _s, _d, _p in tl}
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    start_t, f_count = time.time(), 0
    try:
        for idx, start, dur, _ in tl:
            src = sources[idx]
            f_total = int(dur * cfg["fps"])
            for f_i in range(f_total):
                p = f_i / (f_total - 1) if f_total > 1 else 0.0
                frame = src.frame_np(p)
                layouts.composite(frame, layers[idx])
                layouts.draw_progress(frame, lay, start + f_i / cfg["fps"], total)
                proc.stdin.write(frame.tobytes())
                f_count += 1
                if f_count % (cfg["fps"] * 5) == 0: print(f"Frames: {f_count}, ETA: {int((total-f_count/cfg['fps']))}s", file=sys.stderr)
    finally:
        proc.stdin.close(); proc.wait()
    
    mux = subprocess.run([pipeline.ffmpeg(), "-y", "-loglevel", "error", "-i", vid_tmp, "-i", wav,
                          "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                          "-shortest", "-movflags", "+faststart",
                          out_path], capture_output=True, text=True)
    if mux.returncode != 0:
        raise RuntimeError("ffmpeg mux 실패: " + (mux.stderr or "")[-600:])
    with open(out_path.replace(".mp4", ".srt"), "w") as f:
        for i, (idx, start, dur, _) in enumerate(tl):
            f.write(f"{i+1}\n{srt_time(start)} --> {srt_time(start+dur)}\n{episode['scenes'][idx].get('line', '')}\n\n")
    elapsed = time.time() - start_t
    return {"out": out_path, "srt": out_path.replace(".mp4", ".srt"), "wav": wav,
            "duration_s": round(total, 2), "frames": f_count,
            "elapsed_s": round(elapsed, 1), "render_fps": round(f_count / max(elapsed, 0.01), 1),
            "warnings": warns, "dropped_scenes": dropped, "format": cfg["name"]}

def render_episode(episode, out_path, work_dir=None):
    """포맷 전역(motion/aerial)을 롱폼으로 바꿨다가 **반드시** 쇼츠로 되돌린다.

    같은 프로세스에서 다른 테스트·렌더가 이어지면 1080x1920 전역이 1920x1080 으로
    남아 레이아웃 테스트가 깨졌다(2026-12-03). 렌더는 자기 전역을 책임진다.
    """
    try:
        return _render_impl(episode, out_path, work_dir=work_dir)
    finally:
        formats.restore()


def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--episode", required=True); p.add_argument("--out", required=True); p.add_argument("--work-dir")
    args = p.parse_args()
    with open(args.episode) as f: ep = json.load(f)
    print(json.dumps(render_episode(ep, args.out, args.work_dir)))
    return 0

if __name__ == "__main__": sys.exit(main())
