/**
 * ⚙️ shorts-ops — 무인 운영 큐 워커 (블로그 발행 트리거·댓글/시장 감시·일일 리포트)
 *
 * Cloudflare Cron 이 큐를 만들고 상태를 남긴다. 실제 발행·수집은 기존 도구(work/gisa_blog_auto, publish_all.py)나
 * 러너가 이 큐를 가져가 수행한다. 못 하는 일은 'blocked' + 이유로 정직하게 남긴다.
 *
 * Cron: 매시 05분 — 블로그 작업 생성(하루 2편 목표) · 유튜브/댓글 감시 작업 생성 · 자사 블로그 발행 확인 · 일일 집계
 */

const KST = 9 * 3600 * 1000;
const day = () => new Date(Date.now() + KST).toISOString().slice(0, 10);
const iso = () => new Date(Date.now() + KST).toISOString().replace("Z", "+09:00");

const BLOG_TOPICS = ["주방세제", "캡슐세탁세제", "무선청소기", "보조배터리", "에어프라이어",
  "선크림", "배변패드", "물티슈", "텀블러", "가습기"];

export default {
  async scheduled(event, env, ctx) { ctx.waitUntil(tick(env)); },
  async fetch(request, env) {
    const url = new URL(request.url);
    const token = (request.headers.get("authorization") || "").replace(/^Bearer\s+/i, "") || url.searchParams.get("token");
    if (url.pathname !== "/health" && token !== env.ADMIN_TOKEN) return j({ ok: false, error: "unauthorized" }, 401);
    try {
      if (url.pathname === "/health") return j({ ok: true, service: "shorts-ops" });
      if (url.pathname === "/api/stats") return j(await stats(env));
      if (url.pathname === "/api/jobs") return j(await listJobs(env, url.searchParams.get("kind"), Number(url.searchParams.get("n") || 20)));
      if (url.pathname === "/api/jobs/claim") return j(await claim(env, await body(request)));
      if (url.pathname === "/api/jobs/done") return j(await done(env, await body(request)));
      if (url.pathname === "/api/tick") return j(await tick(env));
      return j({ ok: false, error: "not_found" }, 404);
    } catch (e) { return j({ ok: false, error: String(e && e.stack || e) }, 500); }
  },
};

function j(o, s = 200) { return new Response(JSON.stringify(o, null, 1), { status: s, headers: { "content-type": "application/json; charset=utf-8" } }); }
async function body(r) { try { return await r.json(); } catch { return {}; } }

const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS ops_jobs (
     id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, payload TEXT, status TEXT NOT NULL DEFAULT 'pending',
     created_at TEXT, picked_at TEXT, done_at TEXT, result TEXT, priority INTEGER NOT NULL DEFAULT 50, day TEXT)`,
  `CREATE INDEX IF NOT EXISTS ops_jobs_pick ON ops_jobs(status, priority, id)`,
  `CREATE TABLE IF NOT EXISTS ops_daily (
     day TEXT NOT NULL, kind TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, note TEXT,
     PRIMARY KEY (day, kind))`,
];

let ready = false;
async function ensure(env) {
  if (ready) return;
  await env.DB.batch(SCHEMA.map((s) => env.DB.prepare(s)));
  for (const sql of ["ALTER TABLE ops_jobs ADD COLUMN day TEXT",
                     "ALTER TABLE ops_jobs ADD COLUMN priority INTEGER NOT NULL DEFAULT 50",
                     "ALTER TABLE ops_jobs ADD COLUMN result TEXT"]) {
    try { await env.DB.prepare(sql).run(); } catch (e) { /* 이미 있음 */ }
  }
  ready = true;
}

async function addJob(env, kind, payload, priority = 50) {
  const exists = await env.DB.prepare(`SELECT 1 FROM ops_jobs WHERE kind=? AND day=? AND status IN ('pending','claimed') LIMIT 1`)
    .bind(kind, day()).first();
  if (exists) return 0;
  await env.DB.prepare(`INSERT INTO ops_jobs (kind,payload,status,created_at,priority,day) VALUES (?,?, 'pending', ?,?,?)`)
    .bind(kind, JSON.stringify(payload || {}), iso(), priority, day()).run();
  return 1;
}

async function tick(env) {
  await ensure(env);
  const created = [];
  const blogToday = await env.DB.prepare(`SELECT COUNT(*) c FROM ops_jobs WHERE kind='blog_post' AND day=?`).bind(day()).first();
  if ((blogToday.c || 0) < 2) {
    const topic = BLOG_TOPICS[Number(day().replace(/-/g, "")) % BLOG_TOPICS.length];
    created.push(await addJob(env, "blog_post", { topic, target: "gisablog.pages.dev", note: "work/gisa_blog_auto/hub_daily.py --publish" }, 70));
  }
  created.push(await addJob(env, "shorts_publish", { channels: 7, note: "publish_all.py 로 게이트 통과분 발행" }, 60));
  const yt = env.YT_API_KEY ? await addJob(env, "youtube_stats", { channels: 2 }, 40)
    : await addJob(env, "youtube_stats", { blocked: "no_api_key" }, 40);
  created.push(yt);
  created.push(await addJob(env, "comment_scan", { blocked: env.YT_API_KEY ? "" : "no_api_key" }, 30));

  let blog = null;
  try {
    const r = await fetch("https://gisablog.pages.dev/blog/", { headers: { "User-Agent": "Mozilla/5.0 shorts-ops" }, cf: { cacheTtl: 60 } });
    const t = await r.text();
    blog = { status: r.status, todayMentions: (t.match(new RegExp(day(), "g")) || []).length, bytes: t.length };
  } catch (e) { blog = { error: String(e).slice(0, 120) }; }

  const counts = await env.DB.prepare(`SELECT status, COUNT(*) c FROM ops_jobs WHERE day=? GROUP BY status`).bind(day()).all();
  await env.DB.prepare(`INSERT INTO ops_daily (day,kind,n,note) VALUES (?,?,?,?)
    ON CONFLICT(day,kind) DO UPDATE SET n=excluded.n, note=excluded.note`)
    .bind(day(), "tick", 1, JSON.stringify({ created, blog }).slice(0, 600)).run();
  return { ok: true, day: day(), created: created.filter(Boolean).length, jobs: counts.results, blog };
}

async function listJobs(env, kind, n) {
  await ensure(env);
  const rows = kind
    ? await env.DB.prepare(`SELECT * FROM ops_jobs WHERE status='pending' AND kind=? ORDER BY priority DESC, id LIMIT ?`).bind(kind, n).all()
    : await env.DB.prepare(`SELECT * FROM ops_jobs WHERE status='pending' ORDER BY priority DESC, id LIMIT ?`).bind(n).all();
  return { ok: true, jobs: rows.results };
}

async function claim(env, b) {
  await ensure(env);
  const r = await env.DB.prepare(`UPDATE ops_jobs SET status='claimed', picked_at=? WHERE id=? AND status='pending'`)
    .bind(iso(), Number(b.id)).run();
  return { ok: (r.meta?.changes || 0) === 1 };
}

async function done(env, b) {
  await ensure(env);
  await env.DB.prepare(`UPDATE ops_jobs SET status=?, done_at=?, result=? WHERE id=?`)
    .bind(b.error ? "failed" : "done", iso(), String(b.result || b.error || "").slice(0, 500), Number(b.id)).run();
  return { ok: true };
}

async function stats(env) {
  await ensure(env);
  const q = async (sql, ...a) => (await env.DB.prepare(sql).bind(...a).all());
  const byStatus = await q(`SELECT kind, status, COUNT(*) c FROM ops_jobs WHERE day=? GROUP BY kind, status`, day());
  const recent = await q(`SELECT day, kind, n, note FROM ops_daily ORDER BY day DESC LIMIT 3`);
  return { ok: true, day: day(), jobs: byStatus.results, daily: recent.results,
    note: "발행·수집 실행은 러너가 큐를 가져가 수행한다. API 키 없으면 blocked 로 남긴다." };
}
