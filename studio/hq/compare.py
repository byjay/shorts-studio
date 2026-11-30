"""v3(1080p60) vs HQ(2160x3840 60fps) 실측 비교.

  python3 compare.py <baseline.mp4> <candidate.mp4> <out_dir> [label]

숫자는 전부 두 파일에서 직접 뽑는다(가짜 수치 없음).
  · 스트림 사실: 해상도/fps/profile/비트레이트/픽셀포맷/길이 — ffmpeg -i 파싱
  · 샤프니스: Laplacian 분산(휘도). 원본 해상도 그대로 + 1080폭으로 정규화한 값 둘 다
  · 에지 선명도: 상위 1% 그래디언트 평균(텍스트 윤곽이 얼마나 날카로운가)
  · SSIM/PSNR: 같은 시각(초) 프레임끼리. 후보를 1080폭으로 줄여 기준과 비교
    → 대본·레이아웃이 같은지(=A/B가 성립하는지) 확인용. 1.0에 가까울수록 같은 그림.
산출: <out_dir>/metrics.json, <out_dir>/preview_compare.png
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

TIMES = [1.0, 3.2, 6.5, 11.0, 16.0, 22.0, 27.0]


def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def probe(path: Path) -> dict:
    r = subprocess.run([ffmpeg(), '-hide_banner', '-i', str(path)], capture_output=True, text=True)
    txt = r.stderr
    out = {}
    m = re.search(r'Duration: (\d+):(\d+):([\d.]+)', txt)
    if m:
        out['duration_s'] = round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 2)
    m = re.search(r'bitrate: (\d+) kb/s', txt)
    if m:
        out['bitrate_kbps'] = int(m.group(1))
    m = re.search(r'Video: (\w+) \([^)]*\)[^,]*, [^,]*, [^,]*, (\d+)x(\d+) \[SAR (\d+):(\d+) DAR (\d+):(\d+)\], (\d+) kb/s, ([\d.]+) fps', txt)
    if m:
        out['codec'] = m.group(1)
        out['width'] = int(m.group(2))
        out['height'] = int(m.group(3))
        out['bitrate_kbps'] = int(m.group(8))
        out['fps'] = float(m.group(9))
    m = re.search(r'\(([a-z0-9]+) \(0x[0-9a-f]+\)?[^)]*\)?, (\w+), ([^,]+)', txt)
    if m:
        out['pix_fmt'] = m.group(2)
        out['color'] = m.group(3)
    m = re.search(r'Audio: (\w+)', txt)
    if m:
        out['audio'] = m.group(1)
    out['size_mb'] = round(path.stat().st_size / 1e6, 2)
    return out


def grab(path: Path, t: float) -> np.ndarray:
    """t초 프레임을 원본 해상도 BGR로 뽑는다."""
    # -ss 는 -i 뒤에 둔다(프레임 정확 탐색). 앞에 두면 키프레임으로 점프해 A/B가 어긋난다.
    r = subprocess.run([ffmpeg(), '-y', '-loglevel', 'error', '-i', str(path), '-ss', f'{t:.3f}',
                        '-frames:v', '1', '-f', 'image2pipe', '-vcodec', 'png', '-'],
                       capture_output=True)
    img = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise SystemExit(f'프레임 추출 실패 {path} @{t}')
    return img


def sharp(img: np.ndarray) -> dict:
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    lap = cv2.Laplacian(g, cv2.CV_64F).var()
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    top = np.percentile(mag, 99)
    edge = float(mag[mag >= top].mean())
    return {'laplacian_var': round(float(lap), 1), 'edge_acutance_top1pct': round(edge, 2)}


def ssim(a: np.ndarray, b: np.ndarray) -> float:
    from skimage.metrics import structural_similarity  # 없으면 아래 대체
    return float(structural_similarity(a, b, data_range=255))


def ssim_np(a: np.ndarray, b: np.ndarray) -> float:
    """skimage 없이 쓰는 간단 SSIM(가우시안 윈도우 근사, 8x8 블록 평균)."""
    a = a.astype(np.float64); b = b.astype(np.float64)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    mu_a = cv2.blur(a, (8, 8)); mu_b = cv2.blur(b, (8, 8))
    mu_a2, mu_b2, mu_ab = mu_a * mu_a, mu_b * mu_b, mu_a * mu_b
    var_a = cv2.blur(a * a, (8, 8)) - mu_a2
    var_b = cv2.blur(b * b, (8, 8)) - mu_b2
    cov = cv2.blur(a * b, (8, 8)) - mu_ab
    s = ((2 * mu_ab + c1) * (2 * cov + c2)) / ((mu_a2 + mu_b2 + c1) * (var_a + var_b + c2))
    return float(s.mean())


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = float(np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2))
    return 99.0 if mse == 0 else round(10 * np.log10(255 ** 2 / mse), 2)


def main(base: Path, cand: Path, out_dir: Path, label: str = ''):
    out_dir.mkdir(parents=True, exist_ok=True)
    pb, pc = probe(base), probe(cand)
    rows = []
    shots = []
    limit = min(pb.get('duration_s', 1e9), pc.get('duration_s', 1e9)) - 0.4
    for t in [x for x in TIMES if x < limit]:
        try:
            fb, fc = grab(base, t), grab(cand, t)
        except Exception:  # noqa: BLE001
            continue
        # 기준(1080폭)으로 후보를 내려 같은 크기에서 비교
        target_w = fb.shape[1]
        scale = target_w / fc.shape[1]
        fc_small = cv2.resize(fc, (target_w, int(round(fc.shape[0] * scale))), interpolation=cv2.INTER_AREA)
        if fc_small.shape[:2] != fb.shape[:2]:
            fc_small = cv2.resize(fc_small, (fb.shape[1], fb.shape[0]), interpolation=cv2.INTER_AREA)
        gb = cv2.cvtColor(fb, cv2.COLOR_BGR2GRAY)
        gc = cv2.cvtColor(fc_small, cv2.COLOR_BGR2GRAY)
        s = ssim_np(gb, gc)
        p = psnr(gb, gc)
        sb, sc = sharp(fb), sharp(fc)
        sc1080 = sharp(fc_small)
        rows.append({'t': t, 'ssim': round(s, 4), 'psnr': p,
                     'baseline': sb, 'candidate': sc, 'candidate_at_1080': sc1080})
        shots.append((t, fb, fc))
        print(f'  t={t:5.1f}s  SSIM {s:.4f}  PSNR {p:.2f}dB  '
              f'lap 1080p {sb["laplacian_var"]:.0f} → 4K {sc["laplacian_var"]:.0f} / @1080 {sc1080["laplacian_var"]:.0f}')

    def avg(key, sub=None):
        vals = [r[key][sub] if sub else r[key] for r in rows]
        return round(float(np.mean(vals)), 2) if vals else None

    summary = {
        'label': label,
        'baseline': pb, 'candidate': pc,
        'frames_sampled': len(rows),
        'ssim_mean': avg('ssim'),
        'psnr_mean': avg('psnr'),
        'laplacian_baseline': avg('baseline', 'laplacian_var'),
        'laplacian_candidate_4k': avg('candidate', 'laplacian_var'),
        'laplacian_candidate_at_1080': avg('candidate_at_1080', 'laplacian_var'),
        'edge_baseline': avg('baseline', 'edge_acutance_top1pct'),
        'edge_candidate_4k': avg('candidate', 'edge_acutance_top1pct'),
        'bitrate_ratio': round(pc.get('bitrate_kbps', 0) / max(pb.get('bitrate_kbps', 1), 1), 2),
        'pixel_ratio': round((pc.get('width', 0) * pc.get('height', 0)) /
                             max(pb.get('width', 1) * pb.get('height', 1), 1), 2),
        'per_frame': rows,
    }
    (out_dir / 'metrics.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1))

    # 같은 지점 1:1 크롭 비교 이미지 (텍스트 영역 + 상품 영역)
    if shots:
        t, fb, fc = shots[len(shots) // 2]
        crop_w, crop_h = 540, 700
        x = fb.shape[1] // 2 - crop_w // 2
        y = min(int(fb.shape[0] * 0.60), fb.shape[0] - crop_h)
        a = fb[y:y + crop_h, x:x + crop_w]
        k = fc.shape[1] / fb.shape[1]
        b = cv2.resize(fc, (fb.shape[1], fb.shape[0]), interpolation=cv2.INTER_AREA)
        b = b[y:y + crop_h, x:x + crop_w]
        gap = np.full((crop_h, 12, 3), 255, np.uint8)
        grid = np.hstack([a, gap, b])
        for img, lab in ((a, 'v3 1080p'), (b, 'HQ 4K->1080p')):
            cv2.putText(grid, f'{lab} @{t}s', (10 if lab.startswith('v3') else crop_w + 22, 26),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 2)
        cv2.imwrite(str(out_dir / 'preview_compare.png'), grid)
        print(f'  preview -> {out_dir / "preview_compare.png"}')
    print(json.dumps({k: v for k, v in summary.items() if k != 'per_frame'}, ensure_ascii=False, indent=1))
    return summary


if __name__ == '__main__':
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4] if len(sys.argv) > 4 else '')
