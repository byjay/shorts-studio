/**
 * 🏭 Shorts Studio — 자체 생산 공장 (Cloudflare Worker 안에서 도는 무한 생산 루프)
 *
 * 이 파일은 외부 예약 호출(GitHub Actions·cron-job.org·사람) 없이 Worker 자신의
 * 크론 트리거(scheduled)만으로 글 초안·쇼츠 대본·쿠팡 링크를 계속 만들어 쌓는다.
 *
 * 원칙
 *  1) 수집된 상품 메타데이터만 쓴다. 성능·효능·순위 같은 검증되지 않은 주장은 만들지 않는다.
 *  2) 쿠팡파트너스 Open API 키가 아직 없으므로 링크는 "검색 링크"로 만들고 note 에 상태를 남긴다.
 *     키가 발급되어 factory_products.target_url 이 채워지면 같은 슬러그가 실제 제휴 링크로 바뀐다.
 *  3) 만든 링크는 J-Hub(gisablog-dash) 의 links 테이블에 바로 적재해 go.codeb.app/<slug> 가
 *     즉시 열린다(Pages 재배포 불필요).
 */

export const DEFAULTS = {
  enabled: "1",            // 크론 생산 on/off
  per_tick_posts: "2",     // 틱당 글 초안
  per_tick_shorts: "2",    // 틱당 쇼츠 대본
  per_tick_links: "2",     // 틱당 단축링크
  category: "",            // 빈 값 = 전체 카테고리
  min_conversion_fit: "40",
  queue_hub: "1",          // J-Hub shorts_queue 에도 적재
  dispatch_github: "0",    // GitHub Actions factory.yml 디스패치(선택)
  max_products_per_day: "200",  // 하루 생산 틱 상한(24시간 무인 순환 기준)
};
const DISCLOSURE =
  "이 글은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받을 수 있습니다.";

export function kstIso(date) {
  const d = date || new Date();
  const k = new Date(d.getTime() + 9 * 3600 * 1000);
  return k.toISOString().replace("Z", "+09:00");
}

export function kstDay(date) {
  const d = date || new Date();
  return new Date(d.getTime() + 9 * 3600 * 1000).toISOString().slice(0, 10);
}

function fnv1a(value) {
  let h = 0x811c9dc5;
  for (let i = 0; i < value.length; i += 1) {
    h ^= value.charCodeAt(i);
    h = (h + ((h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24))) >>> 0;
  }
  return h.toString(16).padStart(8, "0");
}

function num(value, fallback) {
  const n = Number(value);
  return isFinite(n) ? n : fallback;
}

function krw(value) {
  const n = num(value, 0);
  return n > 0 ? n.toLocaleString("en-US") + "원" : "가격 미확인";
}

function clampText(value, max) {
  const s = String(value == null ? "" : value).replace(/\s+/g, " ").trim();
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}

/* ── 설정 ─────────────────────────────────────────────────────────────── */

export async function getSettings(env) {
  const out = { ...DEFAULTS };
  if (!env.DB) return out;
  const rows = await env.DB.prepare("SELECT key, value FROM factory_settings").all();
  for (const row of (rows && rows.results) || []) {
    if (row.key in out) out[row.key] = String(row.value);
  }
  return out;
}

const SETTING_KEYS = Object.keys(DEFAULTS);

export async function patchSettings(env, patch) {
  const applied = {};
  for (const key of SETTING_KEYS) {
    if (!(key in (patch || {}))) continue;
    let value = String(patch[key]).trim();
    if (key === "category") value = value.slice(0, 40);
    else if (key === "enabled" || key === "queue_hub" || key === "dispatch_github") {
      value = ["1", "true", "on", "yes"].includes(value.toLowerCase()) ? "1" : "0";
    } else {
      const limits = {
        per_tick_posts: [1, 6], per_tick_shorts: [1, 6], per_tick_links: [1, 6],
        min_conversion_fit: [0, 100], max_products_per_day: [24, 400],
      };
      const [lo, hi] = limits[key] || [0, 1e9];
      value = String(Math.min(hi, Math.max(lo, Math.round(num(value, num(DEFAULTS[key], 0))))));
    }
    await env.DB.prepare(
      "INSERT INTO factory_settings(key, value, updated_at) VALUES(?,?,?)" +
      " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at")
      .bind(key, value, kstIso()).run();
    applied[key] = value;
  }
  return applied;
}

/* ── 문장 만들기 (수집 데이터만 사용) ─────────────────────────────────── */

function slugFor(product) {
  const base = String(product.id || "").toLowerCase().replace(/[^a-z0-9]+/g, "");
  return `f-${base}-${fnv1a(String(product.name || product.id))}`.slice(0, 60);
}

function targetFor(product) {
  if (product.target_url) return { url: product.target_url, type: "affiliate" };
  const q = encodeURIComponent(String(product.name || product.category_name || "추천 상품"));
  return { url: `https://www.coupang.com/np/search?q=${q}`, type: "search" };
}

function blogDraft(product, shortUrl, linkType, imageUrl) {
  const name = clampText(product.name, 90);
  const cat = clampText(product.category_name || product.category || "상품", 20);
  const point = clampText(product.selling_point, 160) ||
    `${cat} 카테고리에서 가격대와 구성을 함께 보는 편이 좋습니다.`;
  const band = product.price_band_lo && product.price_band_hi
    ? `${krw(product.price_band_lo)} ~ ${krw(product.price_band_hi)}`
    : "가격대 정보 없음";
  const collected = String(product.collected_at || "").slice(0, 10) || kstDay();
  const variant = parseInt(fnv1a(name), 16) % 3;
  const openers = [
    `${cat}을(를) 살 때 목록만 훑고 고르면, 집에 오고 나서야 '왜 이걸 샀지' 싶어집니다. 그래서 기준을 먼저 정리했습니다.`,
    `${cat}은(는) 사는 순간보다 쓰는 한 달이 중요합니다. 고르는 순서만 바꿔도 후회가 줄어듭니다.`,
    `${cat} 고민은 대개 '어떤 걸 골라야 하나'보다 '무엇을 먼저 비교해야 하나'에서 막힙니다.`,
  ];
  const title = [
    `${name} — ${cat} 고르는 기준 3가지`,
    `${cat} 살 때 먼저 볼 것: ${name}`,
    `${name}, 왜 이 가격대인가 — ${cat} 비교 기준`,
  ][variant];

  return {
    title: clampText(title, 90),
    body: [
      `# ${clampText(title, 80)}`,
      "",
      openers[variant],
      "",
      `## 1. 이 상품이 어떤 자리에 있는지`,
      imageUrl ? `![${clampText(name, 60)}](${imageUrl})` : ``,
      `- 브랜드: ${clampText(product.brand || "표기 없음", 40)}`,
      `- 카테고리: ${cat}`,
      `- 표기 가격: ${krw(product.price_krw)}${product.discount_pct ? ` (할인 ${product.discount_pct}%)` : ""}`,
      `- 같은 카테고리 가격대: ${band}`,
      "",
      `## 2. 비교할 때 볼 포인트`,
      point,
      "",
      `## 3. 사기 전에 확인할 것`,
      `- 정확한 규격·구성은 판매 페이지 표기를 확인하세요. 이 글은 수집 시점(${collected}) 정보입니다.`,
      `- 가격과 재고는 수시로 바뀝니다. 결제 직전 금액을 다시 확인하세요.`,
      `- 반품·교환 조건은 판매자 고지가 기준입니다.`,
      "",
      `## 링크`,
      `- ${linkType === "affiliate" ? "제휴 링크" : "상품 검색 링크(제휴 키 발급 전)"}: ${shortUrl}`,
      "",
      `> ${DISCLOSURE}`,
      `> 가격·재고는 수집 시점(${collected}) 기준이며 지금과 다를 수 있습니다.`,
    ].join("\n"),
  };
}

function shortDraft(product, shortUrl) {
  const imageUrl = product.image_url || "";
  const name = clampText(product.name, 60);
  const cat = clampText(product.category_name || product.category || "상품", 16);
  const point = clampText(product.selling_point, 70) || `${cat} 고를 때 가격대부터 비교합니다.`;
  const price = krw(product.price_krw);
  const variant = parseInt(fnv1a(name + "s"), 16) % 2;
  const scenes = variant === 0 ? [
    { kind: "still", line: `${cat}, 가격만 보고 고르셨죠?`, onscreen: `${cat} 기준`, motion: "push_in" },
    { kind: "still", line: "한 달 뒤에 후회하는 이유가 있습니다.", onscreen: "사고 나서 후회", motion: "crash_zoom" },
    { kind: "still", line: point, onscreen: "먼저 볼 것", motion: "parallax_u" },
    { kind: "card", line: `${price}대, 확인해 보세요.`, onscreen: "지금 확인", motion: "pull_out" },
  ] : [
    { kind: "still", line: `${cat} 고르는 기준, 한 줄로 정리했습니다.`, onscreen: `${cat} 기준`, motion: "push_in" },
    { kind: "still", line: "스펙보다 먼저 볼 게 있습니다.", onscreen: "스펙보다 먼저", motion: "crash_zoom" },
    { kind: "still", line: point, onscreen: "비교 포인트", motion: "parallax_u" },
    { kind: "card", line: `${name} · ${price}`, onscreen: "링크는 고정 댓글", motion: "pull_out" },
  ];
  const lines = scenes.map((s) => s.line);
  return {
    title: clampText(`${cat} 고르는 기준 — ${name}`, 90),
    hook: lines[0],
    narration: lines.join(" "),
    cta: lines[lines.length - 1],
    scenes,
    notes: { short_url: shortUrl, source: "worker_factory", product_id: product.id,
      image_url: imageUrl || null, affiliate: Boolean(product.target_url) },
  };
}

/* ── J-Hub(gisablog-dash) 적재 ────────────────────────────────────────── */

async function hubPutLink(env, row) {
  if (!env.HUB_DB || !env.HUB_DB.prepare) return false;
  try {
    const now = kstIso();
    await env.HUB_DB.prepare(
      "INSERT INTO links(slug,label,target_url,category,product,platform,note,active,created_at,updated_at)" +
      " VALUES(?,?,?,?,?,?,?,1,?,?) ON CONFLICT(slug) DO UPDATE SET" +
      " label=excluded.label, target_url=excluded.target_url, category=excluded.category," +
      " product=excluded.product, platform=excluded.platform, note=excluded.note," +
      " active=1, updated_at=excluded.updated_at")
      .bind(row.slug, row.label, row.target_url, row.category, row.product,
            row.platform, row.note, now, now).run();
    return true;
  } catch (err) {
    return false;
  }
}

async function hubQueueShort(env, row) {
  if (!env.HUB_DB || !env.HUB_DB.prepare) return false;
  try {
    const now = kstIso();
    await env.HUB_DB.prepare(
      "INSERT INTO shorts_queue(ts,keyword,product_url,voice,quality,status,note,requested_at,updated_at)" +
      " VALUES(?,?,?,?,?,?,?,?,?)")
      .bind(now, row.keyword, row.product_url, "default", "1080p60", "queued",
            `worker_factory ${row.product_id}`, now, now).run();
    return true;
  } catch (err) {
    return false;
  }
}

async function hubSetSetting(env, key, value) {
  if (!env.HUB_DB || !env.HUB_DB.prepare) return false;
  try {
    await env.HUB_DB.prepare(
      "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value")
      .bind(key, String(value)).run();
    return true;
  } catch (err) {
    return false;
  }
}

/* ── 한 틱 생산 ───────────────────────────────────────────────────────── */

export async function factoryTick(env, opts) {
  const options = opts || {};
  const started = Date.now();
  if (!env.DB) return { ok: false, error: "db_missing" };
  const settings = await getSettings(env);
  const forced = Boolean(options.force);
  if (settings.enabled !== "1" && !forced) {
    return { ok: true, skipped: "disabled", settings };
  }

  const perPosts = num(options.posts, num(settings.per_tick_posts, 2));
  const perShorts = num(options.shorts, num(settings.per_tick_shorts, 2));
  const perLinks = num(options.links, num(settings.per_tick_links, 2));
  const minFit = num(settings.min_conversion_fit, 40);

  // 하루 상한 — 틱이 아무리 자주 돌아도 하루 생산량을 넘기지 않는다.
  const cap = num(settings.max_products_per_day, 60);
  const usedToday = await env.DB.prepare(
    "SELECT COUNT(*) AS n FROM factory_runs WHERE substr(tick_at,1,10)=?").bind(kstDay()).first();
  const runsToday = num(usedToday && usedToday.n, 0);
  if (!forced && runsToday >= cap) {
    return { ok: true, skipped: "daily_cap", runs_today: runsToday, cap };
  }

  const catFilter = settings.category ? " AND category=?" : "";
  const cutoff = kstIso(new Date(Date.now() - 2 * 3600 * 1000));
  // 실제 제휴 링크(target_url)가 있는 상품을 먼저 쓰고, 그 안에서 가장 오래 안 쓴 것부터 돌린다.
  // 2시간 안에 쓴 상품은 뒤로 밀어 같은 상품이 연속으로 나가지 않게 한다.
  const sql =
    "SELECT id, name, brand, category, category_name, price_krw, price_band_lo, price_band_hi," +
    " discount_pct, selling_point, commission_rate_pct, est_commission_krw, conversion_fit," +
    " source_query, collected_at, target_url, image_url FROM factory_products" +
    " WHERE conversion_fit >= ?" + catFilter +
    " ORDER BY (target_url IS NULL) ASC," +
    " CASE WHEN last_used_at IS NOT NULL AND last_used_at > ? THEN 1 ELSE 0 END ASC," +
    " COALESCE(last_used_at,'') ASC, used_count ASC, conversion_fit DESC, RANDOM() LIMIT ?";
  const args = [minFit];
  if (settings.category) args.push(settings.category);
  args.push(cutoff, Math.max(perPosts, perShorts, perLinks));
  const picked = await env.DB.prepare(sql).bind(...args).all();
  const products = (picked && picked.results) || [];
  if (!products.length) {
    await hubSetSetting(env, "autopilot_status", JSON.stringify({
      ok: false, reason: "no_products", at: kstIso(),
    }));
    return { ok: false, error: "no_products", hint: "factory_products 적재 필요(db/factory_products.sql)" };
  }

  const runId = `fr-${Date.now().toString(36)}`;
  const created = { posts: 0, shorts: 0, links: 0, hub_links: 0, hub_queue: 0 };
  const titles = [];

  for (let i = 0; i < products.length; i += 1) {
    const p = products[i];
    const slug = slugFor(p);
    const target = targetFor(p);
    const shortUrl = `https://go.codeb.app/${slug}`;
    const note = target.type === "affiliate"
      ? `가격 ${krw(p.price_krw)} · ${p.id} · 제휴링크`
      : `가격 ${krw(p.price_krw)} · ${p.id} · 파트너스 키 발급 전 검색링크`;

    if (i < perLinks) {
      await env.DB.prepare(
        "INSERT INTO factory_posts(id, product_id, kind, title, slug, body_md, short_url, status, channel, created_at, updated_at)" +
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)").bind(
        `${runId}-l${i}`, p.id, "link", clampText(p.name, 90), slug,
        target.url, shortUrl, "queued", "hub", kstIso(), kstIso()).run();
      const ok = await hubPutLink(env, {
        slug, label: clampText(p.name, 80), target_url: target.url,
        category: p.category, product: clampText(p.name, 60),
        platform: "coupang", note,
      });
      if (ok) created.hub_links += 1;
      created.links += 1;
    }

    if (i < perPosts) {
      const draft = blogDraft(p, shortUrl, target.type, p.image_url);
      const id = `${runId}-b${i}`;
      await env.DB.prepare(
        "INSERT INTO factory_posts(id, product_id, kind, title, slug, body_md, short_url, status, channel, created_at, updated_at)" +
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)").bind(
        id, p.id, "blog", draft.title, slug, draft.body, shortUrl, "scripted", "none",
        kstIso(), kstIso()).run();
      created.posts += 1;
      titles.push({ kind: "blog", title: draft.title, short_url: shortUrl });
    }

    if (i < perShorts) {
      const s = shortDraft(p, shortUrl);
      const id = `wn-${slug.replace(/^f-/, "")}`;
      await env.DB.prepare(
        "INSERT INTO shorts(id, title, angle, duration_s, hook, narration, cta, status, fingerprint," +
        " notes, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,datetime('now'))" +
        " ON CONFLICT(id) DO UPDATE SET title=excluded.title, narration=excluded.narration," +
        " notes=excluded.notes, updated_at=datetime('now')").bind(
        id, s.title, "worker-factory", 24.0, s.hook, s.narration, s.cta, "scripted",
        fnv1a(id + s.narration), JSON.stringify(s.notes).slice(0, 2000), kstIso()).run();
      await env.DB.prepare("DELETE FROM scenes WHERE short_id=?").bind(id).run();
      for (let k = 0; k < s.scenes.length; k += 1) {
        const sc = s.scenes[k];
        await env.DB.prepare(
          "INSERT OR REPLACE INTO scenes(short_id, idx, kind, asset, motion, line, onscreen)" +
          " VALUES(?,?,?,?,?,?,?)").bind(
          id, k, sc.kind, null, sc.motion, sc.line, sc.onscreen).run();
      }
      await env.DB.prepare(
        "INSERT INTO factory_posts(id, product_id, kind, title, slug, body_md, short_url, status, channel, created_at, updated_at)" +
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)").bind(
        `${runId}-s${i}`, p.id, "short", s.title, slug, s.narration, shortUrl, "scripted",
        "youtube", kstIso(), kstIso()).run();
      created.shorts += 1;
      titles.push({ kind: "short", title: s.title, short_url: shortUrl });

      if (settings.queue_hub === "1") {
        const q = await hubQueueShort(env, {
          keyword: clampText(p.name, 80), product_url: target.url, product_id: p.id,
        });
        if (q) created.hub_queue += 1;
      }
    }

    await env.DB.prepare(
      "UPDATE factory_products SET last_used_at=?, used_count=used_count+1 WHERE id=?")
      .bind(kstIso(), p.id).run();
  }

  const ms = Date.now() - started;
  await env.DB.prepare(
    "INSERT INTO factory_runs(id, tick_at, trigger, posts, shorts, links, hub_links, status, detail_json, ms)" +
    " VALUES(?,?,?,?,?,?,?,?,?,?)").bind(
    runId, kstIso(), forced ? "api" : "cron", created.posts, created.shorts, created.links,
    created.hub_links, "ok", JSON.stringify({ titles, products: products.length,
      settings: { enabled: settings.enabled, category: settings.category } }).slice(0, 4000), ms).run();

  await hubSetSetting(env, "autopilot_status", JSON.stringify({
    ok: true, at: kstIso(), run_id: runId, created, products: products.length,
    settings: { enabled: settings.enabled, per_tick_posts: settings.per_tick_posts,
      per_tick_shorts: settings.per_tick_shorts, per_tick_links: settings.per_tick_links },
  }));

  return { ok: true, run_id: runId, created, products: products.length, ms, titles };
}

/* ── 상태(대시보드·J-Hub 공용) ───────────────────────────────────────── */

export async function factoryStatus(env, opts) {
  const options = opts || {};
  if (!env.DB) return { ok: false, error: "db_missing" };
  const settings = await getSettings(env);
  const safe = async (sql, params) => {
    try {
      const r = await env.DB.prepare(sql).bind(...(params || [])).all();
      return (r && r.results) || [];
    } catch (err) { return []; }
  };
  const counts = await safe(
    "SELECT kind, status, COUNT(*) AS n FROM factory_posts GROUP BY kind, status");
  const totals = { blog: 0, short: 0, link: 0 };
  for (const row of counts) totals[row.kind] = (totals[row.kind] || 0) + num(row.n, 0);
  const today = await safe(
    "SELECT COALESCE(SUM(posts),0) AS posts, COALESCE(SUM(shorts),0) AS shorts," +
    " COALESCE(SUM(links),0) AS links, COUNT(*) AS ticks FROM factory_runs WHERE substr(tick_at,1,10)=?",
    [kstDay()]);
  const last = await safe("SELECT * FROM factory_runs ORDER BY tick_at DESC LIMIT 5");
  const products = await safe(
    "SELECT COUNT(*) AS n, SUM(CASE WHEN last_used_at IS NULL THEN 1 ELSE 0 END) AS unused FROM factory_products");
  const recent = await safe(
    "SELECT id, kind, title, short_url, status, created_at FROM factory_posts ORDER BY created_at DESC LIMIT ?",
    [num(options.recent, 12)]);

  const base = {
    ok: true,
    at: kstIso(),
    settings,
    totals,
    products: products[0] || { n: 0, unused: 0 },
    today: today[0] || { posts: 0, shorts: 0, links: 0, ticks: 0 },
    last_runs: last,
    recent,
    hub: { bound: Boolean(env.HUB_DB) },
    cron: options.cron || "",
  };
  if (options.public) {
    // 공개(읽기 전용) 응답 — 비밀·토큰·내부 설정값을 그대로 내보내지 않는다.
    return {
      ok: true, at: base.at,
      enabled: settings.enabled === "1",
      totals: base.totals,
      today: base.today,
      products: base.products,
      last_run: last[0] || null,
      cron: base.cron,
    };
  }
  return base;
}
