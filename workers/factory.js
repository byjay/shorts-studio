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
    if (url.pathname === "/api/overview") return j(await overview(env));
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
      if (url.pathname === "/api/ai/status") return j(aiStatus(env));
      if (url.pathname === "/api/ai/score") return j(await aiScore(env, await body(request)));
      if (url.pathname === "/api/ai/script") return j(await aiScript(env, await body(request)));
      if (url.pathname === "/api/ai/analyze") return j(await aiAnalyze(env, await body(request)));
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
     mp4_r2_key TEXT, duration_s REAL, qa_score REAL, review_basis TEXT, voice_provider TEXT, error TEXT, day TEXT,
     script TEXT, hook TEXT, cta TEXT)`,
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
async function ensure(env) {
  if (ready) return;
  await env.DB.batch(SCHEMA.map((s) => env.DB.prepare(s)));
  // 2026-12-02 추가 컬럼 — 이미 있는 표에도 붙인다(있으면 무시).
  for (const sql of ["ALTER TABLE render_jobs ADD COLUMN script TEXT",
                     "ALTER TABLE render_jobs ADD COLUMN hook TEXT",
                     "ALTER TABLE render_jobs ADD COLUMN cta TEXT"]) {
    try { await env.DB.prepare(sql).run(); } catch (e) { /* 이미 있음 */ }
  }
  ready = true;
}

async function tick(env) {
  await ensure(env);
  const created = await enqueue(env, Number(env.ENQUEUE_PER_TICK || 4));
  // 2026-12-04: claimed_at 은 '…T07:19:02+09:00'(KST ISO), datetime('now') 는 '… 21:18:08'(UTC, 공백).
  // 문자열로 비교하면 같은 날짜에서 'T' > ' ' 라 영원히 회수되지 않았다(rj-20261203-7920407663 이 24시간+ claimed).
  // datetime() 으로 둘 다 UTC 정규화해 비교한다.
  const stale = await env.DB.prepare(`UPDATE render_jobs SET status='queued', error='stale reclaim'
    WHERE status='claimed' AND datetime(claimed_at) < datetime('now','-90 minutes')`).run();
  // 이름 없는 상품 작업은 러너가 product_name_missing 으로 떨어뜨린다 — 큐에서 미리 정리한다.
  const nameless = await env.DB.prepare(`UPDATE render_jobs SET status='failed', error='product_name_missing', finished_at=?
    WHERE status='queued' AND (product_name IS NULL OR trim(product_name)='')`).bind(iso()).run();
  return { created, stale: stale.meta?.changes || 0, nameless: nameless.meta?.changes || 0 };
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
      AND p.name IS NOT NULL AND trim(p.name) <> ''
      AND NOT EXISTS (SELECT 1 FROM render_jobs rj WHERE rj.product_id=p.product_id AND datetime(rj.created_at) > datetime('now','-7 days'))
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
    FROM render_jobs WHERE status='queued' AND product_name IS NOT NULL AND trim(product_name) <> ''
    ORDER BY priority DESC, created_at ASC LIMIT ?`).bind(n).all();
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
  const voice = String(b.voice_provider || "");
  const cloneOk = /crispasr|elevenlabs|fishaudio/i.test(voice);
  if (env.VOICE_REQUIRED === "1" && voice && !cloneOk) {
    await env.DB.prepare(`UPDATE render_jobs SET status='failed', finished_at=?, error=? WHERE id=?`)
      .bind(iso(), `no_voice_clone:${voice} — AI 음성으로 대체하지 않음`, id).run();
    return { ok: true, status: "failed", error: "no_voice_clone", voice_provider: voice };
  }
  const script = String(b.script || "").slice(0, 4000);
  const hook = String(b.hook || "").slice(0, 300);
  const cta = String(b.cta || "").slice(0, 400);
  await env.DB.prepare(`UPDATE render_jobs SET status='rendered', finished_at=?, mp4_r2_key=?, duration_s=?, qa_score=?, voice_provider=?, error=NULL,
      script=COALESCE(NULLIF(?,''), script), hook=COALESCE(NULLIF(?,''), hook), cta=COALESCE(NULLIF(?,''), cta) WHERE id=?`)
    .bind(iso(), b.mp4_r2_key || b.path || null, b.duration_s || null, b.qa_score || null, voice || null,
      script, hook, cta, id).run();
  const gate = await askGate(env, "shorts", id, { job, payload: b });
  const pid = `pq-${id}`;
  await env.DB.prepare(`INSERT INTO publish_queue (id,job_id,product_id,channel,title,status,gate_verdict,gate_score,created_at,error)
    VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET gate_verdict=excluded.gate_verdict, gate_score=excluded.gate_score,
      error=excluded.error,
      status=CASE WHEN excluded.gate_verdict='pass' THEN 'ready' WHEN excluded.gate_verdict IN ('fail','blocked') THEN 'blocked' ELSE 'awaiting_gate' END`)
    .bind(pid, id, job.product_id, b.channel || "youtube", b.title || job.product_name,
      gate.verdict === "pass" ? "ready" : (gate.verdict === "fail" ? "blocked" : "awaiting_gate"),
      gate.verdict, gate.score ?? null, iso(), gateReason(gate.verdict, gate.notes)).run();
  return { ok: true, status: "rendered", gate };
}

// ---------------------------------------------------------------- 제미나이 군단
// 2026-12-02 실측(free tier, 키 5 × lite 모델 3): gemini-flash-lite-latest · gemini-3.5-flash-lite ·
// gemini-3.1-flash-lite 가 0.6초대에 응답. 2.5 계열은 404, flash(비-lite)는 503 혼잡.
const LITE_MODELS = ["gemini-flash-lite-latest", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"];
const GATE_PASS = 95.0;

function gkeys(env) {
  try {
    const o = JSON.parse(env.GEMINI_KEYS || "{}");
    return Object.entries(o).filter(([k, v]) => String(k).includes("@") && v);
  } catch { return []; }
}
function maskAcct(a) {
  const [l, d] = String(a).split("@");
  return d ? `${l.slice(0, 2)}***${l.slice(-2)}@${d}` : "***";
}

/** 키·모델을 돌며 첫 성공을 돌려준다. 무엇이 답했는지 그대로 남긴다(허위 금지). */
async function gemini(env, prompt, opts = {}) {
  const keys = gkeys(env);
  if (!keys.length) return { ok: false, error: "no_key" };
  const models = opts.models || LITE_MODELS;
  const budget = Math.min(opts.tries || 6, keys.length * 2);
  const t0 = Date.now();
  let last = { ok: false, error: "no_attempt" };
  for (let i = 0; i < budget; i++) {
    const [acct, key] = keys[i % keys.length];
    const model = models[i % models.length];
    try {
      const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
        method: "POST",
        headers: { "content-type": "application/json", "x-goog-api-key": key },
        body: JSON.stringify({
          contents: [{ role: "user", parts: [{ text: prompt }] }],
          generationConfig: {
            temperature: opts.temperature ?? 0.2,
            maxOutputTokens: opts.maxTokens || 1200,
            ...(opts.json === false ? {} : { responseMimeType: "application/json" }),
          },
        }),
      });
      if (!r.ok) {
        last = { ok: false, status: r.status, model, account: maskAcct(acct), error: (await r.text()).slice(0, 160) };
        continue;
      }
      const d = await r.json();
      const text = ((d.candidates && d.candidates[0] && d.candidates[0].content && d.candidates[0].content.parts) || [])
        .map((p) => p.text || "").join("").trim();
      if (!text) { last = { ok: false, status: 0, model, account: maskAcct(acct), error: "empty" }; continue; }
      return { ok: true, text, model, account: maskAcct(acct), ms: Date.now() - t0 };
    } catch (e) {
      last = { ok: false, status: 0, model, account: maskAcct(acct), error: String(e).slice(0, 120) };
    }
  }
  return { ...last, ms: Date.now() - t0 };
}

function parseScore(text) {
  if (!text) return null;
  const m = String(text).match(/(?:점수|score)["'\s:：]{0,6}(\d{1,3}(?:\.\d)?)/i);
  if (!m) return null;
  const n = Number(m[1]);
  return n >= 0 && n <= 100 ? n : null;
}

function aiStatus(env) {
  const keys = gkeys(env);
  return { ok: true, keys: keys.length, accounts: keys.map(([k]) => maskAcct(k)),
    models: LITE_MODELS, gate_pass: GATE_PASS, at: iso() };
}

/** 서버(워커) 안에서 도는 대본 생성 — 러너 없이도 Cloudflare 만으로 대본이 나온다. */
async function aiScript(env, b) {
  const product = b.product || {};
  const reviews = (b.reviews || []).slice(0, 8).map((t) => `- ${String(t).slice(0, 200)}`).join("\n");
  const prompt = [
    "너는 한국 쿠팡 쇼핑 쇼츠 대본 작가다. 아래 상품을 리뷰 기반 4단(hook·pros·pick·cta) 28초 대본으로 쓴다.",
    "말은 해요체 구어체, 첫 1초에 상품명·용도가 보이게. 리뷰에 없는 사실은 만들지 않는다.",
    "출력은 JSON 하나: {\"beats\":[{\"id\":\"hook\",\"seconds\":5,\"text\":\"...\"},{\"id\":\"pros\",\"seconds\":9,\"text\":\"...\"},{\"id\":\"pick\",\"seconds\":8,\"text\":\"...\"},{\"id\":\"cta\",\"seconds\":6,\"text\":\"...\"}]}",
    "",
    `[상품] ${product.name || ""} / ${product.price_krw || 0}원`,
    `[리뷰 원문 ${(b.reviews || []).length}건]`,
    reviews || "(리뷰 없음 — 상품 정보만으로 쓰고 '리뷰에서' 같은 말은 쓰지 않는다)",
  ].join("\n");
  const r = await gemini(env, prompt, { json: true, temperature: 0.6, maxTokens: 1600 });
  if (!r.ok) return { ok: false, ...r };
  let beats = [];
  try { beats = JSON.parse(r.text).beats || []; } catch { return { ok: false, error: "parse", raw: r.text.slice(0, 300), model: r.model }; }
  return { ok: beats.length >= 4, beats, model: r.model, account: r.account, ms: r.ms };
}

/** 블로그·쇼츠 역분석 — 리뷰에서 소제목·후킹·구매자 질문을 뽑는다. */
async function aiAnalyze(env, b) {
  const prompt = [
    "다음 쿠팡 상품과 실제 구매 리뷰로 ①블로그 검색 유입 소제목 5개 ②쇼츠 후킹 3개",
    "③구매자 질문 5개 ④경쟁 상위글 대비 차별점 3개를 뽑아라. 리뷰에 없는 사실은 '근거 없음'으로 표시한다.",
    "JSON 하나: {\"blog_subheads\":[],\"hooks\":[],\"buyer_questions\":[],\"differentiators\":[],\"evidence_gaps\":[]}",
    "",
    `[상품] ${JSON.stringify(b.product || {})}`,
    `[리뷰 ${(b.reviews || []).length}건]`,
    (b.reviews || []).slice(0, 8).map((t) => `- ${String(t).slice(0, 200)}`).join("\n") || "(없음)",
  ].join("\n");
  const r = await gemini(env, prompt, { json: true, temperature: 0.4, maxTokens: 1800 });
  return r.ok ? { ok: true, ...JSON.parse(r.text || "{}"), model: r.model, account: r.account, ms: r.ms }
    : { ok: false, ...r };
}

/** 단건 채점 API — 대본·실측을 받아 95점 게이트 결과만 돌려준다(DB 기록 없음). */
async function aiScore(env, b) {
  const r = await aiGate(env, b.job || {}, b);
  return { ok: r.verdict !== "pending", ...r, at: iso() };
}

/** 워커 안에서 도는 95점 게이트 — 대본·실측을 제미나이에 주고 점수를 받는다. */
async function aiGate(env, job, b) {
  const script = String(b.script || job.script || "").slice(0, 1600);
  const hook = String(b.hook || job.hook || "");
  const cta = String(b.cta || job.cta || "");
  const facts = b.facts || (b.width ? { width: b.width, height: b.height, duration_s: b.duration_s,
    photo_source: b.photo_source, qa_score: b.qa_score } : {});
  if (!script && !Object.keys(facts).length) {
    return { verdict: "pending", score: null, notes: "대본·실측이 보고되지 않아 채점 불가(발행 보류)" };
  }
  const prompt = [
    "너는 유튜브 쇼츠 품질 심사자다. 아래 실측만으로 채점하라. 없는 것은 추측하지 말고 감점한다.",
    "항목(0~100): A 후킹(첫 3초), B 정보 가치(구체 수치·비교), C 구성(훅→가치→근거→CTA), D 설득력(과장·허위 없음), E CTA 명확성.",
    "가중치 A30 B25 C20 D15 E10. 출력은 JSON 하나: {\"A\":n,\"B\":n,\"C\":n,\"D\":n,\"E\":n,\"score\":n,\"worst\":\"항목\",\"why\":\"한 줄\"}",
    "",
    `[실측] ${JSON.stringify(facts)}`,
    `[후킹] ${hook || "(없음)"}`,
    `[CTA] ${cta || "(없음)"}`,
    `[대본] ${script || "(대본 없음 — 내용 판단 불가, 낮게 채점)"}`,
  ].join("\n");
  const r = await gemini(env, prompt, { json: true, temperature: 0.1, maxTokens: 900 });
  if (!r.ok) return { verdict: "pending", score: null, notes: `gemini 오류 ${r.status || r.error}`, model: r.model };
  let parsed = {};
  try { parsed = JSON.parse(r.text); } catch { parsed = {}; }
  const score = Number.isFinite(Number(parsed.score)) ? Number(parsed.score) : parseScore(r.text);
  const ratioBad = facts.width && facts.height && !(Number(facts.width) === 1080 && Number(facts.height) === 1920);
  const noPhoto = String(facts.photo_source || "").match(/none|card/i) ? true : false;
  const fatal = (ratioBad || noPhoto) ? 1 : 0;
  const verdict = score === null ? "pending" : (score >= GATE_PASS && !fatal ? "pass" : "fail");
  const items = ["A", "B", "C", "D", "E"].map((k) => ({
    key: k, title: { A: "후킹", B: "정보 가치", C: "구성", D: "설득력", E: "CTA" }[k],
    kind: "normal", passed: Number(parsed[k]) >= 70, score: Number(parsed[k]) || 0, source: "gemini",
  }));
  if (fatal) items.push({ key: "fatal", title: ratioBad ? "1080×1920 아님" : "실사진 아님",
    kind: "fatal", passed: false, score: 0, source: "self" });
  return { verdict, score, self_score: score, notes: `제미나이 ${r.model} · ${String(parsed.why || "").slice(0, 120)}`,
    model: r.model, account: r.account, items, fatal };
}

/** 평가 게이트 호출 지점.
 * 2026-12-02: GATE_URL(외부 게이트)이 없어 모든 작업이 'gate service not connected' 로
 * 영원히 발행 보류되던 구간을, 워커 안 제미나이(env.GEMINI_KEYS) 채점으로 잇는다.
 * 키도 없고 GATE_URL 도 없을 때만 pending 으로 남기고 발행하지 않는다(정직).
 */
async function askGate(env, type, targetId, ctx = {}) {
  await ensure(env);
  const runId = `ev-${type}-${targetId}`;
  let verdict = "pending", score = null, gscore = null, notes = "gate service not connected";
  let items = [];
  if (gkeys(env).length) {
    const ai = await aiGate(env, ctx.job || {}, ctx.payload || {});
    verdict = ai.verdict || "pending";
    score = ai.self_score ?? ai.score ?? null;
    gscore = ai.score ?? null;
    notes = ai.notes || "";
    items = ai.items || [];
  } else if (env.GATE_URL) {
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
  await env.DB.prepare(`INSERT INTO eval_runs (id,target_type,target_id,self_score,gemini_score,verdict,notes,created_at,updated_at)
    VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET self_score=COALESCE(excluded.self_score,eval_runs.self_score),
      gemini_score=COALESCE(excluded.gemini_score,eval_runs.gemini_score),
      verdict=excluded.verdict, notes=excluded.notes, updated_at=excluded.updated_at`)
    .bind(runId, type, targetId, score, gscore, verdict, notes, iso(), iso()).run();
  if (items.length) await env.DB.prepare(`DELETE FROM eval_items WHERE run_id=?`).bind(runId).run();
  for (const it of items.slice(0, 20)) {
    await env.DB.prepare(`INSERT INTO eval_items (run_id,item_key,title,kind,passed,score,detail,source,created_at)
      VALUES (?,?,?,?,?,?,?,?,?)`).bind(runId, it.key || null, it.title || null, it.kind || null,
      it.passed ? 1 : 0, it.score ?? null, it.detail || null, it.source || "gemini", iso()).run();
  }
  return { verdict, score, gemini_score: gscore, run_id: runId, notes, model: ctx.ai_model || null };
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
    // 2026-12-04: 같은 run_id 로 두 번 기록되면 eval_items 가 5→10 개로 쌓였다(운영 D1 실측). 덮어쓴다.
    await env.DB.prepare(`DELETE FROM eval_items WHERE run_id=?`).bind(runId).run();
    for (const it of b.items.slice(0, 400)) {
      await env.DB.prepare(`INSERT INTO eval_items (run_id,item_key,title,kind,passed,score,detail,source,created_at)
        VALUES (?,?,?,?,?,?,?,?,?)`).bind(runId, it.key || null, it.title || null, it.kind || null,
        it.passed ? 1 : 0, it.score ?? null, it.detail || null, it.source || "self", iso()).run();
    }
  }
  const jobId = runId.replace(/^ev-shorts-/, "");
  await env.DB.prepare(`UPDATE publish_queue SET gate_verdict=?, gate_score=?, error=?,
    status=CASE WHEN ?='pass' THEN 'ready' WHEN ? IN ('fail','blocked') THEN 'blocked' ELSE 'awaiting_gate' END
    WHERE job_id=?`).bind(verdict, b.self_score ?? null, gateReason(verdict, b.notes), verdict, verdict, jobId).run();
  return { ok: true, run_id: runId, verdict };
}

/** 발행 대기열에 보일 탈락 사유(앞 200자). 통과·보류면 비운다 — 대시보드에서 "왜 막혔는지"가 바로 보이게. */
function gateReason(verdict, notes) {
  if (verdict !== "fail" && verdict !== "blocked") return null;
  const t = String(notes || "").trim();
  return t ? t.slice(0, 200) : `gate ${verdict}`;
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


/** J-Hub 대시보드용 공개 요약(수치만, 비밀 없음). 크롤러·생산·게이트·발행 상태를 한 번에 돌려준다. */
async function overview(env) {
  await ensure(env);
  const q = async (sql, ...a) => (await env.DB.prepare(sql).bind(...a).first()) || {};
  const d = day();
  const crawler = await q(`SELECT
      (SELECT COUNT(*) FROM media_products) AS products,
      (SELECT COUNT(*) FROM media_products WHERE has_image=1) AS with_image,
      (SELECT COUNT(*) FROM media_products p WHERE EXISTS (SELECT 1 FROM media_reviews r WHERE r.product_id=p.product_id)) AS with_reviews,
      (SELECT COUNT(*) FROM media_images WHERE status='ok') AS images_r2,
      (SELECT COALESCE(SUM(bytes),0) FROM media_images WHERE status='ok') AS image_bytes,
      (SELECT COUNT(*) FROM media_reviews) AS reviews,
      (SELECT COALESCE(SUM(images_saved),0) FROM crawl_runs WHERE started_at LIKE ?) AS today_images,
      (SELECT COALESCE(SUM(reviews_saved),0) FROM crawl_runs WHERE started_at LIKE ?) AS today_reviews,
      (SELECT COALESCE(SUM(blocked),0) FROM crawl_runs WHERE started_at LIKE ?) AS today_blocked,
      (SELECT MAX(started_at) FROM crawl_runs) AS last_crawl,
      (SELECT COALESCE(SUM(errors),0) FROM crawl_runs WHERE started_at LIKE ?) AS today_errors`,
    d + "%", d + "%", d + "%", d + "%");
  const jobs = await q(`SELECT
      SUM(CASE WHEN status='queued' THEN 1 ELSE 0 END) AS queued,
      SUM(CASE WHEN status='claimed' THEN 1 ELSE 0 END) AS claimed,
      SUM(CASE WHEN status='rendered' THEN 1 ELSE 0 END) AS rendered,
      SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed,
      SUM(CASE WHEN review_basis='reviews' THEN 1 ELSE 0 END) AS review_jobs,
      MAX(finished_at) AS last_render FROM render_jobs WHERE day=?`, d);
  const pub = await q(`SELECT
      SUM(CASE WHEN status='awaiting_gate' THEN 1 ELSE 0 END) AS awaiting_gate,
      SUM(CASE WHEN status='ready' THEN 1 ELSE 0 END) AS ready,
      SUM(CASE WHEN status='published' THEN 1 ELSE 0 END) AS published,
      SUM(CASE WHEN status='blocked' THEN 1 ELSE 0 END) AS blocked FROM publish_queue`);
  const gates = await env.DB.prepare(`SELECT id,target_id,self_score,gemini_score,fatal,verdict,created_at
    FROM eval_runs ORDER BY created_at DESC LIMIT 8`).all();
  const ops = await q(`SELECT COUNT(*) c FROM ops_jobs WHERE day=? AND status='pending'`, d);
  return { ok: true, at: iso(), day: d, target: TARGET(env), crawler, jobs, publish: pub,
    gates: gates.results || [], ops_pending: ops.c || 0,
    workers: ["shorts-crawler */10", "shorts-factory */30", "shorts-ops 매시 05분"] };
}
