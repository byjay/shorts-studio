"""HQ 렌더러 — Chromium Canvas 2D 장면을 2160×3840(1080×1920 × 2) PNG 프레임으로
찍어 x264 High profile로 인코딩한다.

v3(1080p)와 다른 점 — 화질에 직접 영향을 주는 것만:
  1) 해상도 2배(2160×3840). 모든 좌표는 1080×1920 논리 좌표 그대로 두고
     ctx.setTransform(2,0,0,2,0,0)로 그리므로 텍스트·도형이 진짜 4K 벡터로 래스터된다.
  2) 프레임을 JPEG(q92)로 저장하지 않는다 → PNG 무손실. v3는 JPEG q92 → x264 CRF20
     두 번 압축이라 이미 한 번 뭉갠 화면을 다시 압축했다.
  3) x264 High profile / CRF 16 / B프레임·CABAC·trellis. v3는 Constrained Baseline이었다.
  4) 상품 사진은 1000px 원본을 Lanczos4+언샤프로 2160px까지 올려 쓴다(assets_prep).

프레임 전달: canvas.toBlob(PNG) → 로컬 HTTP POST로 바로 디스크에 쓴다.
  (toDataURL은 base64 15MB를 CDP로 넘기느라 프레임당 1.1초가 더 걸렸다 — 실측)

명령:
  python3 engine/render.py frames <show.json> [max_frames]
  python3 engine/render.py encode <show.json> <master.wav> <out.mp4>
  python3 engine/render.py video  <show.json> <master.wav> <out.mp4>
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / 'engine'
OUT = ROOT / 'out'
FPS = 60
SCALE = float(os.environ.get('HQ_SCALE', '2'))
BASE_W, BASE_H = 1080, 1920
W, H = int(BASE_W * SCALE), int(BASE_H * SCALE)

_CHROMELIBS = '/workspace/.local/chromelibs/usr/lib/x86_64-linux-gnu'
if Path(_CHROMELIBS).exists():
    os.environ['LD_LIBRARY_PATH'] = _CHROMELIBS + (
        ':' + os.environ['LD_LIBRARY_PATH'] if os.environ.get('LD_LIBRARY_PATH') else '')

# JS: 캔버스를 PNG Blob으로 만들어 로컬 수신 엔드포인트에 POST. 완료 후 크기 반환.
JS_CAPTURE = """async (name) => {
  const c = document.getElementById('c');
  const blob = await new Promise(r => c.toBlob(r, 'image/png'));
  const res = await fetch('/__frame?name=' + name, {method: 'POST', body: blob});
  if (!res.ok) throw new Error('frame post failed ' + res.status);
  return blob.size;
}"""


class _Handler(http.server.SimpleHTTPRequestHandler):
    frame_dir: Path | None = None

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get('content-length', 0))
        data = self.rfile.read(n)
        name = self.path.split('name=', 1)[-1]
        (self.frame_dir / name).write_bytes(data)
        self.send_response(204)
        self.end_headers()


class ReuseServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve(directory=ROOT, frame_dir: Path | None = None):
    handler = functools.partial(_Handler, directory=str(directory))
    httpd = ReuseServer(('127.0.0.1', 0), handler)
    _Handler.frame_dir = frame_dir or OUT
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    httpd.port = httpd.server_address[1]
    return httpd


def ffmpeg_path():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def open_stage(playwright, port):
    browser = playwright.chromium.launch(args=[
        '--force-color-profile=srgb',
        '--disable-lcd-text',
        '--font-render-hinting=none',
        '--hide-scrollbars',
        '--disable-gpu',
    ])
    page = browser.new_page(viewport={'width': W, 'height': H}, device_scale_factor=1)
    page_path = os.environ.get('HQ_PAGE', '/engine/index.html')
    page.goto(f'http://127.0.0.1:{port}{page_path}?s={SCALE:g}', wait_until='load')
    page.wait_for_function('window.__stageReady !== undefined', timeout=60000)
    page.evaluate('window.__stageReady')
    page.wait_for_timeout(150)
    return browser, page


def frame_dir_for(show):
    d = OUT / show['id'] / f'frames{int(SCALE)}x'
    d.mkdir(parents=True, exist_ok=True)
    return d


def _drop_partial(d: Path) -> None:
    """중간에 죽어 남은 잘린 PNG를 지운다(있으면 ffmpeg가 멈춘다)."""
    from PIL import Image
    files = sorted(d.glob('f*.png'))
    for f in reversed(files[-3:]):
        try:
            Image.open(f).load()
        except Exception:  # noqa: BLE001
            print(f'  partial frame 제거: {f.name}', flush=True)
            f.unlink()


def render_frames(show, max_frames=None):
    from playwright.sync_api import sync_playwright
    total = show['cfg']['total']
    n = int(round(total * FPS))
    if max_frames:
        n = min(n, max_frames)
    d = frame_dir_for(show)
    _drop_partial(d)
    todo = [i for i in range(n) if not (d / f'f{i:05d}.png').exists()]
    print(f'  frames {n - len(todo)}/{n} already rendered', flush=True)
    if not todo:
        return n
    httpd = serve(frame_dir=d)
    t0 = time.time()
    try:
        with sync_playwright() as p:
            browser, page = open_stage(p, httpd.port)
            for k, i in enumerate(todo):
                page.evaluate(f'window.__render({i / FPS:.5f})')
                page.evaluate(JS_CAPTURE, f'f{i:05d}.png')
                if k % 60 == 0 or k == len(todo) - 1:
                    el = time.time() - t0
                    print(f'  frame {i}/{n}  {el:6.1f}s  ({el / max(k + 1, 1) * 1000:.0f} ms/frame)', flush=True)
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
    return n


def _encode_segment(frame_dir, start_i, count, dst, crf, preset):
    vf = 'format=yuv420p'   # 해상도 동일 → 크기 변환 없음(4K lanczos scale은 OOM 원인)
    cmd = [ffmpeg_path(), '-y', '-loglevel', 'error', '-nostats',
           '-framerate', str(FPS), '-start_number', str(start_i),
           '-i', str(frame_dir / 'f%05d.png'), '-frames:v', str(count),
           '-vf', vf, '-filter_threads', '1', '-threads', '1',
           '-c:v', 'libx264', '-preset', preset, '-crf', str(crf),
           '-profile:v', 'high', '-level', '5.2',
           '-x264-params', ('threads=2:bframes=3:ref=3:me=umh:subme=8:trellis=1:aq-mode=3:'
                            'rc-lookahead=20:sync-lookahead=10:deblock=-1,-1:scenecut=0'),
           '-g', '120', '-keyint_min', '60', '-pix_fmt', 'yuv420p',
           '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', '-color_range', 'tv',
           str(dst)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        print('SEG ERR:', r.stderr.decode()[-2000:])
        raise SystemExit('segment encode failed')


def encode(show, audio_wav, out_mp4, crf=16, preset='slow', seg_frames=200):
    """200프레임 세그먼트로 나눠 인코딩 후 무손실 연결. 중간에 죽어도 이어서 된다.

    (v3도 이 방식을 썼지만 세그먼트를 ultrafast/CRF21로 뽑고 다시 copy로 붙였다.
     여기서는 세그먼트 자체를 최종 화질 설정으로 뽑으므로 재압축이 없다.)
    """
    d = frame_dir_for(show)
    files = sorted(d.glob('f*.png'))
    if not files:
        raise SystemExit('no frames')
    n = len(files)
    seg_dir = OUT / show['id'] / 'seg'
    seg_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    budget = float(os.environ.get('HQ_BUDGET', '240'))
    segs = []
    for si in range(0, n, seg_frames):
        cnt = min(seg_frames, n - si)
        seg = seg_dir / f's{si // seg_frames:03d}.mp4'
        done = seg_dir / f's{si // seg_frames:03d}.ok'
        segs.append(seg)
        if done.exists() and seg.exists():
            continue
        if time.time() - t0 > budget:
            print(f'  예산 도달 — {si // seg_frames}번 세그먼트부터 이어서 실행하면 된다 '
                  f'({n - si}프레임 남음)', flush=True)
            return None
        tmp = seg.with_suffix('.part.mp4')
        _encode_segment(d, si, cnt, tmp, crf, preset)
        tmp.replace(seg)
        done.write_text(str(cnt))
        print(f'    seg {si // seg_frames:02d} frames {si}-{si + cnt - 1} '
              f'({time.time() - t0:.0f}s)', flush=True)
    lst = seg_dir / 'list.txt'
    lst.write_text(''.join(f"file '{p.name}'\n" for p in segs))
    joined = seg_dir / 'joined.mp4'
    r = subprocess.run([ffmpeg_path(), '-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0',
                        '-i', str(lst), '-c', 'copy', str(joined)], capture_output=True)
    if r.returncode != 0:
        print('CONCAT ERR:', r.stderr.decode()[-1500:])
        raise SystemExit('concat failed')
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([ffmpeg_path(), '-y', '-loglevel', 'error', '-i', str(joined), '-i', str(audio_wav),
                        '-map', '0:v', '-map', '1:a', '-c:v', 'copy',
                        '-c:a', 'aac', '-b:a', '256k', '-ar', '48000',
                        '-shortest', '-movflags', '+faststart', str(out_mp4)], capture_output=True)
    if r.returncode != 0:
        print('MUX ERR:', r.stderr.decode()[-1500:])
        raise SystemExit('mux failed')
    print(f'  encoded {n} frames -> {out_mp4} ({time.time() - t0:.0f}s)')
    return out_mp4


def render_video(show, audio_wav, out_mp4, max_frames=None):
    render_frames(show, max_frames)
    return encode(show, audio_wav, out_mp4)


if __name__ == '__main__':
    cmd = sys.argv[1]
    show = json.load(open(sys.argv[2]))
    if cmd == 'frames':
        render_frames(show, int(sys.argv[3]) if len(sys.argv) > 3 else None)
    elif cmd == 'encode':
        encode(show, sys.argv[3], sys.argv[4])
    elif cmd == 'video':
        render_video(show, sys.argv[3], sys.argv[4])
    else:
        raise SystemExit(f'unknown {cmd}')
