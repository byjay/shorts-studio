/* =============================================================================
   DIRECTED SHORTS — Scene-by-Scene Director 가 만든 지시서를 그대로 그리는 4K 스테이지
   · 좌표계: 1080×1920 논리, 실제 캔버스는 SCALE 배(2160×3840)
   · 장면 하나 = photo 1컷 + 카메라 무브 + 강조 박스 + 자막/숫자/가격/리뷰 + 전환
   · 무작위 없음. renderFrame(t) 는 t초의 화면을 100% 결정적으로 다시 그린다.
   ========================================================================== */
'use strict';

const BASE_W = 1080, BASE_H = 1920;
const W = BASE_W, H = BASE_H;
const QS = new URLSearchParams(location.search);
const SCALE = (() => { const v = parseFloat(QS.get('s') || '1'); return (v && v > 0) ? v : 1; })();
const CV = document.getElementById('c');
CV.width = Math.round(BASE_W * SCALE); CV.height = Math.round(BASE_H * SCALE);
CV.style.width = BASE_W + 'px'; CV.style.height = BASE_H + 'px';
const ctx = CV.getContext('2d', { alpha: false });
ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = 'high';

/* --------------------------------- math ---------------------------------- */
const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const lerp = (a, b, t) => a + (b - a) * t;
const inv = (t, a, b) => clamp((t - a) / (b - a));
const easeOutCubic = t => 1 - Math.pow(1 - t, 3);
const easeInOutCubic = t => t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
const easeOutExpo = t => t >= 1 ? 1 : 1 - Math.pow(2, -10 * t);
const easeOutBack = (t, s = 1.6) => 1 + (s + 1) * Math.pow(t - 1, 3) + s * Math.pow(t - 1, 2);
function spring(t, { freq = 2.6, damp = 7.5 } = {}) {
  if (t <= 0) return 0; if (t >= 1) return 1;
  return 1 - Math.exp(-damp * t) * Math.cos(freq * Math.PI * 2 * t);
}
function mulberry(seed) { let a = seed >>> 0; return function () { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
const KR = n => Number(n).toLocaleString('en-US');

/* -------------------------------- drawing -------------------------------- */
function rr(c, x, y, w, h, r) { const rad = Math.min(r, w / 2, h / 2); c.beginPath(); c.moveTo(x + rad, y); c.arcTo(x + w, y, x + w, y + h, rad); c.arcTo(x + w, y + h, x, y + h, rad); c.arcTo(x, y + h, x, y, rad); c.arcTo(x, y, x + w, y, rad); c.closePath(); }
function text(c, str, x, y, o = {}) {
  const size = o.size || 60, weight = o.weight || 900;
  c.save();
  c.font = `${weight} ${size}px KR`;
  c.textAlign = o.align || 'center'; c.textBaseline = o.baseline || 'middle';
  if (o.alpha !== undefined) c.globalAlpha *= o.alpha;
  if (o.glow) { c.shadowColor = o.glow; c.shadowBlur = o.glowBlur || 40; c.shadowOffsetY = 0; }
  if (o.stroke) { c.lineWidth = o.strokeW || Math.max(3, size * .085); c.lineJoin = 'round'; c.miterLimit = 2; c.strokeStyle = o.stroke; c.strokeText(str, x, y); }
  if (o.grad) { const g = c.createLinearGradient(0, y - size * .6, 0, y + size * .6); o.grad.forEach(([p, col]) => g.addColorStop(p, col)); c.fillStyle = g; }
  else c.fillStyle = o.color || '#fff';
  c.fillText(str, x, y);
  c.restore();
}
function measure(c, str, size, weight = 900) { c.save(); c.font = `${weight} ${size}px KR`; const w = c.measureText(str).width; c.restore(); return w; }

/* --------------------------------- assets -------------------------------- */
const IMG = {}, BG = {};
let SHOW = null, SCENES = [], TH = null, TOTAL = 0;
const KR_THEME = { bg1: '#05070d', bg2: '#0b1020', ac: '#3B82F6', ac2: '#67E8F9', ink: '#ffffff' };

window.__ready = (async () => {
  for (const [url, weight] of [['fonts/NotoSansKR-400.ttf', '400'], ['fonts/NotoSansKR-700.ttf', '700'], ['fonts/NotoSansKR-900.ttf', '900']]) {
    const f = new FontFace('KR', `url(${url})`, { weight });
    await f.load(); document.fonts.add(f);
  }
  await document.fonts.ready;
  const list = await (await fetch('assets.json?' + Date.now())).json();
  await Promise.all(Object.entries(list.photos || {}).map(([k, src]) => new Promise(res => {
    const im = new Image(); im.onload = () => { IMG[k] = im; res(); }; im.onerror = () => { console.warn('img fail', k); res(); }; im.src = src;
  })));
  await Promise.all(Object.entries(list.bg || {}).map(([k, src]) => new Promise(res => {
    const im = new Image(); im.onload = () => { BG[k] = im; res(); }; im.onerror = () => res(); im.src = src;
  })));
  return true;
})();

window.initShow = function (show) {
  SHOW = show; SCENES = show.scenes; TOTAL = show.cfg.total;
  const t = show.theme || {};
  TH = { bg1: t.bg1 || KR_THEME.bg1, bg2: t.bg2 || KR_THEME.bg2, ac: t.accent || KR_THEME.ac, ac2: t.accent2 || KR_THEME.ac2, ink: '#fff' };
  window.renderFrame = renderFrame;
  return true;
};

/* -------------------------------- helpers -------------------------------- */
function hexA(hex, a) {
  const h = hex.replace('#', '');
  const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${a})`;
}

function drawBackground(c, t, scene) {
  const g = c.createLinearGradient(0, 0, W * .4, H);
  g.addColorStop(0, TH.bg1); g.addColorStop(.6, TH.bg2); g.addColorStop(1, TH.bg1);
  c.fillStyle = g; c.fillRect(0, 0, W, H);
  const bgi = scene && BG[scene.photo];
  if (bgi) {
    c.save();
    c.globalAlpha = .34;
    const s = Math.max(W / bgi.width, H / bgi.height) * 1.16;
    const dx = (W - bgi.width * s) / 2 + Math.sin(t * .25) * 18;
    const dy = (H - bgi.height * s) / 2 + Math.cos(t * .21) * 14;
    c.drawImage(bgi, dx, dy, bgi.width * s, bgi.height * s);
    c.restore();
    const vg = c.createLinearGradient(0, 0, 0, H);
    vg.addColorStop(0, 'rgba(3,6,14,.86)'); vg.addColorStop(.45, 'rgba(3,6,14,.55)'); vg.addColorStop(1, 'rgba(3,6,14,.93)');
    c.fillStyle = vg; c.fillRect(0, 0, W, H);
  }
  // 상단 광원
  const rg = c.createRadialGradient(W * .5, H * .18, 0, W * .5, H * .18, H * .55);
  rg.addColorStop(0, hexA(TH.ac, .18)); rg.addColorStop(1, hexA(TH.ac, 0));
  c.fillStyle = rg; c.fillRect(0, 0, W, H);
}

/* 카메라: from [x,y,z] → to [x,y,z] (0~1 정규 좌표, z=배율) */
function camAt(cam, p) {
  const f = cam.from, t = cam.to, k = p;
  return [lerp(f[0], t[0], k), lerp(f[1], t[1], k), lerp(f[2], t[2], k)];
}

function drawPhotoInRect(c, im, x, y, w, h, cam, p, radius) {
  const [cx, cy, z] = camAt(cam, p);
  const sw = 1 / z, sh = 1 / z;
  const sx = clamp(cx - sw / 2, 0, 1 - sw) * im.width;
  const sy = clamp(cy - sh / 2, 0, 1 - sh) * im.height;
  c.save();
  rr(c, x, y, w, h, radius); c.clip();
  c.drawImage(im, sx, sy, sw * im.width, sh * im.height, x, y, w, h);
  // 가장자리 비네팅
  const gg = c.createLinearGradient(x, y + h * .55, x, y + h);
  gg.addColorStop(0, 'rgba(0,0,0,0)'); gg.addColorStop(1, 'rgba(0,0,0,.20)');
  c.fillStyle = gg; c.fillRect(x, y, w, h);
  c.restore();
}

function drawPhotoFull(c, im, cam, p) {
  const [cx, cy, z] = camAt(cam, p);
  const scale = Math.max(W / im.width, H / im.height) * z;
  const dw = im.width * scale, dh = im.height * scale;
  const dx = (W - dw) * clamp(cx, 0, 1);
  const dy = (H - dh) * clamp(cy, 0, 1);
  c.drawImage(im, dx, dy, dw, dh);
}

/* 강조 박스 — 사진 사각형 기준 상대 좌표 */
function drawEmphasis(c, boxes, x, y, w, h, p, t) {
  if (!boxes || !boxes.length) return;
  const a = easeOutCubic(inv(p, .06, .34));
  if (a <= 0) return;
  boxes.forEach((b, i) => {
    const bx = x + b.x * w, by = y + b.y * h, bw = b.w * w, bh = b.h * h;
    const grow = lerp(.86, 1, easeOutBack(clamp(a * 1.25)));
    const ww = bw * grow, hh = bh * grow;
    c.save();
    c.globalAlpha *= a;
    c.translate(bx + bw / 2, by + bh / 2); c.scale(1, 1);
    const pulse = .55 + .45 * Math.sin(t * 5.2 + i);
    c.strokeStyle = `rgba(255,214,10,${.55 + .35 * pulse})`;
    c.lineWidth = 7; c.setLineDash([26, 14]); c.lineDashOffset = -t * 70;
    rr(c, -ww / 2, -hh / 2, ww, hh, 18); c.stroke();
    c.setLineDash([]);
    if (b.label) {
      const fs = 34, tw = measure(c, b.label, fs, 900) + 34;
      c.fillStyle = 'rgba(255,214,10,.96)';
      rr(c, -ww / 2, -hh / 2 - 52, tw, 46, 12); c.fill();
      text(c, b.label, -ww / 2 + tw / 2, -hh / 2 - 29, { size: fs, weight: 900, color: '#101010' });
    }
    c.restore();
  });
}

function drawHeadline(c, lines, y0, p, opts = {}) {
  const size = opts.size || 92;
  lines.forEach((ln, i) => {
    const k = spring(clamp((p - .04 - i * .07) / .42));
    if (k <= 0) return;
    c.save(); c.globalAlpha *= clamp(k * 1.2);
    const y = y0 + i * size * 1.16 + (1 - k) * 26;
    text(c, ln, W / 2, y, {
      size, weight: 900, color: '#fff',
      stroke: 'rgba(0,0,0,.82)', strokeW: Math.max(4, size * .09),
      glow: hexA(TH.ac, .35), glowBlur: 46,
    });
    c.restore();
  });
}

/* -------------------------------- scenes ---------------------------------- */
function sceneLayout(s) {
  if (s.type === 'review') return 'split';
  if (s.type === 'photo_punch') return 'full';
  return 'hero';
}

function drawSceneBody(c, t, s, p, dur) {
  const im = IMG[s.photo];
  const layout = sceneLayout(s);
  const enter = easeOutExpo(inv(p * dur, 0, .42));

  if (layout === 'full') {
    if (im) drawPhotoFull(c, im, s.camera, p);
    const g = c.createLinearGradient(0, 0, 0, H);
    g.addColorStop(0, 'rgba(0,0,0,.72)'); g.addColorStop(.35, 'rgba(0,0,0,.10)');
    g.addColorStop(.62, 'rgba(0,0,0,.12)'); g.addColorStop(1, 'rgba(0,0,0,.85)');
    c.fillStyle = g; c.fillRect(0, 0, W, H);
    if (s.emphasis) drawEmphasis(c, s.emphasis, 0, 0, W, H, p, t);
    drawHeadline(c, s.headline, 1436, p, { size: 86 });
    if (s.sub) text(c, s.sub, W / 2, 1608, { size: 40, weight: 700, color: 'rgba(255,255,255,.86)', stroke: 'rgba(0,0,0,.6)', strokeW: 6 });
    return;
  }

  // hero / split: 사진 카드
  const phW = layout === 'split' ? 620 : 980;
  const phH = phW;
  const phX = (W - phW) / 2;
  const phY = layout === 'split' ? 600 : 620;
  if (im) {
    c.save();
    c.globalAlpha *= clamp(enter * 1.8);
    c.shadowColor = 'rgba(0,0,0,.72)'; c.shadowBlur = 70; c.shadowOffsetY = 26;
    c.fillStyle = '#0a0f1c';
    rr(c, phX, phY, phW, phH, 34); c.fill();
    c.shadowColor = 'transparent'; c.shadowBlur = 0; c.shadowOffsetY = 0;
    drawPhotoInRect(c, im, phX, phY, phW, phH, s.camera, p, 34);
    c.strokeStyle = 'rgba(255,255,255,.16)'; c.lineWidth = 3;
    rr(c, phX, phY, phW, phH, 34); c.stroke();
    c.restore();
    if (s.emphasis) drawEmphasis(c, s.emphasis, phX, phY, phW, phH, p, t);
  }

  if (s.kicker) {
    const k = spring(clamp(p / .3));
    c.save(); c.globalAlpha *= k;
    const fs = 38, tw = measure(c, s.kicker, fs, 900) + 56;
    const kg = c.createLinearGradient(0, 296, 0, 358);
    kg.addColorStop(0, 'rgba(255,255,255,.16)'); kg.addColorStop(1, 'rgba(255,255,255,.06)');
    c.fillStyle = kg; rr(c, W / 2 - tw / 2, 296, tw, 62, 31); c.fill();
    c.strokeStyle = 'rgba(255,255,255,.24)'; c.lineWidth = 2; c.stroke();
    text(c, s.kicker, W / 2, 328, { size: fs, weight: 900, color: '#fff' });
    c.restore();
  }
  drawHeadline(c, s.headline, layout === 'split' ? 392 : 430, p, { size: layout === 'split' ? 72 : 96 });

  // 리뷰 패널
  if (layout === 'split') drawReviewPanel(c, s.review, p, phY + phH + 26);
  // 숫자 팝업 — split(리뷰)에서는 패널이 숫자를 이미 보여주므로 그리지 않는다
  if (s.stat && layout !== 'split' && !s.price) drawStat(c, s.stat, p, 1700);
  // 가격 바
  if (s.price) drawPrice(c, s.price, p, layout === 'split' ? 1712 : 1742);

  // 하단 구매경로
  const pm = SHOW.product_meta || {};
  if (s.type === 'cta') {
    const k = spring(clamp((p - .12) / .35));
    c.save(); c.globalAlpha *= k;
    text(c, `프로필 링크 ${pm.linkNo || 1}번`, W / 2, 1770 + (1 - k) * 24, { size: 52, weight: 900, color: '#0b1020' });
    c.restore();
    const bw = 560, bx = W / 2 - bw / 2, by = 1726;
    c.save(); c.globalAlpha *= k;
    const bg = c.createLinearGradient(bx, by, bx, by + 90);
    bg.addColorStop(0, '#FFE066'); bg.addColorStop(1, '#FFC400');
    c.fillStyle = bg; rr(c, bx, by, bw, 92, 46); c.fill();
    c.restore();
    text(c, `프로필 링크 ${pm.linkNo || 1}번`, W / 2, 1772, { size: 50, weight: 900, color: '#0b1020', alpha: k });
  }
}

function drawReviewPanel(c, r, p, y) {
  if (!r) return;
  const k = spring(clamp((p - .1) / .4));
  if (k <= 0) return;
  const w = 980, x = (W - w) / 2, h = 380;
  c.save();
  c.globalAlpha *= clamp(k * 1.2);
  c.translate(0, (1 - k) * 40);
  const g = c.createLinearGradient(x, y, x, y + h);
  g.addColorStop(0, 'rgba(16,22,38,.94)'); g.addColorStop(1, 'rgba(8,12,22,.97)');
  c.fillStyle = g; rr(c, x, y, w, h, 28); c.fill();
  c.strokeStyle = 'rgba(255,255,255,.14)'; c.lineWidth = 2; c.stroke();
  text(c, `구매평 ${r.count}개`, x + 40, y + 54, { size: 38, weight: 700, color: 'rgba(255,255,255,.72)', align: 'left' });
  text(c, `최고 평가 ${r.topPct}`, x + 40, y + 120, { size: 64, weight: 900, color: '#fff', align: 'left' });
  const aspects = r.aspects || [];
  aspects.slice(0, 3).forEach((a, i) => {
    const by = y + 186 + i * 66;
    const [name, val] = a;
    text(c, name, x + 40, by, { size: 34, weight: 700, color: 'rgba(255,255,255,.8)', align: 'left' });
    const barX = x + 210, barW = 560;
    c.fillStyle = 'rgba(255,255,255,.12)'; rr(c, barX, by - 12, barW, 24, 12); c.fill();
    const fill = barW * clamp((val * spring(clamp((p - .18 - i * .06) / .5))) / 100);
    const gg = c.createLinearGradient(barX, 0, barX + barW, 0);
    gg.addColorStop(0, TH.ac); gg.addColorStop(1, TH.ac2);
    c.fillStyle = gg; rr(c, barX, by - 12, Math.max(4, fill), 24, 12); c.fill();
    text(c, `${val}%`, x + w - 44, by, { size: 32, weight: 900, color: TH.ac2, align: 'right' });
  });
  if (r.cons) {
    let line = `단점: ${r.cons}`;
    const avail = w - 80;
    while (line.length > 4 && measure(c, line, 26, 400) > avail) line = line.slice(0, -2) + '…';
    text(c, line, x + 40, y + h - 30, { size: 26, weight: 400, color: 'rgba(255,255,255,.55)', align: 'left' });
  }
  c.restore();
}

function drawStat(c, st, p, y) {
  const k = spring(clamp((p - .06) / .42));
  if (k <= 0) return;
  const to = st.to, from = st.from === undefined ? Math.max(0, to * .18) : st.from;
  const v = Math.round(lerp(from, to, easeOutCubic(clamp((p - .06) / .7))));
  const suffix = st.suffix || '';
  c.save(); c.globalAlpha *= clamp(k * 1.15);
  text(c, `${KR(v)}${suffix}`, W / 2, y, {
    size: st.size || 190, weight: 900, grad: [[0, '#ffffff'], [1, TH.ac2]],
    stroke: 'rgba(0,0,0,.75)', strokeW: 12, glow: hexA(TH.ac, .5), glowBlur: 60,
  });
  if (st.label) text(c, st.label, W / 2, y + 120, { size: 38, weight: 700, color: 'rgba(255,255,255,.82)' });
  c.restore();
}

function drawPrice(c, pr, p, y) {
  const k = spring(clamp((p - .04) / .38));
  if (k <= 0) return;
  c.save(); c.globalAlpha *= clamp(k * 1.2);
  c.translate(0, (1 - k) * 26);
  const sale = `${KR(pr.sale)}원`;
  const sw = measure(c, sale, 106, 900);
  let badgeW = 0;
  if (pr.discount) badgeW = measure(c, `${pr.discount}%`, 38, 900) + 34 + 14;
  const groupW = sw + badgeW;
  const sx = W / 2 - groupW / 2;          // 그룹 왼쪽
  if (pr.origin) {
    const o = `${KR(pr.origin)}원`;
    const ow = measure(c, o, 36, 700);
    text(c, o, W / 2, y - 78, { size: 36, weight: 700, color: 'rgba(255,255,255,.5)' });
    c.strokeStyle = 'rgba(255,255,255,.5)'; c.lineWidth = 3;
    c.beginPath(); c.moveTo(W / 2 - ow / 2, y - 78); c.lineTo(W / 2 + ow / 2, y - 78); c.stroke();
  }
  text(c, sale, sx + sw / 2, y, { size: 106, weight: 900, color: '#fff', glow: hexA(TH.ac2, .45), glowBlur: 40 });
  if (pr.discount) {
    const badge = `${pr.discount}%`;
    const bw = measure(c, badge, 38, 900) + 34, bh = 54;
    const bx = sx + sw + 14, by = y - 26;
    c.fillStyle = '#FF4D2E'; rr(c, bx, by, bw, bh, 15); c.fill();
    text(c, badge, bx + bw / 2, by + bh / 2 + 1, { size: 38, weight: 900, color: '#fff' });
  }
  c.restore();
}

/* -------------------------------- chrome ---------------------------------- */
function drawChrome(c, t, s) {
  const pm = SHOW.product_meta || {};
  const p = easeOutCubic(inv(t, .05, .5));
  if (p > 0) {
    const label1 = `프로필 링크 ${pm.linkNo || 1}번`;
    const label2 = (pm.badgeName || pm.name || '').slice(0, 18);
    c.save(); c.globalAlpha *= p;
    const f1 = 34, f2 = 28;
    const w1 = label1 ? measure(c, label1, f1, 900) : 0;
    const w2 = label2 ? measure(c, label2, f2, 700) : 0;
    const pad = 30, gap = 18, icon = 58;
    const bw = pad + icon + gap + w1 + (label2 ? 22 + w2 : 0) + pad;
    const bh = 82, bx = W / 2 - bw / 2, by = 64 + (1 - p) * -30;
    const g = c.createLinearGradient(bx, by, bx, by + bh);
    g.addColorStop(0, 'rgba(18,20,28,.84)'); g.addColorStop(1, 'rgba(8,10,16,.92)');
    c.fillStyle = g; rr(c, bx, by, bw, bh, bh / 2); c.fill();
    c.strokeStyle = 'rgba(255,255,255,.18)'; c.lineWidth = 2; c.stroke();
    const cx = bx + pad + icon / 2, cy = by + bh / 2;
    c.fillStyle = hexA(TH.ac2, .22); c.beginPath(); c.arc(cx, cy, icon / 2, 0, 7); c.fill();
    c.fillStyle = '#fff'; c.beginPath(); c.arc(cx, cy - 6, 15, 0, 7); c.fill();
    c.beginPath(); c.arc(cx, cy + 12, 20, Math.PI, 0); c.fill();
    text(c, label1, bx + pad + icon + gap, cy, { size: f1, weight: 900, color: '#fff', align: 'left' });
    if (label2) text(c, label2, bx + pad + icon + gap + w1 + 22, cy + 1, { size: f2, weight: 700, color: 'rgba(255,255,255,.72)', align: 'left' });
    c.restore();
  }
  const pr = clamp(t / TOTAL);
  c.fillStyle = 'rgba(255,255,255,.12)'; c.fillRect(0, 0, W, 5);
  const g2 = c.createLinearGradient(0, 0, W * pr, 0);
  g2.addColorStop(0, TH.ac); g2.addColorStop(1, TH.ac2);
  c.fillStyle = g2; c.fillRect(0, 0, W * pr, 5);
}

/* ------------------------------ transitions ------------------------------- */
function drawTransition(c, s, local, dur) {
  const d = Math.min(.34, dur * .22);
  const p = clamp(local / d);
  if (p >= 1) return;
  const e = easeInOutCubic(p);
  switch (s.transition) {
    case 'whip_left':
      c.fillStyle = 'rgba(0,0,0,.55)'; c.fillRect(0, 0, W * (1 - e) * .6, H); break;
    case 'whip_up': c.fillStyle = 'rgba(0,0,0,.5)'; c.fillRect(0, H - (1 - e) * H * .5, W, (1 - e) * H * .5); break;
    case 'zoom_punch':
      c.save(); c.globalAlpha = (1 - e) * .5; c.fillStyle = '#000';
      c.fillRect(0, 0, W, H); c.restore(); break;
    case 'dissolve':
      c.save(); c.globalAlpha = (1 - e); c.fillStyle = '#04060c'; c.fillRect(0, 0, W, H); c.restore(); break;
    default: break;
  }
}

/* ------------------------------- frame loop -------------------------------- */
function renderFrame(t) {
  const c = ctx;
  c.setTransform(SCALE, 0, 0, SCALE, 0, 0);
  c.globalAlpha = 1;
  let si = 0;
  for (let i = 0; i < SCENES.length; i++) if (t >= SCENES[i].t0 - .0001) si = i;
  const s = SCENES[si];
  const dur = Math.max(.001, s.t1 - s.t0);
  const local = clamp(t - s.t0, 0, dur);
  const p = clamp(local / dur);

  drawBackground(c, t, s);
  c.save();
  if (s.transition === 'whip_left') c.translate((1 - easeOutExpo(clamp(local / .3))) * W * .12, 0);
  drawSceneBody(c, t, s, p, dur);
  c.restore();
  drawTransition(c, s, local, dur);
  drawChrome(c, t, s);

  // 비네트 + 그레인
  const vg = c.createRadialGradient(W / 2, H * .46, H * .30, W / 2, H * .46, H * .80);
  vg.addColorStop(0, 'rgba(0,0,0,0)'); vg.addColorStop(1, 'rgba(0,0,0,.5)');
  c.fillStyle = vg; c.fillRect(0, 0, W, H);
  c.save();
  c.globalAlpha = .035; c.globalCompositeOperation = 'overlay';
  const r = mulberry(Math.floor(t * 60) + 7);
  c.drawImage(NOISE, -r() * 200, -r() * 200, W + 260, H + 260);
  c.restore();
}

const NOISE = (() => {
  const n = document.createElement('canvas'); n.width = n.height = 220;
  const g = n.getContext('2d'); const rnd = mulberry(11);
  const id = g.createImageData(220, 220);
  for (let i = 0; i < id.data.length; i += 4) {
    const v = 128 + (rnd() - .5) * 190;
    id.data[i] = id.data[i + 1] = id.data[i + 2] = v; id.data[i + 3] = 255;
  }
  g.putImageData(id, 0, 0); return n;
})();

window.__canvasSize = () => [CV.width, CV.height];
