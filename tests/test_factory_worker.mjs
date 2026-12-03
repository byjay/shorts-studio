// node --test tests/test_factory_worker.mjs
// workers/factory.js 를 node:sqlite 위의 D1 대역으로 돌려, 2026-12-04 운영 D1 에서 실측한 세 버그를 다시 만들지 않는다.
//  1) 멈춘 작업 회수: claimed_at('…T07:19:02+09:00')을 datetime('now',…)('… 21:18:08') 과 문자열로 비교해 영원히 회수 안 됨
//  2) 이름 없는 상품이 큐에 들어가 러너에서 product_name_missing 으로 실패
//  3) 같은 run_id 로 게이트를 다시 기록하면 eval_items 가 두 배로 쌓이고, 탈락 사유가 publish_queue 에 안 보임
import { test } from "node:test";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";

// 워커는 모듈 전역 `ready` 로 스키마 생성을 한 번만 한다 — 테스트마다 새 DB 이므로 모듈도 새로 읽는다.
let seq = 0;
const fresh = async () => (await import(`../workers/factory.js?t=${++seq}`)).default;
let worker;

function d1(db) {
  const stmt = (sql, args = []) => ({
    bind: (...a) => stmt(sql, a),
    async run() { const r = db.prepare(sql).run(...args); return { meta: { changes: Number(r.changes) } }; },
    async first() { return db.prepare(sql).get(...args) ?? null; },
    async all() { return { results: db.prepare(sql).all(...args) }; },
  });
  return { prepare: (sql) => stmt(sql), async batch(list) { for (const s of list) await s.run(); return []; } };
}

async function setup() {
  worker = await fresh();
  const db = new DatabaseSync(":memory:");
  db.exec(`CREATE TABLE media_products (product_id TEXT PRIMARY KEY, name TEXT, has_image INTEGER,
             review_count INTEGER DEFAULT 0, updated_at TEXT);
           CREATE TABLE media_images (product_id TEXT, cdn_url TEXT, status TEXT, bytes INTEGER);
           CREATE TABLE media_reviews (product_id TEXT, body TEXT);
           CREATE TABLE crawl_runs (started_at TEXT, images_saved INT, reviews_saved INT, blocked INT, errors INT);
           CREATE TABLE ops_jobs (day TEXT, status TEXT);`);
  const env = { DB: d1(db), ADMIN_TOKEN: "t", DAILY_TARGET: "14", QUEUE_BUFFER: "4", ENQUEUE_PER_TICK: "4" };
  return { db, env };
}

const call = async (env, path, payload) => {
  const req = new Request(`https://f.test${path}`, {
    method: payload ? "POST" : "GET",
    headers: { authorization: "Bearer t", "content-type": "application/json" },
    body: payload ? JSON.stringify(payload) : undefined,
  });
  return (await worker.fetch(req, env)).json();
};

// KST ISO — 워커 iso() 와 같은 형식
const kst = (msAgo) => new Date(Date.now() - msAgo + 9 * 3600e3).toISOString().replace("Z", "+09:00");

test("90분 넘게 멈춘 claimed 작업을 회수한다(같은 날짜 문자열이어도)", async () => {
  const { db, env } = await setup();
  await call(env, "/api/stats");                                   // 스키마 생성
  const ins = db.prepare(`INSERT INTO render_jobs (id,product_id,product_name,status,claimed_at,day) VALUES (?,?,?,?,?,?)`);
  ins.run("old", "p1", "상품1", "claimed", kst(3 * 3600e3), "2026-12-04");   // 3시간 전
  ins.run("fresh", "p2", "상품2", "claimed", kst(10 * 60e3), "2026-12-04");  // 10분 전
  await worker.scheduled({}, env, { waitUntil: (p) => p });
  await new Promise((r) => setTimeout(r, 50));
  const st = Object.fromEntries(db.prepare(`SELECT id, status FROM render_jobs`).all().map((r) => [r.id, r.status]));
  assert.equal(st.old, "queued", "3시간 멈춘 작업이 회수되지 않았다");
  assert.equal(st.fresh, "claimed", "10분 전 작업을 회수하면 안 된다");
});

test("이름 없는 상품은 큐에 넣지 않고, 이미 들어간 것은 정리한다", async () => {
  const { db, env } = await setup();
  const p = db.prepare(`INSERT INTO media_products (product_id,name,has_image,review_count,updated_at) VALUES (?,?,1,?,?)`);
  p.run("named", "보조배터리 10000mAh", 5, "2026-12-04");
  p.run("null", null, 9, "2026-12-04");
  p.run("blank", "   ", 8, "2026-12-04");
  const made = await call(env, "/api/enqueue?n=4");
  assert.equal(made, 1);
  const ids = db.prepare(`SELECT product_id FROM render_jobs`).all().map((r) => r.product_id);
  assert.deepEqual(ids, ["named"]);

  db.prepare(`INSERT INTO render_jobs (id,product_id,product_name,status,day) VALUES ('legacy','x',NULL,'queued','2026-12-04')`).run();
  await worker.scheduled({}, env, { waitUntil: (p) => p });
  await new Promise((r) => setTimeout(r, 50));
  const row = db.prepare(`SELECT status, error FROM render_jobs WHERE id='legacy'`).get();
  assert.equal(row.status, "failed");
  assert.equal(row.error, "product_name_missing");
  const next = await call(env, "/api/jobs/next?n=10");
  assert.ok(next.jobs.every((j) => String(j.product_name || "").trim()), "러너에 이름 없는 작업이 나간다");
});

test("7일 안에 쓴 상품은 다시 넣지 않는다(시각 형식이 달라도)", async () => {
  const { db, env } = await setup();
  db.prepare(`INSERT INTO media_products (product_id,name,has_image,updated_at) VALUES ('p','상품',1,'x')`).run();
  await call(env, "/api/stats");
  db.prepare(`INSERT INTO render_jobs (id,product_id,product_name,status,created_at,day) VALUES ('rj-old','p','상품','rendered',?, '2026-12-01')`)
    .run(kst(3 * 86400e3));                                         // 3일 전(KST ISO)
  assert.equal(await call(env, "/api/enqueue?n=4"), 0);
});

test("게이트 결과를 다시 기록해도 항목이 쌓이지 않고, 탈락 사유가 publish_queue 에 보인다", async () => {
  const { db, env } = await setup();
  await call(env, "/api/stats");
  db.prepare(`INSERT INTO publish_queue (id,job_id,status,gate_verdict) VALUES ('pq-j1','j1','awaiting_gate','pending')`).run();
  const res = { run_id: "ev-shorts-j1", target_id: "j1", verdict: "fail", self_score: 73,
    notes: "구체적인 수치나 비교 데이터가 없어 정보 가치가 부족하다.",
    items: ["A", "B", "C", "D", "E"].map((k) => ({ key: k, passed: k !== "B", score: k === "B" ? 50 : 90 })) };
  await call(env, "/api/gate/result", res);
  await call(env, "/api/gate/result", res);
  const n = db.prepare(`SELECT COUNT(*) c FROM eval_items WHERE run_id='ev-shorts-j1'`).get().c;
  assert.equal(Number(n), 5, "같은 run_id 항목이 중복으로 쌓였다");
  const pq = db.prepare(`SELECT status, gate_score, error FROM publish_queue WHERE id='pq-j1'`).get();
  assert.equal(pq.status, "blocked");
  assert.equal(pq.gate_score, 73);
  assert.match(pq.error || "", /정보 가치/);

  await call(env, "/api/gate/result", { ...res, verdict: "pass", self_score: 96, notes: "ok", items: [] });
  const ok = db.prepare(`SELECT status, error FROM publish_queue WHERE id='pq-j1'`).get();
  assert.equal(ok.status, "ready");
  assert.equal(ok.error, null, "통과하면 이전 탈락 사유는 지운다");
});
