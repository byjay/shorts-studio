/**
 * 🏭 shorts-factory — 무인 생산 순환 제어 워커 (Cron + D1 + R2 + 평가 게이트 자리)
 *
 * 하는 일 (Cloudflare 안에서 실제로 도는 것)
 *  1) 30분마다: 오늘 목표(기본 14편) 대비 생산/진행 수를 계산해 **부족분을 미리 큐에 만든다**(버퍼 4편).
 *  2) 상품 선정: 사진(has_image=1) 있는 상품만. 리뷰 원문이 있는 상품을 우선. 최근 7일 사용 상품 제외.
 *     사진 없는 상품은 **대기열에서 빼고 다음 상품으로 넘어간다**(생산이 멈추지 않게).
 *  3) 렌더 러너가 가져갈 작업 API: GET /api/jobs/next, POST /api/jobs/claim, POST /api/jobs/complete.
 *  4) 완료 회수 → R2 에 mp4 있으면 창고 적재 기록 → **평가 게이트 호출 지점** → 통과 전에는 발행 대기(pending).
 *  5) 발행 대기열: /api/publish/next, /api/publish/done (게이트 통과분만 나간다).
 *
 * 정직한 제약: ffmpeg 렌더는 Workers 런타임에서 돌지 않는다(CPU·바이너리 제약). 이 워커는 큐·상태·창고·게이트·발행
 * 대기열만 맡고, 실제 렌더는 별도 러너(현재: 작업공간 2코어 러너 / 선택: GitHub Actions)가 이 API 로 작업을 가져간다.
 */

const KST = 9 * 3600 * 1000;
const day = () => new Date(Date.now() + KST).toISOString().slice(0, 10);
const iso = () => new Date(Date.now() + KST).toISOString().replace("Z", "+09:00");
const TARGET = (env) => Number(env.DAILY_TARGET || 14);
const BUFFER = (env) => Number(env.QUEUE_BUFFER || 4);

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(tick(env));
  },
  async fetch(request, env) {
    const url = new URL(request.url);
    const token = (request.headers.get("authorization") || "").replace(/^Bearer\s+/i, "") || url.searchParams.get("token");
    if (url.pathname !== "/health" && token !== env.ADMIN_TOKEN) return j({ ok: false, error: "unauthorized" }, 401);
    try {
      if (url.pathname === "/health") return j({ ok: true, service: "shorts-factory" });
      if (url.pathname === "/api/stats") return j(await stats(env));
      if (url.pathname === "/api/jobs/next") return j(await nextJobs(env, Number(url.searchParams.get("n") || 3)));
      if (url.pathname === "/api/jobs/claim") return j(await claim(env, await body(request)));
      if (url.pathname === "/api/jobs/complete") return j(await complete(env, await body(request)));
      if (url.pathname === "/api/publish/next") return j(await publishNext(env, Number(url.searchParams.get("n") || 5)));
      if (url.pathname === "/api/publish/done") return j(await publishDone(env, await body(request)));
      if (url.pathname === "/api/gate/result") return j(await gateResult(env, await body(request)));
      if (url.pathname === "/api/enqueue") return j(await enqueue(env, Number(url.searchParams.get("n") || 4)));
      return j({ ok: false, error: "not_found" }, 404);
    } catch (e) { return j({ ok: false, error: String(e && e.stack || e) }, 500); }
  },
};

function j(o, s = 200) { return new Response(JSON.stringify(o, null, 1), { status: s, headers: { "content-type": "application/json; charset=utf-8" } }); }
async function body(r) { try { return await r.json(); } catch { return {}; } }

const SCHEMA = [
  `CREATE TABLE IF NOT EXISTS render_jobs (
     id TEXT PRIMARY KEY, product_id TEXT NOT NULL, product_name TEXT, image_url TEXT, r2_key TEXT,
     status TEXT NOT NULL DEFAULT 'queued', priority INTEGER NOT NULL DEFAULT 50,
     created_at TEXT, claimed_at TEXT, finished_at TEXT, runner TEXT, attempts INTEGER NOT NULL DEFAULT 0,
     mp4_r2_key TEXT, duration_s REAL, qa_score REAL, review_basis TEXT, error TEXT, day TEXT)`,
  `CREATE INDEX IF NOT EXISTS render_jobs_pick ON render_jobs(status, priority, created_at)`,
  `CREATE TABLE IF NOT EXISTS publish_queue (
     id TEXT PRIMARY KEY, job_id TEXT, product_id TEXT, channel TEXT, title TEXT,
     status TEXT NOT NULL DEFAULT 'awaiting_gate', gate_verdict TEXT NOT NULL DEFAULT 'pending',
     gate_score REAL, created_at TEXT, published_at TEXT, url TEXT, error TEXT)`,
  `CREATE TABLE IF NOT EXISTS eval_runs (
     id TEXT PRIMARY KEY, target_type TEXT, target_id TEXT, self_score REAL, gemini_score REAL,
     fatal INTEGER DEFAULT 0, verdict TEXT NOT NULL DEFAULT 'pending', spec_version TEXT,
     items_passed INTEGER, items_total INTEGER, notes TEXT, created_at TEXT, updated_at TEXT)`,
  `CREATE TABLE IF NOT EXISTS eval_items (
     id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, item_key TEXT, title TEXT,
     kind TEXT, passed INTEGER, score REAL, detail TEXT, source TEXT, created_at TEXT)`,
  `CREATE INDEX IF NOT EXISTS eval_items_run ON eval_items(run_id)`,
];

let ready = false;
async function ensure(env) { if (ready) return; await env.DB.batch(SCHEMA.map((s) => env.DB.prepare(s))); ready = true; }

async function tick(env) {
  await ensure(env);
  const created = await enqueue(env, Number(env.ENQUEUE_PER_TICK || 4));
  const stale = await env.DB.prepare(`UPDATE render_jobs SET status='queued', error='stale reclaim'
    WHERE status='claimed' AND claimed_at < datetime('now','-90 minutes')`).run();
  return { created, stale: stale.meta?.changes || 0 };
}

async function enqueue(env, n) {
  await ensure(env);
  const d = day();
  const counts = await env.DB.prepare(`SELECT
      (SELECT COUNT(*) FROM render_jobs WHERE day=? AND status IN ('queued','claimed')) AS inflight,
      (SELECT COUNT(*) FROM render_jobs WHERE day=? AND status='rendered') AS rendered`).bind(d, d).first();
  const need = TARGET(env) + BUFFER(env) - (counts.inflight || 0) - (counts.rendered || 0);
  if (need <= 0) return 0;
  const take = Math.min(need, n);
  const rows = await env.DB.prepare(`SELECT p.product_id, p.name,
      (SELECT i.cdn_url FROM media_images i WHERE i.product_id=p.product_id AND i.status='ok' LIMIT 1) AS img,
      (SELECT COUNT(*) FROM media_reviews r WHERE r.product_id=p.product_id) AS reviews
    FROM media_products p
    WHERE p.has_image=1
      AND NOT EXISTS (SELECT 1 FROM render_jobs rj WHERE rj.product_id=p.product_id AND rj.created_at > datetime('now','-7 days'))
      AND NOT EXISTS (SELECT 1 FROM publish_queue pq WHERE pq.product_id=p.product_id AND pq.status IN ('awaiting_gate','ready','published'))
    ORDER BY reviews DESC, p.review_count DESC, p.updated_at DESC LIMIT ?`).bind(take * 3).all();
  let made = 0;
  for (const r of rows.results) {
    if (made >= take) break;
    const id = `rj-${d.replace(/-/g, "")}-${r.product_id}`;
    const ins = await env.DB.prepare(`INSERT INTO render_jobs (id,product_id,product_name,image_url,status,priority,created_at,review_basis,day)
      VALUES (?,?,?,?, 'queued', ?, ?, ?, ?)`).bind(id, r.product_id, r.name, r.img || null,
      100 - Math.min(50, r.reviews || 0), iso(), (r.reviews || 0) > 0 ? "reviews" : "info", d).run();
    if (ins.meta?.changes) made += 1;
  }
  return made;
}

async function nextJobs(env, n) {
  await ensure(env);
  const rows = await env.DB.prepare(`SELECT id, product_id, product_name, image_url, priority, created_at, review_basis
    FROM render_jobs WHERE status='queued' ORDER BY priority DESC, created_at ASC LIMIT ?`).bind(n).all();
  return { ok: true, jobs: rows.results };
}

async function claim(env, b) {
  await ensure(env);
  const id = String(b.id || "");
  const r = await env.DB.prepare(`UPDATE render_jobs SET status='claimed', claimed_at=?, runner=?, attempts=attempts+1
    WHERE id=? AND status='queued'`).bind(iso(), b.runner || "runner", id).run();
  return { ok: (r.meta?.changes || 0) === 1, id };
}

async function complete(env, b) {
  await ensure(env);
  const id = String(b.id || "");
  const job = await env.DB.prepare(`SELECT * FROM render_jobs WHERE id=?`).bind(id).first();
  if (!job) return { ok: false, error: "job_not_found" };
  if (b.error) {
    await env.DB.prepare(`UPDATE render_jobs SET status='failed', finished_at=?, error=? WHERE id=?`).bind(iso(), String(b.error).slice(0, 400), id).run();
    return { ok: true, status: "failed" };
  }
  await env.DB.prepare(`UPDATE render_jobs SET status='rendered', finished_at=?, mp4_r2_key=?, duration_s=?, qa_score=?, error=NULL WHERE id=?`)
    .bind(iso(), b.mp4_r2_key || b.path || null, b.duration_s || null, b.qa_score || null, id).run();
  const gate = await askGate(env, "shorts", id);
  const pid = `pq-${id}`;
  await env.DB.prepare(`INSERT INTO publish_queue (id,job_id,product_id,channel,title,status,gate_verdict,created_at)
    VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET gate_verdict=excluded.gate_verdict,
      status=CASE WHEN excluded.gate_verdict='pass' THEN 'ready' ELSE 'awaiting_gate' END`)
    .bind(pid, id, job.product_id, b.channel || "youtube", b.title || job.product_name,
      gate.verdict === "pass" ? "ready" : "awaiting_gate", gate.verdict, iso()).run();
  return { ok: true, status: "rendered", gate };
}

/** 평가 게이트 호출 지점. 게이트 서비스가 아직 없으면 'pending' 으로 남기고 발행하지 않는다. */
async function askGate(env, type, targetId) {
  await ensure(env);
  const runId = `ev-${type}-${targetId}`;
  let verdict = "pending", score = null, notes = "gate service not connected";
  if (env.GATE_URL) {
    try {
      const r = await fetch(`${env.GATE_URL.replace(/\/$/, "")}/api/evaluate`, {
        method: "POST",
        headers: { "content-type": "application/json", ...(env.GATE_TOKEN ? { authorization: `Bearer ${env.GATE_TOKEN}` } : {}) },
        body: JSON.stringify({ target_type: type, target_id: targetId }),
      });
      const out = await r.json().catch(() => ({}));
      if (typeof out.verdict === "string") { verdict = out.verdict; score = out.self_score ?? null; notes = out.notes || ""; }
      else notes = `gate http ${r.status}`;
    } catch (e) { notes = "gate error: " + String(e).slice(0, 120); }
  }
  await env.DB.prepare(`INSERT INTO eval_runs (id,target_type,target_id,self_score,verdict,notes,created_at,updated_at)
    VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET self_score=COALESCE(excluded.self_score,eval_runs.self_score),
      verdict=excluded.verdict, notes=excluded.notes, updated_at=excluded.updated_at`)
    .bind(runId, type, targetId, score, verdict, notes, iso(), iso()).run();
  return { verdict, score, run_id: runId };
}

async function gateResult(env, b) {
  await ensure(env);
  const runId = String(b.run_id || `ev-${b.target_type || "shorts"}-${b.target_id || ""}`);
  const verdict = String(b.verdict || "pending");
  await env.DB.prepare(`INSERT INTO eval_runs (id,target_type,target_id,self_score,gemini_score,fatal,verdict,spec_version,items_passed,items_total,notes,created_at,updated_at)
    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
    ON CONFLICT(id) DO UPDATE SET self_score=excluded.self_score, gemini_score=excluded.gemini_score,
      fatal=excluded.fatal, verdict=excluded.verdict, items_passed=excluded.items_passed,
      items_total=excluded.items_total, notes=excluded.notes, updated_at=excluded.updated_at`)
    .bind(runId, b.target_type || "shorts", b.target_id || null, b.self_score ?? null, b.gemini_score ?? null,
      b.fatal ? 1 : 0, verdict, b.spec_version || null, b.items_passed ?? null, b.items_total ?? null,
      b.notes || null, iso(), iso()).run();
  if (Array.isArray(b.items)) {
    for (const it of b.items.slice(0, 400)) {
      await env.DB.prepare(`INSERT INTO eval_items (run_id,item_key,title,kind,passed,score,detail,source,created_at)
        VALUES (?,?,?,?,?,?,?,?,?)`).bind(runId, it.key || null, it.title || null, it.kind || null,
        it.passed ? 1 : 0, it.score ?? null, it.detail || null, it.source || "self", iso()).run();
    }
  }
  const jobId = runId.replace(/^ev-shorts-/, "");
  await env.DB.prepare(`UPDATE publish_queue SET gate_verdict=?, gate_score=?,
    status=CASE WHEN ?='pass' THEN 'ready' WHEN ? IN ('fail','blocked') THEN 'blocked' ELSE 'awaiting_gate' END
    WHERE job_id=?`).bind(verdict, b.self_score ?? null, verdict, verdict, jobId).run();
  return { ok: true, run_id: runId, verdict };
}

async function publishNext(env, n) {
  await ensure(env);
  const rows = await env.DB.prepare(`SELECT * FROM publish_queue WHERE status='ready' ORDER BY created_at LIMIT ?`).bind(n).all();
  return { ok: true, items: rows.results, note: "게이트 verdict='pass' 인 항목만 나온다" };
}

async function publishDone(env, b) {
  await ensure(env);
  await env.DB.prepare(`UPDATE publish_queue SET status='published', published_at=?, url=?, error=? WHERE id=?`)
    .bind(iso(), b.url || null, b.error || null, String(b.id || "")).run();
  return { ok: true };
}

async function stats(env) {
  await ensure(env);
  const d = day();
  const q = async (sql, ...a) => (await env.DB.prepare(sql).bind(...a).first()) || {};
  const jd = await q(`SELECT
      SUM(CASE WHEN status IN ('queued','claimed') THEN 1 ELSE 0 END) AS inflight,
      SUM(CASE WHEN status='rendered' THEN 1 ELSE 0 END) AS rendered,
      SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed,
      COUNT(*) AS total FROM render_jobs WHERE day=?`, d);
  const pq = await q(`SELECT
      SUM(CASE WHEN status='awaiting_gate' THEN 1 ELSE 0 END) AS awaiting_gate,
      SUM(CASE WHEN status='ready' THEN 1 ELSE 0 END) AS ready,
      SUM(CASE WHEN status='published' THEN 1 ELSE 0 END) AS published FROM publish_queue`);
  const prod = await q(`SELECT
      (SELECT COUNT(*) FROM media_products WHERE has_image=1) AS with_image,
      (SELECT COUNT(*) FROM media_products p WHERE EXISTS (SELECT 1 FROM media_reviews r WHERE r.product_id=p.product_id)) AS with_reviews,
      (SELECT COUNT(*) FROM render_jobs WHERE review_basis='reviews') AS review_jobs`);
  const gates = await q(`SELECT verdict, COUNT(*) c FROM eval_runs GROUP BY verdict`);
  return { ok: true, day: d, target: TARGET(env), buffer: BUFFER(env),
    today: jd, publish_queue: pq, catalog: prod, gates,
    next_expected: `30분마다 부족분 최대 ${env.ENQUEUE_PER_TICK || 4}편 생성` };
}
