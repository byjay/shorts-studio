/* ==========================================================================
   v3 SHOPPING SHORTS — 1080x1920 @60fps Canvas motion-graphics engine
   Deterministic: renderFrame(t) fully redraws the frame for time t (seconds).
   ========================================================================== */
'use strict';

const BASE_W = 1080, BASE_H = 1920;
const W = BASE_W, H = BASE_H;                     // 논리 좌표계(모든 장면 좌표는 1080x1920 기준)
const QS = new URLSearchParams(location.search);
const SCALE = (() => { const v = parseFloat(QS.get('s') || '1'); return (v && v > 0) ? v : 1; })();
const CV = document.getElementById('c');
CV.width = Math.round(BASE_W * SCALE);
CV.height = Math.round(BASE_H * SCALE);
CV.style.width = BASE_W + 'px';
CV.style.height = BASE_H + 'px';
const ctx = CV.getContext('2d', { alpha: false });
ctx.imageSmoothingEnabled = true;
ctx.imageSmoothingQuality = 'high';
window.__scale = SCALE;

/* ----------------------------- math helpers ----------------------------- */
const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const lerp = (a, b, t) => a + (b - a) * t;
const inv = (t, a, b) => clamp((t - a) / (b - a));
const easeOutCubic = t => 1 - Math.pow(1 - t, 3);
const easeOutQuart = t => 1 - Math.pow(1 - t, 4);
const easeInOutCubic = t => t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
const easeOutBack = (t, s = 1.7) => 1 + (s + 1) * Math.pow(t - 1, 3) + s * Math.pow(t - 1, 2);
const easeOutExpo = t => t >= 1 ? 1 : 1 - Math.pow(2, -10 * t);
function spring(t, { freq = 3.2, damp = 7.0 } = {}) {
  if (t <= 0) return 0;
  if (t >= 1) return 1;
  return 1 - Math.exp(-damp * t) * Math.cos(freq * Math.PI * 2 * t);
}
function mulberry(seed) {
  let a = seed >>> 0;
  return function () {
    a |= 0; a = a + 0x6D2B79F5 | 0;
    let t = Math.imul(a ^ a >>> 15, 1 | a);
    t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
    return ((t ^ t >>> 14) >>> 0) / 4294967296;
  };
}
const KR = n => n.toLocaleString('en-US');

/* ------------------------------ draw helpers ---------------------------- */
function rr(c, x, y, w, h, r) {
  const rad = Math.min(r, w / 2, h / 2);
  c.beginPath();
  c.moveTo(x + rad, y);
  c.arcTo(x + w, y, x + w, y + h, rad);
  c.arcTo(x + w, y + h, x, y + h, rad);
  c.arcTo(x, y + h, x, y, rad);
  c.arcTo(x, y, x + w, y, rad);
  c.closePath();
}
function shadow(c, on, color = 'rgba(0,0,0,.55)', blur = 40, oy = 18) {
  if (!on) { c.shadowColor = 'transparent'; c.shadowBlur = 0; c.shadowOffsetY = 0; return; }
  c.shadowColor = color; c.shadowBlur = blur; c.shadowOffsetY = oy;
}
function text(c, str, x, y, o = {}) {
  const size = o.size || 60, weight = o.weight || 900, fam = 'KR';
  c.save();
  c.font = `${weight} ${size}px ${fam}`;
  c.textAlign = o.align || 'center';
  c.textBaseline = o.baseline || 'middle';
  if (o.ls !== undefined && 'letterSpacing' in c) c.letterSpacing = o.ls + 'px';
  if (o.alpha !== undefined) c.globalAlpha *= o.alpha;
  if (o.glow) { c.shadowColor = o.glow; c.shadowBlur = o.glowBlur || 40; c.shadowOffsetY = 0; }
  if (o.stroke) {
    c.lineWidth = o.strokeW || Math.max(2, size * .075);
    c.lineJoin = 'round'; c.miterLimit = 2;
    c.strokeStyle = o.stroke;
    c.strokeText(str, x, y);
  }
  if (o.grad) {
    const g = c.createLinearGradient(0, y - size * .6, 0, y + size * .6);
    o.grad.forEach(([p, col]) => g.addColorStop(p, col));
    c.fillStyle = g;
  } else c.fillStyle = o.color || '#fff';
  c.fillText(str, x, y);
  c.restore();
}
function measure(c, str, size, weight = 900, mono = false) {
  c.save();
  c.font = `${weight} ${size}px KR`;
  const w = c.measureText(str).width;
  c.restore();
  return w;
}
function bagIcon(c, x, y, s, color = '#fff') {
  // shopping bag: arc handle first, body drawn over its lower half
  c.save();
  c.strokeStyle = color; c.fillStyle = color;
  c.lineWidth = s * 0.135; c.lineCap = 'round';
  const bw = s * 0.84, bh = s * 0.56;
  const top = y - bh / 2 + s * 0.18;
  c.beginPath(); c.arc(x, top + s * .02, s * 0.215, Math.PI, 0); c.stroke();
  c.lineWidth = 0; c.beginPath();
  rr(c, x - bw / 2, top, bw, bh, s * 0.13); c.fill();
  c.restore();
}
function checkIcon(c, x, y, s, color = '#fff', w = 0.16) {
  c.save();
  c.strokeStyle = color; c.lineWidth = s * w; c.lineCap = 'round'; c.lineJoin = 'round';
  c.beginPath(); c.moveTo(x - s * .38, y + s * .02); c.lineTo(x - s * .10, y + s * .30); c.lineTo(x + s * .40, y - s * .30); c.stroke();
  c.restore();
}
function sparkle(c, x, y, s, color, alpha = 1) {
  c.save(); c.globalAlpha *= alpha; c.fillStyle = color;
  c.beginPath();
  c.moveTo(x, y - s); c.quadraticCurveTo(x + s * .18, y - s * .18, x + s, y);
  c.quadraticCurveTo(x + s * .18, y + s * .18, x, y + s);
  c.quadraticCurveTo(x - s * .18, y + s * .18, x - s, y);
  c.quadraticCurveTo(x - s * .18, y - s * .18, x, y - s);
  c.fill(); c.restore();
}
function arrowDown(c, x, y, s, color) {
  c.save(); c.strokeStyle = color; c.lineWidth = s * .16; c.lineCap = 'round'; c.lineJoin = 'round';
  c.beginPath(); c.moveTo(x, y - s * .55); c.lineTo(x, y + s * .45);
  c.moveTo(x - s * .38, y + s * .05); c.lineTo(x, y + s * .45); c.lineTo(x + s * .38, y + s * .05);
  c.stroke(); c.restore();
}
function arrowUpRight(c, x, y, s, color) {
  c.save(); c.strokeStyle = color; c.lineWidth = s * .16; c.lineCap = 'round'; c.lineJoin = 'round';
  c.beginPath(); c.moveTo(x - s * .45, y + s * .45); c.lineTo(x + s * .38, y - s * .38);
  c.moveTo(x - s * .05, y - s * .40); c.lineTo(x + s * .40, y - s * .40); c.lineTo(x + s * .40, y + s * .05);
  c.stroke(); c.restore();
}
/* mask wipe used for kinetic type: reveals text from bottom */
function typeKinetic(c, str, x, y, size, color, prog, o = {}) {
  const w = measure(c, str, size, o.weight || 900);
  const cut = size * 0.86;
  c.save();
  c.beginPath(); c.rect(x - w / 2 - 20, y - cut * .72, w + 40, cut * (.04 + prog * 1.38)); c.clip();
  text(c, str, x, y - (1 - easeOutCubic(prog)) * size * 0.75, { size, color, grad: o.grad, stroke: o.stroke, strokeW: o.strokeW, glow: o.glow });
  c.restore();
  return w;
}

/* ------------------------------- textures ------------------------------- */
const NOISE = (() => {
  const n = document.createElement('canvas'); n.width = n.height = 220;
  const g = n.getContext('2d'); const rnd = mulberry(7);
  const id = g.createImageData(220, 220);
  for (let i = 0; i < id.data.length; i += 4) {
    const v = 128 + (rnd() - .5) * 190;
    id.data[i] = id.data[i + 1] = id.data[i + 2] = v; id.data[i + 3] = 255;
  }
  g.putImageData(id, 0, 0);
  return n;
})();

/* --------------------------------- assets -------------------------------- */
const IMG = {};
const ASSETS = {};
window.__ready = (async () => {
  const fams = [['KR', ['fonts/NotoSansKR-400.ttf', '400'], ['fonts/NotoSansKR-700.ttf', '700'], ['fonts/NotoSansKR-900.ttf', '900']]];
  for (const [name, ...faces] of fams) {
    for (const [url, weight] of faces) {
      const f = new FontFace(name, `url(${url})`, { weight });
      await f.load(); document.fonts.add(f);
    }
  }
  await document.fonts.ready;
  const list = await (await fetch('assets.json')).json();
  Object.assign(ASSETS, list);
  await Promise.all(Object.entries(list).map(([k, src]) => new Promise(res => {
    const im = new Image();
    im.onload = () => { IMG[k] = im; res(); };
    im.onerror = () => { console.warn('img fail', k); res(); };
    im.src = src;
  })));
  return true;
})();

/* ------------------------------- theme ---------------------------------- */
let SHOW = null, TH = null, BEATS = [], CFG = null;

function themeOf(s) {
  const t = s.theme;
  return {
    bg1: t.bg1, bg2: t.bg3 || t.bg2, bg3: t.bg2,
    ac: t.accent, ac2: t.accent2, ac3: t.accent3 || t.accent2,
    ink: '#ffffff',
  };
}

/* ------------------------------ background ------------------------------ */
function drawBackground(c, t) {
  const th = TH;
  const g = c.createLinearGradient(0, 0, W * .35, H);
  g.addColorStop(0, th.bg1); g.addColorStop(.55, th.bg2); g.addColorStop(1, th.bg1);
  c.fillStyle = g; c.fillRect(0, 0, W, H);

  // aurora blobs (additive)
  c.save(); c.globalCompositeOperation = 'lighter';
  const blobs = [
    { x: W * (.28 + .10 * Math.sin(t * .33)), y: H * (.20 + .05 * Math.cos(t * .27)), r: 760, col: th.ac, a: .30 },
    { x: W * (.78 + .08 * Math.cos(t * .24)), y: H * (.34 + .06 * Math.sin(t * .31)), r: 700, col: th.ac2, a: .22 },
    { x: W * (.50 + .12 * Math.sin(t * .19 + 1.7)), y: H * (.78 + .04 * Math.cos(t * .22)), r: 900, col: th.ac, a: .16 },
  ];
  for (const b of blobs) {
    const rg = c.createRadialGradient(b.x, b.y, 0, b.x, b.y, b.r);
    rg.addColorStop(0, b.col + '');
    rg.addColorStop(0, hexA(b.col, b.a));
    rg.addColorStop(.55, hexA(b.col, b.a * .35));
    rg.addColorStop(1, hexA(b.col, 0));
    c.fillStyle = rg; c.beginPath(); c.arc(b.x, b.y, b.r, 0, 7); c.fill();
  }
  c.restore();

  // diagonal light sweep
  c.save(); c.globalCompositeOperation = 'lighter'; c.globalAlpha = .09;
  const sx = ((t * 130) % (W * 2.4)) - W * .7;
  const lg = c.createLinearGradient(sx, 0, sx + 420, H * .8);
  lg.addColorStop(0, hexA(th.ac2, 0)); lg.addColorStop(.5, hexA(th.ac2, .55)); lg.addColorStop(1, hexA(th.ac2, 0));
  c.fillStyle = lg;
  c.beginPath(); c.moveTo(sx - 200, 0); c.lineTo(sx + 260, 0); c.lineTo(sx + 620, H); c.lineTo(sx + 160, H); c.fill();
  c.restore();

  // fine grid
  c.save(); c.globalAlpha = .05; c.strokeStyle = '#fff'; c.lineWidth = 1.2;
  for (let x = -H; x < W + H; x += 120) {
    c.beginPath(); c.moveTo(x, 0); c.lineTo(x + H * .35, H); c.stroke();
  }
  c.restore();

  // particles
  for (let i = 0; i < 46; i++) {
    const p = PARTS[i];
    const y = ((p.y - t * p.v) % 1.25 + 1.25) % 1.25;
    const yy = H * (1.12 - y * 1.2);
    const xx = W * p.x + Math.sin(t * p.w + p.ph) * p.amp;
    const a = p.a * (0.35 + 0.65 * Math.abs(Math.sin(t * p.tw + p.ph)));
    c.save(); c.globalAlpha = a;
    if (p.sp) sparkle(c, xx, yy, p.r * 1.9, hexA('#ffffff', .9), .85);
    else { c.fillStyle = hexA(p.c ? TH.ac2 : '#ffffff', .9); c.beginPath(); c.arc(xx, yy, p.r, 0, 7); c.fill(); }
    c.restore();
  }
}
const PARTS = (() => {
  const r = mulberry(42), a = [];
  for (let i = 0; i < 46; i++) a.push({
    x: r(), y: r(), v: .012 + r() * .03, w: .4 + r() * 1.2, ph: r() * 6.28,
    amp: 12 + r() * 46, r: 1.4 + r() * 3.6, a: .12 + r() * .38, tw: .5 + r() * 1.4,
    c: r() > .55, sp: r() > .82,
  });
  return a;
})();
function hexA(hex, a) {
  if (hex.startsWith('rgb')) return hex;
  const h = hex.replace('#', '');
  const n = parseInt(h.length === 3 ? h.split('').map(x => x + x).join('') : h, 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

/* -------------------------------- hero ---------------------------------- */
function heroStateAt(t) {
  // interpolate the hero transform across beats
  let prev = BEATS[0], cur = BEATS[0], k = 1;
  for (let i = 0; i < BEATS.length; i++) {
    if (t >= BEATS[i].t0) { cur = BEATS[i]; prev = BEATS[Math.max(0, i - 1)]; }
  }
  const dur = 0.62;
  k = easeInOutCubic(inv(t, cur.t0, cur.t0 + dur));
  const a = (prev.hero || cur.hero), b = (cur.hero || a);
  return {
    x: lerp(a.x, b.x, k), y: lerp(a.y, b.y, k),
    s: lerp(a.s, b.s, k), rot: lerp(a.rot || 0, b.rot || 0, k),
    op: lerp(a.o === undefined ? 1 : a.o, b.o === undefined ? 1 : b.o, k),
  };
}
function drawHero(c, t) {
  const im = IMG[SHOW.product.imageKey];
  if (!im) return;
  const st = heroStateAt(t);
  const bobo = Math.sin(t * 1.25) * 7;
  const breathe = 1 + Math.sin(t * .9) * .006;
  const ent = spring(clamp(t / 0.62), { freq: 1.15, damp: 7.2 });
  const size = 700 * st.s * breathe * lerp(.72, 1, ent);

  c.save();
  c.globalAlpha *= st.op * clamp(t / 0.18);
  c.translate(st.x, st.y + bobo + (1 - ent) * 34);
  c.rotate(st.rot * Math.PI / 180);

  // halo behind product
  const hg = c.createRadialGradient(0, 0, size * .12, 0, 0, size * .95);
  hg.addColorStop(0, hexA(TH.ac2, .38));
  hg.addColorStop(.45, hexA(TH.ac, .18));
  hg.addColorStop(1, hexA(TH.ac, 0));
  c.save(); c.globalCompositeOperation = 'lighter'; c.fillStyle = hg;
  c.beginPath(); c.arc(0, 0, size * .95, 0, 7); c.fill(); c.restore();

  // ground shadow
  c.save(); c.globalAlpha *= .5;
  const sg = c.createRadialGradient(0, size * .46, 0, 0, size * .46, size * .42);
  sg.addColorStop(0, 'rgba(0,0,0,.75)'); sg.addColorStop(1, 'rgba(0,0,0,0)');
  c.fillStyle = sg; c.beginPath(); c.ellipse(0, size * .47, size * .40, size * .075, 0, 0, 7); c.fill();
  c.restore();

  shadow(c, true, 'rgba(0,0,0,.6)', 60, 34);
  c.drawImage(im, -size / 2, -size / 2, size, size);
  c.restore();
}

/* ----------------------------- chrome / UI ------------------------------- */
function drawProgress(c, t, total) {
  const p = clamp(t / total);
  c.save();
  c.fillStyle = 'rgba(255,255,255,.14)'; c.fillRect(0, 0, W, 6);
  const g = c.createLinearGradient(0, 0, W * p, 0);
  g.addColorStop(0, TH.ac); g.addColorStop(1, TH.ac2);
  c.fillStyle = g; c.fillRect(0, 0, W * p, 6);
  c.restore();
}
function drawBadge(c, t) {
  const p = easeOutCubic(inv(t, 0.05, 0.55));
  if (p <= 0) return;
  const label1 = `프로필 링크 ${SHOW.product.linkNo}번`;
  const label2 = SHOW.product.badgeName;
  const f1 = 36, f2 = 30;
  const w1 = measure(c, label1, f1, 900), w2 = measure(c, label2, f2, 700);
  const iconW = 74, padL = 26, padR = 34, gap = 20;
  const bw = padL + iconW + gap + w1 + 26 + 12 + 26 + w2 + padR;
  const bh = 96, bx = W / 2 - bw / 2, by = 62 + (1 - p) * -40;

  c.save(); c.globalAlpha *= p;
  // glass body
  shadow(c, true, 'rgba(0,0,0,.45)', 40, 12);
  rr(c, bx, by, bw, bh, bh / 2);
  const gg = c.createLinearGradient(bx, by, bx, by + bh);
  gg.addColorStop(0, 'rgba(18,20,28,.82)'); gg.addColorStop(1, 'rgba(8,10,16,.9)');
  c.fillStyle = gg; c.fill();
  c.shadowColor = 'transparent';
  c.lineWidth = 2; c.strokeStyle = 'rgba(255,255,255,.20)'; c.stroke();
  // accent ring icon
  const cx = bx + padL + iconW / 2, cy = by + bh / 2;
  c.beginPath(); c.arc(cx, cy, iconW / 2, 0, 7);
  const ig = c.createLinearGradient(cx - 37, cy - 37, cx + 37, cy + 37);
  ig.addColorStop(0, TH.ac); ig.addColorStop(1, TH.ac2);
  c.fillStyle = ig; c.fill();
  bagIcon(c, cx, cy + 2, 42, '#0b0d14');
  // texts
  let tx = cx + iconW / 2 + gap;
  text(c, label1, tx, cy, { size: f1, weight: 900, align: 'left', color: '#fff' });
  tx += w1 + 26;
  c.fillStyle = 'rgba(255,255,255,.35)'; c.beginPath(); c.arc(tx, cy, 4, 0, 7); c.fill();
  tx += 38;
  text(c, label2, tx, cy + 1, { size: f2, weight: 700, align: 'left', color: 'rgba(255,255,255,.9)' });
  c.restore();
}
function drawPriceChip(c, t) {
  // persistent bottom price once revealed
  const from = CFG.chipAt;
  const p = easeOutCubic(inv(t, from, from + .45));
  if (p <= 0) return;
  const s = SHOW.product.price;
  const label = `${KR(s)}원`;
  const off = `${SHOW.product.discount}%`;
  const fw = measure(c, label, 64, 900);
  const ow = measure(c, off, 40, 900);
  const bw = fw + ow + 96, bh = 108;
  const bx = W / 2 - bw / 2, by = H - 232 + (1 - p) * 60;
  c.save(); c.globalAlpha *= p;
  shadow(c, true, 'rgba(0,0,0,.5)', 34, 14);
  rr(c, bx, by, bw, bh, bh / 2);
  c.fillStyle = 'rgba(10,12,18,.86)'; c.fill(); c.shadowColor = 'transparent';
  c.lineWidth = 2; c.strokeStyle = hexA(TH.ac2, .55); c.stroke();
  text(c, label, bx + 40 + fw / 2, by + bh / 2 + 2, { size: 64, weight: 900, color: '#fff' });
  const ox = bx + 40 + fw + 18;
  rr(c, ox, by + bh / 2 - 27, ow + 34, 54, 27);
  const og = c.createLinearGradient(ox, 0, ox + ow + 34, 0);
  og.addColorStop(0, TH.ac); og.addColorStop(1, TH.ac2);
  c.fillStyle = og; c.fill();
  text(c, off, ox + (ow + 34) / 2, by + bh / 2 + 1, { size: 38, weight: 900, color: '#0a0c12' });
  c.restore();
}
function drawDisclosure(c, t) {
  const p = easeOutCubic(inv(t, CFG.total - 3.2, CFG.total - 2.6));
  if (p <= 0) return;
  c.save(); c.globalAlpha *= p * .72;
  text(c, '이 영상은 쿠팡 파트너스 활동의 일환으로,', W / 2, H - 96, { size: 24, weight: 400, color: '#fff' });
  text(c, '이에 따른 일정액의 수수료를 제공받습니다.', W / 2, H - 62, { size: 24, weight: 400, color: '#fff' });
  c.restore();
}
function drawChapterTag(c, t, str) {
  const p = easeOutCubic(inv(t, 0, .4));
  if (p <= 0) return;
  c.save(); c.globalAlpha *= p * .85;
  text(c, '— ' + str + ' —', W / 2, 236, { size: 30, weight: 700, color: hexA(TH.ac2, .95), ls: 6 });
  c.restore();
}

/* -------------------------------- beats --------------------------------- */
const BEAT = {};

/* HOOK: product slam + kinetic price + discount sticker */
BEAT.hook = (c, t, d, b) => {
  const u = inv(t, b.t0 + 0.10, b.t0 + 0.75);
  const sq = spring(u, { freq: 1.35, damp: 8 });
  const d0 = b.data;

  // spotlight cone from top
  c.save(); c.globalCompositeOperation = 'lighter'; c.globalAlpha = .35 * clamp(inv(t, b.t0, b.t0 + .6));
  const cg = c.createLinearGradient(W / 2, 0, W / 2, 1400);
  cg.addColorStop(0, hexA(TH.ac2, .55)); cg.addColorStop(1, hexA(TH.ac2, 0));
  c.fillStyle = cg;
  c.beginPath(); c.moveTo(W / 2 - 90, 0); c.lineTo(W / 2 + 90, 0); c.lineTo(W / 2 + 520, 1450); c.lineTo(W / 2 - 520, 1450); c.fill();
  c.restore();

  // brand chip
  const pn = easeOutCubic(inv(t, b.t0 + .30, b.t0 + .70));
  if (pn > 0) {
    c.save(); c.globalAlpha *= pn;
    const label = d0.brand;
    const w = measure(c, label, 38, 900) + 62;
    rr(c, W / 2 - w / 2, 286 - (1 - pn) * 22, w, 62, 31);
    c.fillStyle = hexA(TH.ac, .20); c.fill();
    c.strokeStyle = hexA(TH.ac2, .60); c.lineWidth = 2; c.stroke();
    text(c, label, W / 2, 318 - (1 - pn) * 22, { size: 38, weight: 900, color: '#fff', ls: 1 });
    c.restore();
  }

  // price — left aligned, kinetic digits + 원
  const priceStr = KR(d0.price);
  let size = d0.priceSize || 200;
  const unitSize = Math.round(size * .44);
  const totalW = () => measure(c, priceStr, size, 900, true) + 10 + measure(c, '원', unitSize, 900);
  if (totalW() > 706) size = Math.round(size * 706 / totalW());
  const py = 590;
  const x0 = 104;
  const chars = priceStr.split('');
  let x = x0;
  c.save();
  c.beginPath(); c.rect(0, py - size * .95, W, size * 1.35); c.clip();
  chars.forEach((ch, i) => {
    const st = b.t0 + .42 + i * .04;
    const pr = inv(t, st, st + .40);
    if (pr <= 0) return;
    const yy = py + (1 - easeOutExpo(pr)) * 120;
    const cw = measure(c, ch, size, 900, true);
    text(c, ch, x + cw / 2, yy, {
      size, weight: 900, mono: true, color: '#fff',
      grad: [[0, '#ffffff'], [.5, '#ffffff'], [1, TH.ac2]],
      glow: hexA(TH.ac2, .5), glowBlur: 46,
      stroke: 'rgba(0,0,0,.45)', strokeW: 7,
    });
    x += cw;
  });
  const up = inv(t, b.t0 + .55, b.t0 + .95);
  if (up > 0) text(c, '원', x + 14 + measure(c, '원', unitSize, 900) / 2, py + size * .20 + (1 - easeOutCubic(up)) * 34, {
    size: unitSize, weight: 900, color: TH.ac2, alpha: easeOutCubic(up),
  });
  c.restore();

  // discount sticker (top-right, clear of the price)
  const sp = inv(t, b.t0 + 1.05, b.t0 + 1.35);
  if (sp > 0) {
    const k = easeOutBack(sp, 2.2);
    c.save();
    c.translate(886, 486);
    c.rotate(-.13);
    c.scale(k, k);
    const bw = 212, bh = 164;
    shadow(c, true, hexA('#FF5A36', .55), 44, 14);
    rr(c, -bw / 2, -bh / 2, bw, bh, 34);
    const sg = c.createLinearGradient(-bw / 2, -bh / 2, bw / 2, bh / 2);
    sg.addColorStop(0, '#FF4D3D'); sg.addColorStop(1, '#FF8A2B');
    c.fillStyle = sg; c.fill();
    c.shadowColor = 'transparent';
    c.lineWidth = 4; c.strokeStyle = 'rgba(255,255,255,.75)'; c.stroke();
    text(c, d0.discount + '%', 0, -12, { size: 84, weight: 900, color: '#fff' });
    text(c, 'OFF', 0, 52, { size: 36, weight: 900, color: 'rgba(255,255,255,.95)', ls: 3 });
    c.restore();
    const sl = Math.sin(t * 3) * .5 + .5;
    sparkle(c, 1018, 372 + sl * 8, 24, '#fff', .9);
    sparkle(c, 742, 660 - sl * 10, 15, TH.ac2, .8);
  }

  // hook line (lower third)
  d0.hookLines.forEach((ln, i) => {
    const pp = inv(t, b.t0 + 1.35 + i * .20, b.t0 + 1.9 + i * .20);
    if (pp <= 0) return;
    c.save(); c.globalAlpha *= easeOutCubic(pp);
    text(c, ln, W / 2, 1545 + i * 92 - (1 - easeOutCubic(pp)) * 40, {
      size: 62, weight: 900, color: '#fff', stroke: 'rgba(0,0,0,.5)', strokeW: 9,
    });
    c.restore();
  });
};

/* PROBLEM: three pain lines + product moved up */
BEAT.problem = (c, t, d, b) => {
  const d0 = b.data;
  drawChapterTag(c, t - b.t0, d0.tag || 'WHY');
  d0.lines.forEach((ln, i) => {
    const st = b.t0 + .25 + i * .5;
    const p = inv(t, st, st + .5);
    if (p <= 0) return;
    const e = easeOutCubic(p);
    const y = 800 + i * 210;
    c.save();
    c.globalAlpha *= e;
    // card
    const w = 800, x = W / 2 - w / 2;
    rr(c, x - 40 + (1 - e) * 70, y - 62, w, 124, 34);
    c.fillStyle = 'rgba(255,255,255,.07)'; c.fill();
    c.strokeStyle = 'rgba(255,255,255,.16)'; c.lineWidth = 2; c.stroke();
    // marker
    c.beginPath(); c.arc(x + 26, y, 30, 0, 7); c.fillStyle = 'rgba(255,90,80,.85)'; c.fill();
    text(c, '✕', x + 26, y + 1, { size: 30, weight: 900, color: '#fff' });
    text(c, ln, x + 84, y + 2, { size: 46, weight: 800, align: 'left', color: '#fff' });
    c.restore();
  });
  // bottom question
  const p = inv(t, b.t0 + d0.lines.length * .5 + .1, b.t0 + d0.lines.length * .5 + .55);
  if (p > 0) {
    c.save(); c.globalAlpha *= easeOutCubic(p);
    text(c, d0.punch || '', W / 2, 1580, { size: 56, weight: 900, color: hexA(TH.ac2, 1) });
    c.restore();
  }
};

/* STAT: giant count-up number */
BEAT.stat = (c, t, d, b) => {
  const d0 = b.data;
  drawChapterTag(c, t - b.t0, d0.tag || 'ONE');
  const p = inv(t, b.t0 + .15, b.t0 + .9);
  const e = easeOutQuart(p);
  const val = Math.round(lerp(0, d0.to, e));
  const big = d0.prefix + KR(val) + d0.suffix;
  const size = d0.size || 260;
  const w = measure(c, big, size, 900, true);
  const sh = size * (1 + (1 - e) * .12);
  if (!window.__noText) text(c, big, W / 2, 760, {
    size: sh, weight: 900, color: '#fff',
    grad: [[0, '#ffffff'], [.45, '#F2FDFF'], [1, '#A5ECFF']],
    stroke: 'rgba(2,10,26,.42)', strokeW: 9,
    glow: hexA(TH.ac, .45), glowBlur: 44,
  });
  // label under
  const lp = inv(t, b.t0 + .5, b.t0 + .95);
  c.save(); c.globalAlpha *= easeOutCubic(lp);
  text(c, d0.label, W / 2, 1000, { size: 64, weight: 900, color: '#fff' });
  if (d0.label2) text(c, d0.label2, W / 2, 1090, { size: 44, weight: 700, color: 'rgba(255,255,255,.75)' });
  c.restore();
  // ring gauge
  const rp = inv(t, b.t0 + .3, b.t0 + 1.5);
  c.save(); c.globalAlpha *= .85;
  const cx = W / 2, cy = 760, r = 420;
  c.lineWidth = 6; c.strokeStyle = 'rgba(255,255,255,.10)';
  c.beginPath(); c.arc(cx, cy, r, .15 * Math.PI, .85 * Math.PI); c.stroke();
  const gg = c.createLinearGradient(cx - r, 0, cx + r, 0);
  gg.addColorStop(0, TH.ac); gg.addColorStop(1, TH.ac2);
  c.strokeStyle = gg;
  c.beginPath(); c.arc(cx, cy, r, .15 * Math.PI, (.15 + .70 * easeOutCubic(rp)) * Math.PI); c.stroke();
  c.restore();
};

/* PRICE COMPARE: rows + proportional bars + delta */
BEAT.compare = (c, t, d, b) => {
  const d0 = b.data;
  drawChapterTag(c, t - b.t0, d0.tag || 'PRICE');

  const rows = [
    { label: '정가', val: d0.origin, y: 540, strike: true, col: 'rgba(255,255,255,.30)', vcol: 'rgba(255,255,255,.62)', weight: 700 },
    { label: '지금', val: d0.sale, y: 730, strike: false, col: TH.ac2, vcol: '#ffffff', weight: 900 },
  ];
  rows.forEach((r, i) => {
    const p = inv(t, b.t0 + .18 + i * .26, b.t0 + 1.10 + i * .26);
    if (p <= 0) return;
    const e = easeOutCubic(p);
    const lx = 110, rx = 970;
    c.save(); c.globalAlpha *= e;
    text(c, r.label, lx, r.y, { size: 38, weight: 800, align: 'left', color: 'rgba(255,255,255,.66)' });
    const v = KR(Math.round(r.val * e)) + '원';
    const vw = measure(c, v, 62, r.weight);
    text(c, v, rx, r.y + 2, { size: 62, weight: r.weight, align: 'right', color: r.vcol, grad: i === 1 ? [[0, '#ffffff'], [1, TH.ac2]] : null });
    if (r.strike) {
      const sw = measure(c, KR(r.val) + '원', 62, 700);
      c.strokeStyle = 'rgba(255,255,255,.55)'; c.lineWidth = 5; c.lineCap = 'round';
      c.beginPath(); c.moveTo(rx - sw - 6, r.y + 6); c.lineTo(rx + 4, r.y - 18); c.stroke();
    }
    // bar
    const by = r.y + 54, tw = rx - lx, h = 22;
    rr(c, lx, by, tw, h, h / 2); c.fillStyle = 'rgba(255,255,255,.09)'; c.fill();
    const bw = Math.max(26, tw * (r.val / Math.max(d0.origin, d0.sale)) * e);
    rr(c, lx, by, bw, h, h / 2);
    const g = c.createLinearGradient(lx, 0, lx + Math.max(bw, 60), 0);
    if (i === 0) { g.addColorStop(0, 'rgba(255,255,255,.30)'); g.addColorStop(1, 'rgba(255,255,255,.18)'); }
    else { g.addColorStop(0, TH.ac); g.addColorStop(1, TH.ac2); }
    c.fillStyle = g; c.fill();
    c.restore();
  });

  // delta
  const ap = inv(t, b.t0 + 1.05, b.t0 + 1.65);
  if (ap > 0) {
    const e = easeOutCubic(ap);
    c.save(); c.globalAlpha *= e;
    const y = 1000;
    const label = d0.delta;
    const w = measure(c, label, 96, 900) + 96;
    rr(c, W / 2 - w / 2, y - 74, w, 148, 74);
    c.fillStyle = 'rgba(255,255,255,.06)'; c.fill();
    c.strokeStyle = hexA(TH.ac2, .45); c.lineWidth = 2; c.stroke();
    text(c, label, W / 2, y + 2, { size: 96, weight: 900, color: '#fff', grad: [[0, '#fff'], [1, TH.ac2]] });
    c.restore();
  }
  const np = inv(t, b.t0 + 1.35, b.t0 + 1.95);
  if (np > 0 && d0.note) {
    c.save(); c.globalAlpha *= easeOutCubic(np);
    text(c, d0.note, W / 2, 1150, { size: 40, weight: 700, color: 'rgba(255,255,255,.72)' });
    c.restore();
  }
};

/* STEPS: three instruction cards with a connecting rail */
BEAT.steps = (c, t, d, b) => {
  const d0 = b.data;
  drawChapterTag(c, t - b.t0, d0.tag || 'HOW');
  const ys = d0.steps.map((_, i) => 760 + i * 302);
  // rail
  const rp = inv(t, b.t0 + .15, b.t0 + 1.35);
  if (rp > 0) {
    c.save(); c.globalAlpha *= .55;
    const g = c.createLinearGradient(0, ys[0], 0, ys[ys.length - 1]);
    g.addColorStop(0, hexA(TH.ac2, .85)); g.addColorStop(1, hexA(TH.ac, .15));
    c.strokeStyle = g; c.lineWidth = 5; c.lineCap = 'round';
    const last = lerp(ys[0], ys[ys.length - 1], easeOutCubic(rp));
    for (let i = 0; i < ys.length - 1; i++) {
      const a0 = ys[i] + 125, a1 = Math.min(ys[i + 1] - 125, last);
      if (a1 <= a0) continue;
      c.beginPath(); c.moveTo(196, a0); c.lineTo(196, a1); c.stroke();
    }
    c.restore();
  }
  d0.steps.forEach((s0, i) => {
    const st = b.t0 + .15 + i * .30;
    const p = inv(t, st, st + .55);
    if (p <= 0) return;
    const e = easeOutCubic(p);
    const y = ys[i], h = 250, x = 100, w = W - 200;
    c.save(); c.globalAlpha *= e;
    c.translate(0, (1 - e) * 26);
    rr(c, x, y - h / 2, w, h, 44);
    c.fillStyle = 'rgba(255,255,255,.075)'; c.fill();
    c.strokeStyle = hexA(TH.ac2, .22); c.lineWidth = 2; c.stroke();
    // number bubble
    const bx = x + 96, by = y;
    c.beginPath(); c.arc(bx, by, 58, 0, 7);
    const g = c.createLinearGradient(bx - 58, by - 58, bx + 58, by + 58);
    g.addColorStop(0, TH.ac); g.addColorStop(1, TH.ac2);
    c.fillStyle = g; c.fill();
    text(c, String(i + 1), bx, by + 3, { size: 58, weight: 900, color: '#08111f' });
    text(c, s0.t, x + 190, y - 34, { size: 54, weight: 900, align: 'left', color: '#fff' });
    text(c, s0.d, x + 190, y + 44, { size: 34, weight: 700, align: 'left', color: 'rgba(255,255,255,.7)' });
    c.restore();
  });
};

/* SPEC: 2x2 spec tiles */
BEAT.spec = (c, t, d, b) => {
  const d0 = b.data;
  drawChapterTag(c, t - b.t0, d0.tag || 'SPEC');
  d0.tiles.forEach((tl, i) => {
    const col = i % 2, row = Math.floor(i / 2);
    const x = 100 + col * 452, y = 660 + row * 268;
    const st = b.t0 + .15 + i * .16;
    const p = inv(t, st, st + .5);
    if (p <= 0) return;
    const e = easeOutCubic(p);
    c.save(); c.globalAlpha *= e;
    c.translate(x + 210, y + 118);
    c.scale(lerp(.9, 1, e), lerp(.9, 1, e));
    rr(c, -210, -118, 420, 236, 38);
    c.fillStyle = 'rgba(255,255,255,.07)'; c.fill();
    c.strokeStyle = 'rgba(255,255,255,.15)'; c.lineWidth = 2; c.stroke();
    text(c, tl.k, 0, -34, { size: 32, weight: 700, color: 'rgba(255,255,255,.62)' });
    text(c, tl.v, 0, 42, { size: 62, weight: 900, color: tl.c || '#fff' });
    c.restore();
  });
};

/* GALLERY: real product photos in sequence */
BEAT.gallery = (c, t, d, b) => {
  const d0 = b.data;
  const keys = d0.keys, n = keys.length, step = d0.step || (b.t1 - b.t0) / n;
  drawChapterTag(c, t - b.t0, d0.tag || '실물 사진');
  const local = t - b.t0;
  const idx = Math.max(0, Math.min(n - 1, Math.floor(local / step)));
  const u = clamp((local - idx * step) / step);

  const drawPhoto = (i, alpha, dx, sc) => {
    const im = IMG[keys[i]];
    if (!im) return;
    const bleed = (i % 3 === 1);
    const w = bleed ? 1080 : 900;
    const h = bleed ? 1180 : 900;
    const cx = 540 + dx, cy = bleed ? 980 : 970;
    c.save();
    c.globalAlpha *= alpha;
    c.translate(cx, cy);
    c.scale(sc, sc);
    c.beginPath();
    if (bleed) c.rect(-w / 2, -h / 2, w, h);
    else rr(c, -w / 2, -h / 2, w, h, 46);
    c.clip();
    // cover-fit image
    const side = Math.min(im.width, im.height);
    const sx = (im.width - side) / 2, sy = (im.height - side) / 2;
    const scale = Math.max(w / side, h / side);
    c.drawImage(im, sx, sy, side, side, -w / 2 + (w - side * scale) / 2, -h / 2 + (h - side * scale) / 2, side * scale, side * scale);
    c.restore();

    if (!bleed) {
      c.save(); c.globalAlpha *= alpha;
      c.translate(cx, cy); c.scale(sc, sc);
      rr(c, -w / 2, -h / 2, w, h, 46);
      c.strokeStyle = 'rgba(255,255,255,.16)'; c.lineWidth = 2; c.stroke();
      c.restore();
    }
  };

  // previous (sliding out) + current (sliding in)
  const trans = 0.24;
  if (idx > 0 && u < trans) {
    const k = u / trans;
    drawPhoto(idx - 1, 1 - k, -70 * k, 1 + 0.03 * k);
  }
  const kin = idx === 0 ? 1 : easeOutCubic(clamp(u / trans));
  const sc = 1.06 - 0.06 * easeOutCubic(clamp(u / 0.9));
  drawPhoto(idx, idx === 0 ? 1 : kin, (1 - kin) * 70, sc);

  // caption
  if (d0.captions && d0.captions[idx]) {
    const cap = d0.captions[idx];
    const cw = measure(c, cap, 36, 800);
    c.save(); c.globalAlpha *= easeOutCubic(clamp(u / 0.3)) * .95;
    rr(c, W / 2 - cw / 2 - 34, 1488, cw + 68, 66, 33);
    c.fillStyle = 'rgba(6,8,14,.72)'; c.fill();
    c.strokeStyle = 'rgba(255,255,255,.18)'; c.lineWidth = 2; c.stroke();
    text(c, cap, W / 2, 1522, { size: 36, weight: 800, color: '#fff' });
    c.restore();
  }

  // counter + dots
  const cy2 = 1620;
  const label = `실물 사진 ${idx + 1} / ${n}`;
  c.save(); c.globalAlpha *= .92;
  const lw = measure(c, label, 28, 700);
  rr(c, W / 2 - lw / 2 - 28, cy2 - 24, lw + 56, 48, 24);
  c.fillStyle = 'rgba(8,10,16,.55)'; c.fill();
  text(c, label, W / 2, cy2 + 1, { size: 28, weight: 700, color: 'rgba(255,255,255,.9)' });
  c.restore();
  for (let i = 0; i < n; i++) {
    const dx = W / 2 + (i - (n - 1) / 2) * 30;
    c.save(); c.globalAlpha *= i === idx ? .95 : .35;
    c.beginPath(); c.arc(dx, cy2 + 52, i === idx ? 7 : 4.5, 0, 7);
    c.fillStyle = i === idx ? TH.ac2 : '#fff'; c.fill();
    c.restore();
  }
};

/* REVIEW: rating distribution + balanced pros/cons */
BEAT.review = (c, t, d, b) => {
  const d0 = b.data;
  drawChapterTag(c, t - b.t0, '리뷰 요약');
  const px = 74, pw = W - 148, py = 430, ph = 1104;

  const p = easeOutCubic(inv(t, b.t0 + .05, b.t0 + .45));
  c.save(); c.globalAlpha *= p;
  rr(c, px, py + (1 - p) * 26, pw, ph, 46);
  c.fillStyle = 'rgba(9,13,22,.74)'; c.fill();
  c.strokeStyle = 'rgba(255,255,255,.14)'; c.lineWidth = 2; c.stroke();
  c.restore();

  // header
  c.save();
  text(c, `쿠팡 상품평 ${d0.count}개`, px + 54, py + 74, { size: 32, weight: 700, align: 'left', color: 'rgba(255,255,255,.66)' });
  const hw = measure(c, d0.topPct, 104, 900);
  text(c, d0.topPct, px + 52, py + 186, { size: 104, weight: 900, align: 'left', color: '#fff', grad: [[0, '#ffffff'], [1, TH.ac2]] });
  const tagW = measure(c, '최고 평가', 26, 800) + 40;
  rr(c, px + 52 + hw + 22, py + 160, tagW, 50, 25);
  c.fillStyle = hexA(TH.ac, .9); c.fill();
  text(c, '최고 평가', px + 52 + hw + 22 + tagW / 2, py + 186, { size: 26, weight: 800, color: '#08111f' });
  c.restore();

  // distribution
  const rows = d0.dist;
  const lx = px + 54, barX = px + 168, barW = pw - 168 - 148;
  rows.forEach((r, i) => {
    const y = py + 296 + i * 48;
    const pr = inv(t, b.t0 + .3 + i * .09, b.t0 + .95 + i * .09);
    const e = easeOutCubic(pr);
    c.save(); c.globalAlpha *= e;
    text(c, r.k, lx, y, { size: 25, weight: 700, align: 'left', color: 'rgba(255,255,255,.55)' });
    rr(c, barX, y - 8, barW, 16, 8); c.fillStyle = 'rgba(255,255,255,.09)'; c.fill();
    const wv = Math.max(8, barW * (r.v / 100) * e);
    rr(c, barX, y - 8, wv, 16, 8);
    const g = c.createLinearGradient(barX, 0, barX + Math.max(wv, 40), 0);
    g.addColorStop(0, i === 0 ? TH.ac2 : hexA(TH.ac, .85));
    g.addColorStop(1, i === 0 ? '#ffffff' : hexA(TH.ac2, .85));
    c.fillStyle = g; c.fill();
    text(c, r.v + '%', px + pw - 54, y, { size: 26, weight: 800, align: 'right', color: 'rgba(255,255,255,.82)' });
    c.restore();
  });

  // divider
  const dv = inv(t, b.t0 + .75, b.t0 + 1.05);
  c.save(); c.globalAlpha *= dv;
  c.strokeStyle = 'rgba(255,255,255,.12)'; c.lineWidth = 2;
  c.beginPath(); c.moveTo(px + 54, py + 586); c.lineTo(px + pw - 54, py + 586); c.stroke();
  c.restore();

  // pros
  const pp0 = inv(t, b.t0 + .9, b.t0 + 1.2);
  c.save(); c.globalAlpha *= easeOutCubic(pp0);
  c.beginPath(); c.arc(px + 66, py + 648, 6, 0, 7); c.fillStyle = TH.ac2; c.fill();
  text(c, '좋았던 점', px + 84, py + 648, { size: 31, weight: 900, align: 'left', color: TH.ac2 });
  c.restore();
  d0.pros.forEach((s0, i) => {
    const pp = inv(t, b.t0 + 1.0 + i * .17, b.t0 + 1.42 + i * .17);
    if (pp <= 0) return;
    c.save(); c.globalAlpha *= easeOutCubic(pp);
    const y = py + 712 + i * 60;
    c.beginPath(); c.arc(px + 66, y, 16, 0, 7); c.fillStyle = hexA(TH.ac, .95); c.fill();
    checkIcon(c, px + 66, y, 24, '#08111f');
    text(c, s0, px + 96, y + 1, { size: 29, weight: 700, align: 'left', color: 'rgba(255,255,255,.94)' });
    c.restore();
  });

  // cons
  const cp = inv(t, b.t0 + 1.45, b.t0 + 1.75);
  if (cp > 0) {
    c.save(); c.globalAlpha *= easeOutCubic(cp);
    c.beginPath(); c.arc(px + 66, py + 872, 6, 0, 7); c.fillStyle = '#FFC46B'; c.fill();
    text(c, '아쉬운 점', px + 84, py + 872, { size: 31, weight: 900, align: 'left', color: '#FFC46B' });
    c.restore();
  }
  d0.cons.forEach((s0, i) => {
    const pp = inv(t, b.t0 + 1.55 + i * .17, b.t0 + 1.95 + i * .17);
    if (pp <= 0) return;
    c.save(); c.globalAlpha *= easeOutCubic(pp);
    const y = py + 936 + i * 60;
    c.beginPath(); c.arc(px + 66, y, 16, 0, 7); c.fillStyle = 'rgba(255,196,107,.95)'; c.fill();
    text(c, '!', px + 66, y + 1, { size: 22, weight: 900, color: '#3a1d00' });
    text(c, s0, px + 96, y + 1, { size: 29, weight: 700, align: 'left', color: 'rgba(255,255,255,.88)' });
    c.restore();
  });

  // footnote
  const fp = inv(t, b.t0 + 2.0, b.t0 + 2.4);
  if (fp > 0) {
    c.save(); c.globalAlpha *= easeOutCubic(fp) * .55;
    text(c, d0.note || '쿠팡 상품평 요약 · 개인차가 있을 수 있습니다', px + 54, py + ph - 44, { size: 22, weight: 400, align: 'left', color: '#fff' });
    c.restore();
  }
};

/* CLOSING: CTA */
BEAT.closing = (c, t, d, b) => {
  const d0 = b.data;
  const p = inv(t, b.t0 + .15, b.t0 + .75);
  if (p > 0) {
    c.save(); c.globalAlpha *= easeOutCubic(p);
    text(c, d0.title || '지금 확인하세요', W / 2, 520 - (1 - easeOutCubic(p)) * 26,
      { size: 52, weight: 800, color: 'rgba(255,255,255,.88)' });
    c.restore();
  }
  // price anchor
  const p2 = inv(t, b.t0 + .45, b.t0 + 1.05);
  if (p2 > 0) {
    const e = easeOutCubic(p2);
    c.save(); c.globalAlpha *= e;
    const y = 1150;
    const big = KR(SHOW.product.price) + '원';
    const bw = measure(c, big, 96, 900);
    text(c, big, W / 2 - 40, y, { size: 96, weight: 900, color: '#fff', grad: [[0, '#fff'], [1, TH.ac2]], stroke: 'rgba(0,0,0,.35)', strokeW: 7 });
    const ow = KR(SHOW.product.origin) + '원';
    const ox = W / 2 - 40 + bw / 2 + 30;
    text(c, ow, ox + measure(c, ow, 36, 700) / 2, y - 6, { size: 36, weight: 700, color: 'rgba(255,255,255,.45)' });
    c.strokeStyle = 'rgba(255,255,255,.45)'; c.lineWidth = 3;
    c.beginPath(); c.moveTo(ox - 4, y - 22); c.lineTo(ox + measure(c, ow, 36, 700) + 6, y + 10); c.stroke();
    c.restore();
  }
  // CTA pill
  const p3 = inv(t, b.t0 + .8, b.t0 + 1.35);
  if (p3 > 0) {
    const e = easeOutCubic(p3);
    c.save(); c.globalAlpha *= e;
    const label = `프로필 링크 ${SHOW.product.linkNo}번`;
    const lw = measure(c, label, 54, 900);
    const iconS = 58, gap = 22;
    const w = lw + iconS + gap + 108, h = 128;
    const bx = W / 2 - w / 2, by = 1268 + (1 - e) * 24;
    shadow(c, true, hexA(TH.ac, .6), 46, 12);
    rr(c, bx, by, w, h, h / 2);
    const g = c.createLinearGradient(bx, 0, bx + w, 0);
    g.addColorStop(0, TH.ac); g.addColorStop(1, TH.ac2);
    c.fillStyle = g; c.fill(); c.shadowColor = 'transparent';
    const ix = bx + 54 + iconS / 2;
    bagIcon(c, ix, by + h / 2 + 2, iconS, '#08111f');
    text(c, label, ix + iconS / 2 + gap, by + h / 2 + 2, { size: 54, weight: 900, align: 'left', color: '#08111f' });
    c.restore();
  }
  // micro line
  const p4 = inv(t, b.t0 + 1.2, b.t0 + 1.7);
  if (p4 > 0) {
    c.save(); c.globalAlpha *= easeOutCubic(p4) * .8;
    text(c, '쿠팡에서 바로 구매', W / 2, 1470, { size: 34, weight: 700, color: hexA(TH.ac2, .95) });
    c.restore();
  }
};

/* ------------------------------- frame loop ------------------------------ */
function renderFrame(t) {
  const c = ctx;
  c.setTransform(SCALE, 0, 0, SCALE, 0, 0);
  c.clearRect(0, 0, W, H);
  c.globalAlpha = 1;
  drawBackground(c, t);

  // find active beat
  let bi = 0;
  for (let i = 0; i < BEATS.length; i++) if (t >= BEATS[i].t0 - .001) bi = i;
  const b = BEATS[bi];
  const fadeIn = easeOutCubic(inv(t, b.t0, b.t0 + .35));
  const fadeOut = 1 - easeInOutCubic(inv(t, b.t1 - .32, b.t1));
  const inOut = Math.min(fadeIn, fadeOut);

  // hero (product) always underneath text
  drawHero(c, t);

  c.save();
  c.globalAlpha = inOut;
  const fn = BEAT[b.type];
  if (fn) fn(c, t, b.t1 - b.t0, b);
  c.restore();

  // chrome on top
  drawProgress(c, t, CFG.total);
  drawBadge(c, t);
  if (t >= CFG.chipAt && t < CFG.chipOut) drawPriceChip(c, t);
  drawDisclosure(c, t);

  // vignette + grain
  const vg = c.createRadialGradient(W / 2, H * .46, H * .28, W / 2, H * .46, H * .78);
  vg.addColorStop(0, 'rgba(0,0,0,0)'); vg.addColorStop(1, 'rgba(0,0,0,.55)');
  c.fillStyle = vg; c.fillRect(0, 0, W, H);

  c.save();
  c.globalAlpha = .045; c.globalCompositeOperation = 'overlay';
  const r = mulberry(Math.floor(t * 60) + 11);
  c.drawImage(NOISE, -r() * 200, -r() * 200, W + 240, H + 240);
  c.restore();
}

/* --------------------------------- boot ---------------------------------- */
window.__dbg = () => { const m = ctx.getTransform(); return { a: m.a, b: m.b, c: m.c, d: m.d, e: m.e, f: m.f, font: ctx.font }; };

window.__dbgRect = () => { ctx.setTransform(SCALE,0,0,SCALE,0,0); ctx.fillStyle='rgba(255,0,0,0.6)'; ctx.fillRect(0,0,W,H); return true; };

window.__dbgText = () => {
  ctx.setTransform(SCALE,0,0,SCALE,0,0); ctx.globalAlpha=1; ctx.fillStyle='#000'; ctx.fillRect(0,0,W,H);
  text(ctx,'150개입',540,760,{size:250,weight:900,color:'#fff'});
  const d = ctx.getImageData(0,0,CV.width,CV.height).data;
  let top=1e9,bot=-1,l=1e9,r=-1;
  const PW=CV.width, PH=CV.height; for (let y=0;y<PH;y++){ for(let x=0;x<PW;x++){ if(d[(y*PW+x)*4]>128){ if(y<top)top=y; if(y>bot)bot=y; if(x<l)l=x; if(x>r)r=x; } } }
  return {top,bot,l,r,h:bot-top,w:r-l};
};

window.initShow = function (show) {
  SHOW = show; TH = themeOf(show); BEATS = show.beats; CFG = show.cfg;
  BEATS.forEach(b => { if (!b.hero) b.hero = BEATS[0].hero; });
  window.renderFrame = renderFrame;
  return true;
};
