/**
 * 🕷️ shorts-crawler — 쿠팡 상품 이미지·리뷰 수집 크론 워커 (Cloudflare Workers + D1 + R2)
 *
 * 구조(정직한 제약):
 *  - 쿠팡 상품 페이지(www.coupang.com)는 데이터센터 IP 를 Akamai 로 403 차단한다.
 *    Cloudflare Workers egress 로도 403 (실측). 그래서 "페이지 수집"은 한국 IP 러너(브라우저)가 하고,
 *    이 워커는 ① 큐/스케줄 ② 이미지 CDN 다운로드 → R2 ③ D1 매핑/카운트 ④ 차단 카운트 ⑤ 리뷰 적재를 맡는다.
 *  - 쿠팡 이미지 CDN(thumbnail.coupangcdn.com)은 인증 없이 열려 있어 Workers 에서 바로 받아 R2 에 넣는다(실측 200).
 *
 * 엔드포인트 (ADMIN_TOKEN Bearer 필요)
 *   GET  /health
 *   GET  /api/stats
 *   GET  /api/plan?n=20            → 러너가 다음에 열 상품 목록(이미지/리뷰 없는 것 우선)
 *   POST /api/ingest               → {products:[{product_id,name,image_url,price_krw,rating,review_count,source_url}], reviews:[{product_id,text,rating,created_at}], run:{...}}
 *   POST /api/direct-crawl?n=3     → Workers 가 직접 쿠팡 페이지를 시도(차단 카운트 기록)
 *   POST /api/retry-images?n=60    → URL 은 있는데 R2 에 없는 이미지 재시도
 * Cron: 10분마다 — 이미지 재시도 + 직접 수집 시도(차단 카운트) + 일일 집계 갱신
 */

const UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36";
const KST_OFF = 9 * 3600 * 1000;

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(tick(env, "cron"));
  },
  async fetch(request, env) {
    const url = new URL(request.url);
    const auth = request.headers.get("authorization") || "";
    const token = auth.replace(/^Bearer\s+/i, "") || url.searchParams.get("token") || "";
    if (url.pathname !== "/health" && token !== env.ADMIN_TOKEN) {
      return json({ ok: false, error: "unauthorized" }, 401);
    }
    try {
      if (url.pathname === "/health") return json({ ok: true, service: "shorts-crawler" });
      if (url.pathname === "/api/stats") return json(await stats(env));
      if (url.pathname === "/api/reviews") return json(await reviewsOut(env, url.searchParams.get("ids")));
      if (url.pathname === "/api/plan") return json(await plan(env, Number(url.searchParams.get("n") || 20)));
      if (url.pathname === "/api/ingest" && request.method === "POST") {
        const body = await request.json();
        return json(await ingest(env, body));
      }
      if (url.pathname === "/api/direct-crawl" && request.method === "POST") {
        return json(await directCrawl(env, Number(url.searchParams.get("n") || 3)));
      }
      if (url.pathname === "/api/retry-images" && request.method === "POST") {
        return json(await retryImages(env, Number(url.searchParams.get("n") || 60)));
      }
      return json({ ok: false, error: "not_found" }, 404);
    } catch (e) {
      return json({ ok: false, error: String(e && e.stack || e) }, 500);
    }
  },
};

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj, null, 1), { status, headers: { "content-type": "application/json; charset=utf-8" } });
}
function kstNow() { return new Date(Date.now() + KST_OFF); }
function kstIso() { return kstNow().toISOString().replace("Z", "+09:00"); }
function kstDay() { return kstNow().toISOString().slice(0, 10); }
let schemaReady = false;

const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS media_products (
     product_id TEXT PRIMARY KEY, name TEXT, price_krw INTEGER, rating REAL, review_count INTEGER,
     source_url TEXT, source TEXT, has_image INTEGER NOT NULL DEFAULT 0,
     review_state TEXT NOT NULL DEFAULT 'none', category TEXT,
     created_at TEXT NOT NULL DEFAULT (datetime('now')), updated_at TEXT)`,
  `CREATE TABLE IF NOT EXISTS media_images (
     product_id TEXT NOT NULL, url TEXT NOT NULL, cdn_url TEXT, r2_key TEXT, bytes INTEGER,
     width INTEGER, height INTEGER, status TEXT NOT NULL DEFAULT 'pending', error TEXT,
     fetched_at TEXT, source TEXT, PRIMARY KEY (product_id, url))`,
  `CREATE TABLE IF NOT EXISTS media_reviews (
     id INTEGER PRIMARY KEY AUTOINCREMENT, product_id TEXT NOT NULL, text TEXT NOT NULL,
     rating REAL, created_at TEXT, source_url TEXT, collected_at TEXT)`,
  `CREATE INDEX IF NOT EXISTS media_reviews_pid ON media_reviews(product_id)`,
  `CREATE TABLE IF NOT EXISTS crawl_runs (
     id TEXT PRIMARY KEY, started_at TEXT, kind TEXT, planned INTEGER DEFAULT 0, fetched INTEGER DEFAULT 0,
     images_saved INTEGER DEFAULT 0, reviews_saved INTEGER DEFAULT 0, blocked INTEGER DEFAULT 0,
     errors INTEGER DEFAULT 0, note TEXT)`,
  `CREATE TABLE IF NOT EXISTS crawl_errors (
     id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, kind TEXT, url TEXT, status INTEGER, detail TEXT, at TEXT)`,
  `CREATE TABLE IF NOT EXISTS ops_jobs (
     id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, payload TEXT, status TEXT NOT NULL DEFAULT 'pending',
     created_at TEXT, picked_at TEXT, done_at TEXT, result TEXT, priority INTEGER NOT NULL DEFAULT 50)`,
  `CREATE INDEX IF NOT EXISTS ops_jobs_pick ON ops_jobs(status, priority, id)`,
  `CREATE TABLE IF NOT EXISTS eval_runs (
     id TEXT PRIMARY KEY, target_type TEXT, target_id TEXT, self_score REAL, gemini_score REAL,
     fatal INTEGER DEFAULT 0, verdict TEXT NOT NULL DEFAULT 'pending', spec_version TEXT,
     items_passed INTEGER, items_total INTEGER, notes TEXT, created_at TEXT, updated_at TEXT)`,
  `CREATE TABLE IF NOT EXISTS eval_items (
     id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, item_key TEXT, title TEXT,
     kind TEXT, passed INTEGER, score REAL, detail TEXT, source TEXT, created_at TEXT)`,
  `CREATE INDEX IF NOT EXISTS eval_items_run ON eval_items(run_id)`,
];

export async function ensureSchema(env) {
  if (schemaReady) return;
  await env.DB.batch(SCHEMA.map((s) => env.DB.prepare(s)));
  schemaReady = true;
}

// ---------- 이미지 ----------
export function expandImageUrl(u) {
  if (!u) return null;
  let s = String(u).trim();
  if (s.startsWith("//")) s = "https:" + s;
  if (s.startsWith("CDN/")) s = "https://static.coupangcdn.com/" + s.slice(4);
  if (s.startsWith("/")) s = "https://thumbnail.coupangcdn.com" + s;
  s = s.replace("https://static.coupangcdn.com/", "https://thumbnail.coupangcdn.com/");
  const m = s.match(/\/thumbnails\/remote\/(\d+)x(\d+)[a-z0-9]*\//i);
  if (m) return s.slice(0, m.index) + "/thumbnails/remote/1000x1000ex/" + s.slice(m.index + m[0].length);
  if (s.includes("thumbnail.coupangcdn.com/") && !s.includes("/thumbnails/")) {
    return s.replace("thumbnail.coupangcdn.com/", "thumbnail.coupangcdn.com/thumbnails/remote/1000x1000ex/");
  }
  return s;
}

function imageSize(buf) {
  const b = new Uint8Array(buf);
  if (b[0] === 0x89 && b[1] === 0x50) {
    const w = (b[16] << 24 | b[17] << 16 | b[18] << 8 | b[19]) >>> 0;
    const h = (b[20] << 24 | b[21] << 16 | b[22] << 8 | b[23]) >>> 0;
    return { w, h, ext: "png" };
  }
  if (b[0] === 0xff && b[1] === 0xd8) {
    let i = 2;
    while (i < b.length - 9) {
      if (b[i] !== 0xff) { i++; continue; }
      const marker = b[i + 1];
      const len = (b[i + 2] << 8) | b[i + 3];
      if (marker >= 0xc0 && marker <= 0xcf && marker !== 0xc4 && marker !== 0xc8 && marker !== 0xcc) {
        return { w: (b[i + 7] << 8) | b[i + 8], h: (b[i + 5] << 8) | b[i + 6], ext: "jpg" };
      }
      i += 2 + len;
    }
    return { w: 0, h: 0, ext: "jpg" };
  }
  return { w: 0, h: 0, ext: "bin" };
}

async function saveImage(env, productId, rawUrl, source) {
  const cdn = expandImageUrl(rawUrl);
  const key = `images/${productId}.jpg`;
  const res = await fetch(cdn, { headers: { "User-Agent": UA, Accept: "image/*,*/*" }, cf: { cacheTtl: 86400 } });
  if (!res.ok) {
    await env.DB.prepare(`INSERT INTO media_images (product_id,url,cdn_url,status,error,fetched_at,source)
      VALUES (?,?,?,'failed',?,?,?)
      ON CONFLICT(product_id,url) DO UPDATE SET status='failed', error=excluded.error, fetched_at=excluded.fetched_at`)
      .bind(productId, rawUrl, cdn, `http ${res.status}`, kstIso(), source || "runner").run();
    return { ok: false, status: res.status };
  }
  const buf = await res.arrayBuffer();
  const { w, h, ext } = imageSize(buf);
  const finalKey = key.replace(/\.jpg$/, "." + ext);
  await env.ASSETS.put(finalKey, buf, {
    httpMetadata: { contentType: res.headers.get("content-type") || "image/jpeg" },
    customMetadata: { product_id: productId, source_url: rawUrl },
  });
  await env.DB.batch([
    env.DB.prepare(`INSERT INTO media_images (product_id,url,cdn_url,r2_key,bytes,width,height,status,fetched_at,source)
      VALUES (?,?,?,?,?,?,?,'ok',?,?)
      ON CONFLICT(product_id,url) DO UPDATE SET r2_key=excluded.r2_key, bytes=excluded.bytes,
        width=excluded.width, height=excluded.height, status='ok', error=NULL, fetched_at=excluded.fetched_at`)
      .bind(productId, rawUrl, cdn, finalKey, buf.byteLength, w, h, kstIso(), source || "runner"),
    env.DB.prepare(`UPDATE media_products SET has_image=1, updated_at=? WHERE product_id=?`).bind(kstIso(), productId),
  ]);
  return { ok: true, key: finalKey, bytes: buf.byteLength, w, h };
}

// ---------- 수집 ----------
async function ingest(env, body) {
  await ensureSchema(env);
  const runId = "run-" + Date.now();
  const products = body.products || [];
  const reviews = body.reviews || [];
  let saved = 0, imagesOk = 0, failed = 0, blocked = 0;
  const lim = Number(env.IMAGE_LIMIT_PER_INGEST || 60);
  const pending = [];

  for (const p of products) {
    const pid = String(p.product_id || p.id || "").trim();
    if (!/^\d{4,}$/.test(pid)) continue;
    await env.DB.prepare(`INSERT INTO media_products (product_id,name,price_krw,rating,review_count,source_url,source,updated_at)
      VALUES (?,?,?,?,?,?,?,?)
      ON CONFLICT(product_id) DO UPDATE SET name=COALESCE(excluded.name,media_products.name),
        price_krw=COALESCE(excluded.price_krw,media_products.price_krw),
        rating=COALESCE(excluded.rating,media_products.rating),
        review_count=COALESCE(excluded.review_count,media_products.review_count),
        source_url=COALESCE(excluded.source_url,media_products.source_url), updated_at=excluded.updated_at`)
      .bind(pid, p.name || null, p.price_krw || null, p.rating || null, p.review_count || null,
        p.source_url || `https://www.coupang.com/vp/products/${pid}`, p.source || "runner", kstIso()).run();
    saved += 1;
    if (p.image_url) pending.push([pid, p.image_url]);
  }
  for (const [pid, url] of pending.slice(0, lim)) {
    const r = await saveImage(env, pid, url, "runner");
    if (r.ok) imagesOk += 1;
    else { failed += 1; if (r.status === 403 || r.status === 429) blocked += 1; }
  }
  let reviewsSaved = 0;
  for (const rv of reviews.slice(0, 200)) {
    const pid = String(rv.product_id || "").trim();
    const text = String(rv.text || "").replace(/\s+/g, " ").trim().slice(0, 800);
    if (!pid || text.length < 10) continue;
    await env.DB.prepare(`INSERT INTO media_reviews (product_id,text,rating,created_at,source_url,collected_at)
      VALUES (?,?,?,?,?,?)`).bind(pid, text, rv.rating || null, rv.created_at || null,
      `https://www.coupang.com/vp/products/${pid}`, kstIso()).run();
    reviewsSaved += 1;
  }
  if (reviewsSaved) {
    const pids = [...new Set(reviews.map((r) => String(r.product_id)))];
    for (const pid of pids) {
      await env.DB.prepare(`UPDATE media_products SET review_state='reviews', updated_at=? WHERE product_id=?`).bind(kstIso(), pid).run();
    }
  }
  await env.DB.prepare(`INSERT INTO crawl_runs (id,started_at,kind,planned,fetched,images_saved,reviews_saved,blocked,errors,note)
    VALUES (?,?,?,?,?,?,?,?,?,?)`).bind(runId, kstIso(), body.kind || "ingest", products.length, saved, imagesOk,
    reviewsSaved, blocked, failed, JSON.stringify(body.run || {}).slice(0, 500)).run();
  return { ok: true, run: runId, products_saved: saved, images_saved: imagesOk, images_failed: failed,
    reviews_saved: reviewsSaved, image_queue_left: Math.max(0, pending.length - lim), ...(await stats(env)) };
}

async function plan(env, n) {
  await ensureSchema(env);
  const needImg = await env.DB.prepare(`SELECT p.product_id, p.name, p.review_state,
      (SELECT COUNT(*) FROM media_reviews r WHERE r.product_id=p.product_id) AS reviews
    FROM media_products p WHERE p.has_image=0 ORDER BY p.created_at DESC LIMIT ?`).bind(n).all();
  const needRev = await env.DB.prepare(`SELECT p.product_id, p.name FROM media_products p
    WHERE p.has_image=1 AND NOT EXISTS (SELECT 1 FROM media_reviews r WHERE r.product_id=p.product_id)
    ORDER BY p.review_count DESC NULLS LAST LIMIT ?`).bind(n).all();
  return { ok: true, need_image: needImg.results, need_reviews: needRev.results,
    hint: "러너: 페이지를 열어 og:image 와 상품평 상위 5개를 POST /api/ingest 로 보낸다" };
}

async function retryImages(env, n) {
  await ensureSchema(env);
  const rows = await env.DB.prepare(`SELECT product_id,url FROM media_images
    WHERE status!='ok' ORDER BY fetched_at DESC LIMIT ?`).bind(n).all();
  let ok = 0, blocked = 0;
  for (const r of rows.results) {
    const res = await saveImage(env, r.product_id, r.url, "cron-retry");
    if (res.ok) ok += 1; else if (res.status === 403 || res.status === 429) blocked += 1;
  }
  return { ok: true, tried: rows.results.length, saved: ok, blocked };
}

async function directCrawl(env, n) {
  await ensureSchema(env);
  const rows = await env.DB.prepare(`SELECT product_id FROM media_products WHERE has_image=0 LIMIT ?`).bind(n).all();
  const out = [];
  for (const r of rows.results) {
    const u = `https://www.coupang.com/vp/products/${r.product_id}`;
    const res = await fetch(u, { headers: { "User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9" } });
    const txt = await res.text();
    const og = (txt.match(/property=["']og:image["']\s+content=["']([^"']+)/) || [])[1];
    out.push({ product_id: r.product_id, status: res.status, og: !!og, denied: /Access Denied/.test(txt) });
    if (!res.ok) {
      await env.DB.prepare(`INSERT INTO crawl_errors (run_id,kind,url,status,detail,at) VALUES (?,?,?,?,?,?)`)
        .bind("direct", "product_page", u, res.status, txt.slice(0, 180), kstIso()).run();
    } else if (og) {
      await saveImage(env, r.product_id, og, "worker-direct");
    }
  }
  return { ok: true, tried: out.length, results: out };
}

async function tick(env, kind) {
  await ensureSchema(env);
  const r = await retryImages(env, Number(env.IMAGE_RETRY_PER_TICK || 40));
  const d = await directCrawl(env, Number(env.DIRECT_TRY_PER_TICK || 2));
  await env.DB.prepare(`INSERT INTO crawl_runs (id,started_at,kind,fetched,images_saved,blocked,errors,note)
    VALUES (?,?,?,?,?,?,?,?)`).bind("cron-" + Date.now(), kstIso(), kind, d.tried, r.saved, r.blocked,
    d.results.filter((x) => !x.status || x.status >= 400).length,
    `retry ${r.tried}→${r.saved} (blocked ${r.blocked}); direct ${d.tried}`).run();
}

async function reviewsOut(env, idsParam) {
  // 리뷰 원문을 공장(렌더 러너)이 직접 받아간다 — R2/D1 을 뒤지지 않고 한 번에.
  //   GET /api/reviews?ids=4286076,7869821820   (없으면 리뷰가 있는 상품 전체)
  await ensureSchema(env);
  const ids = String(idsParam || "").split(",").map((s) => s.trim()).filter(Boolean);
  let rows;
  if (ids.length) {
    const marks = ids.map(() => "?").join(",");
    rows = await env.DB.prepare(`SELECT product_id, text, rating, created_at FROM media_reviews
      WHERE product_id IN (${marks}) ORDER BY product_id, id`).bind(...ids).all();
  } else {
    rows = await env.DB.prepare(`SELECT product_id, text, rating, created_at FROM media_reviews
      ORDER BY product_id, id LIMIT 2000`).all();
  }
  const byProduct = {};
  for (const r of rows.results || []) {
    (byProduct[r.product_id] ||= []).push({ text: r.text, rating: r.rating, created_at: r.created_at });
  }
  return { ok: true, count: (rows.results || []).length, products: Object.keys(byProduct).length, by_product: byProduct };
}

async function stats(env) {
  await ensureSchema(env);
  const q = async (sql) => (await env.DB.prepare(sql).first()) || {};
  const total = await q(`SELECT COUNT(*) c FROM media_products`);
  const withImg = await q(`SELECT COUNT(*) c FROM media_products WHERE has_image=1`);
  const withRev = await q(`SELECT COUNT(*) c FROM media_products p WHERE EXISTS
      (SELECT 1 FROM media_reviews r WHERE r.product_id=p.product_id)`);
  const imgOk = await q(`SELECT COUNT(*) c, COALESCE(SUM(bytes),0) b FROM media_images WHERE status='ok'`);
  const revs = await q(`SELECT COUNT(*) c FROM media_reviews`);
  const today = await q(`SELECT COALESCE(SUM(images_saved),0) i, COALESCE(SUM(reviews_saved),0) r,
      COALESCE(SUM(blocked),0) b FROM crawl_runs WHERE started_at LIKE '${kstDay()}%'`);
  const last = await env.DB.prepare(`SELECT * FROM crawl_runs ORDER BY started_at DESC LIMIT 3`).all();
  return {
    ok: true, day: kstDay(),
    products: total.c || 0,
    products_with_image: withImg.c || 0,
    products_with_reviews: withRev.c || 0,
    images_in_r2: imgOk.c || 0, image_bytes: imgOk.b || 0,
    reviews: revs.c || 0,
    today_images: today.i || 0, today_reviews: today.r || 0, today_blocked: today.b || 0,
    recent_runs: last.results || [],
  };
}
