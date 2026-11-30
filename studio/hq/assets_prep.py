"""HQ 자산 준비 — 원본 1000px를 '진짜' 고해상도로 만든다.

핵심 사실(2026-11-30 실측):
  쿠팡 CDN의 `.../2000x2000ex/...` 는 원본을 서버에서 확대한 값이다.
  1000px 원본을 2000px로 다시 받아 1000px로 되돌려 보면 Laplacian 분산이
  1178 → 596 으로 **절반**이 된다(디테일이 늘지 않고 오히려 뭉갠다).
  그래서 큰 사이즈를 받는 대신, 1000px 원본을 Lanczos4로 확대하고
  언샤프 마스크로 리샘플 손실만 되돌린다. (텍스트·로고 왜곡 없음)

산출물: assets/products/*.png (2160px, 무손실)
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent
V3 = Path(os.environ.get('SHORTS_V3', ROOT.parent / 'shorts_v3'))
SRC = V3 / 'assets'
DST = ROOT / 'assets' / 'products'   # stage()가 show별 폴더로 바꿔 잡는다

TARGET = 2160  # 4K 스테이지에서 상품 이미지가 차지하는 최대 픽셀(2160x3840의 폭)


def upscale(im: Image.Image, target: int = TARGET) -> Image.Image:
    """Lanczos4 확대 + 리샘플 손실 복원(언샤프). 텍스트/로고를 왜곡하지 않는 선에서만."""
    w, h = im.size
    if max(w, h) >= target:
        return im
    k = target / max(w, h)
    big = im.resize((round(w * k), round(h * k)), Image.LANCZOS)
    # 리샘플로 부드러워진 에지를 되돌린다. 과하면 halo가 생기므로 80%/r1.2로 제한.
    return big.filter(ImageFilter.UnsharpMask(radius=1.2, percent=80, threshold=2))


def prep_product(show: dict) -> Path:
    name = show['product']['image']
    src = SRC / 'products' / name
    cut = SRC / 'products' / (Path(name).stem + '_cut.png')
    # 카드형(흰 배경 패키지컷)은 원본 그대로. 누끼(_cut)는 배경 제거본이 있는 비카드 상품에만.
    # (클린드롭 _cut 자산은 알파 대신 검정이 20% 남아 있어 카드에 쓰면 검정 쐐기가 생긴다 — 실측)
    base = src if show['product'].get('card') else (cut if cut.exists() else src)
    im = Image.open(base).convert('RGBA')
    if show['product'].get('card'):
        side = max(im.size)
        sq = Image.new('RGBA', (side, side), (0, 0, 0, 0))
        sq.paste(im.resize((side, side), Image.LANCZOS), (0, 0))
        from PIL import ImageDraw
        mask = Image.new('L', (side, side), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, side - 1, side - 1], radius=int(side * 0.055), fill=255)
        sq.putalpha(mask)
        im = sq
    im = upscale(im)
    out = DST / 'product.png'
    im.save(out)  # PNG 무손실 — JPEG 재압축 아티팩트 없음
    return out


def prep_gallery(show: dict) -> list[str]:
    keys = []
    gdir = SRC / 'gallery' / show['id']
    for n, idx in enumerate(show.get('gallery', []), start=1):
        src = gdir / f'{idx:02d}.jpg'
        if not src.exists():
            continue
        im = upscale(Image.open(src).convert('RGB'))
        key = f'g{n:02d}'
        im.save(DST / f'{key}.png', optimize=True)
        keys.append(key)
    show['galleryKeys'] = keys
    for b in show['beats']:
        if b['type'] == 'gallery':
            b['data']['keys'] = keys
            b['data']['captions'] = show.get('galleryCaptions', [])[:len(keys)]
    return keys


def stage(show: dict) -> dict:
    global DST
    DST = ROOT / 'assets' / show['id']
    DST.mkdir(parents=True, exist_ok=True)
    # 엔진이 보는 img 경로를 이 편의 자산 폴더로 돌린다(편끼리 자산이 섞이지 않게)
    link = ROOT / 'engine' / 'img'
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(DST)
    prep_product(show)
    prep_gallery(show)
    assets = {'product': 'img/product.png'}
    for k in show.get('galleryKeys', []):
        assets[k] = f'img/{k}.png'
    (ROOT / 'engine' / 'assets.json').write_text(json.dumps(assets))
    return assets


if __name__ == '__main__':
    from shows import SHOWS
    for sid, s in SHOWS.items():
        print(sid, stage(json.loads(json.dumps(s))))
