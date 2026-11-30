-- Shorts Studio · Cloudflare D1 schema (v2)
-- Every agent step, every API call and every publish lands here. The same file
-- is used by studio/ledger.py against local SQLite, so a run can be replayed
-- offline and pushed to D1 with `wrangler d1 execute --file db/schema.sql`.
--
-- v2 (app build): episodes gain a preset/fingerprint/approval column, runs gain
-- the dispatch columns the dashboard needs, and three tables were added:
--   assets           R2 inventory, so the dashboard can count without listing
--   usage_counters   free-tier neuron / TTS character budget per UTC day
--   Nothing v1 uses was renamed or removed — ledger.py runs unchanged on v2.

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------- vocabulary
CREATE TABLE IF NOT EXISTS shows (            -- one content brand / channel
  id            TEXT PRIMARY KEY,
  name          TEXT NOT NULL,
  channel_url   TEXT,
  brief_md      TEXT,                          -- pinned creative rules
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS runs (              -- one pipeline execution
  id            TEXT PRIMARY KEY,              -- ulid
  show_id       TEXT NOT NULL REFERENCES shows(id),
  purpose       TEXT NOT NULL,                 -- 'pilot-gisa-10' | 'daily'
  status        TEXT NOT NULL DEFAULT 'queued',-- queued|running|review|published|failed|cancelled
  approval      TEXT NOT NULL DEFAULT 'auto',  -- auto|required
  started_at    TEXT NOT NULL DEFAULT (datetime('now')),
  finished_at   TEXT,
  error         TEXT,
  budget_usd    REAL NOT NULL DEFAULT 0,       -- planned spend for this run
  spent_usd     REAL NOT NULL DEFAULT 0,
  episode_id    TEXT,                          -- shorts.id this run renders
  source        TEXT NOT NULL DEFAULT 'local', -- local|dashboard|github|schedule
  dispatched_at TEXT,
  github_run_id TEXT
);

CREATE TABLE IF NOT EXISTS steps (             -- one agent / tool action
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id        TEXT REFERENCES runs(id) ON DELETE CASCADE,  -- NULL = 사람이 대시보드에서 한 행동

  short_id      TEXT,
  agent         TEXT NOT NULL,                 -- source|writer|visual|audio|render|qa|publisher
  action        TEXT NOT NULL,                 -- e.g. 'call', 'render', 'probe'
  status        TEXT NOT NULL DEFAULT 'ok',    -- ok|retry|fail|skip
  detail_json   TEXT,                          -- inputs/outputs, redacted
  tokens_in     INTEGER NOT NULL DEFAULT 0,
  tokens_out    INTEGER NOT NULL DEFAULT 0,
  ms            INTEGER,
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS steps_run ON steps(run_id, created_at);

CREATE TABLE IF NOT EXISTS api_calls (         -- quota accounting per project
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id        TEXT REFERENCES runs(id) ON DELETE SET NULL,
  provider      TEXT NOT NULL,                 -- gemini|cloudflare|edge-tts|notebook
  account       TEXT,
  project       TEXT,
  model         TEXT,
  ok            INTEGER NOT NULL,
  http_status   INTEGER,
  tokens_in     INTEGER NOT NULL DEFAULT 0,
  tokens_out    INTEGER NOT NULL DEFAULT 0,
  usd_micros    INTEGER NOT NULL DEFAULT 0,    -- 0 for free tier
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS api_calls_day ON api_calls(project, created_at);

-- --------------------------------------------------------------- content
CREATE TABLE IF NOT EXISTS shorts (            -- an episode ("short") to render
  id            TEXT PRIMARY KEY,              -- 'gisa-01-commute' | 'ep-1130-ab12'
  run_id        TEXT REFERENCES runs(id),
  title         TEXT NOT NULL,
  angle         TEXT NOT NULL,                 -- hook archetype
  duration_s    REAL NOT NULL,
  hook          TEXT NOT NULL,
  narration     TEXT NOT NULL,                 -- final, TTS-ready
  cta           TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'draft', -- draft|scripted|review|approved|queued|rendering|rendered|failed|rejected|published
  video_path    TEXT,
  srt_path      TEXT,
  thumbnail     TEXT,
  published_url TEXT,
  published_at  TEXT,
  preset_id     TEXT,                          -- pilot/presets.json id
  fingerprint   TEXT,                          -- hash of the storyboard + voices
  approved_at   TEXT,
  approved_by   TEXT,                          -- 'dashboard' | 'cron' | 'api'
  reject_reason TEXT,
  r2_key        TEXT,                          -- master MP4 in R2
  size_bytes    INTEGER,
  notes         TEXT,
  created_at    TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS shorts_status ON shorts(status, created_at);

CREATE TABLE IF NOT EXISTS scenes (
  short_id      TEXT NOT NULL REFERENCES shorts(id) ON DELETE CASCADE,
  idx           INTEGER NOT NULL,
  kind          TEXT NOT NULL,                 -- still|capture|text|card|screenrec
  asset         TEXT,                          -- R2 key or repo path
  motion        TEXT,                          -- preset id from presets.json
  line          TEXT,                          -- narration line for this scene
  onscreen      TEXT,                          -- type copy (max 2 short lines)
  sfx           TEXT,
  start_s       REAL,
  end_s         REAL,
  PRIMARY KEY (short_id, idx)
);

CREATE TABLE IF NOT EXISTS claims (            -- grounded facts a script may use
  id            TEXT PRIMARY KEY,              -- 'C1'
  show_id       TEXT NOT NULL REFERENCES shows(id),
  text          TEXT NOT NULL,                 -- exact Korean sentence fragment allowed
  source_kind   TEXT NOT NULL,                 -- api|repo|live-ui|capture
  source_ref    TEXT NOT NULL,                 -- URL, commit, file:line
  verified_at   TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'ok',    -- ok|stale|banned
  note          TEXT
);

CREATE TABLE IF NOT EXISTS claim_uses (        -- provenance for every sentence
  short_id      TEXT NOT NULL REFERENCES shorts(id) ON DELETE CASCADE,
  seq           INTEGER NOT NULL,
  sentence      TEXT NOT NULL,
  claim_ids     TEXT NOT NULL,                 -- json array; '[]' fails validation
  PRIMARY KEY (short_id, seq)
);

-- ------------------------------------------------------------- rendering
CREATE TABLE IF NOT EXISTS renders (
  id            TEXT PRIMARY KEY,
  short_id      TEXT NOT NULL REFERENCES shorts(id) ON DELETE CASCADE,
  engine        TEXT NOT NULL,                 -- 'pil-ffmpeg' | 'remotion'
  preset        TEXT,
  finger_print  TEXT NOT NULL,                 -- hash of inputs: scene plan + assets + voice
  duration_s    REAL,
  width         INTEGER,
  height        INTEGER,
  fps           REAL,
  vcodec        TEXT,
  acodec        TEXT,
  size_bytes    INTEGER,
  loudness_lufs REAL,
  r2_key        TEXT,
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS qa_checks (
  render_id     TEXT NOT NULL REFERENCES renders(id) ON DELETE CASCADE,
  check_name    TEXT NOT NULL,
  passed        INTEGER NOT NULL,
  observed      TEXT,
  PRIMARY KEY (render_id, check_name)
);

CREATE TABLE IF NOT EXISTS publishes (
  id            TEXT PRIMARY KEY,
  short_id      TEXT NOT NULL REFERENCES shorts(id),
  platform      TEXT NOT NULL,                 -- youtube|instagram|threads|tiktok
  account       TEXT NOT NULL,
  external_id   TEXT,
  url           TEXT,
  privacy       TEXT NOT NULL DEFAULT 'public',-- private|unlisted|public
  status        TEXT NOT NULL DEFAULT 'scheduled',
  scheduled_for TEXT,
  published_at  TEXT,
  error         TEXT
);

-- ------------------------------------------------------------ supervision
CREATE TABLE IF NOT EXISTS incidents (         -- what 코리 must report to John
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id        TEXT,
  severity      TEXT NOT NULL,                 -- info|warn|stop
  code          TEXT NOT NULL,                 -- quota_exhausted|qa_failed|claim_missing|...
  message       TEXT NOT NULL,
  resolved      INTEGER NOT NULL DEFAULT 0,
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE VIEW IF NOT EXISTS v_daily_cost AS
SELECT substr(created_at, 1, 10) AS day, provider, project,
       COUNT(*) AS calls, SUM(ok = 0) AS failures,
       SUM(tokens_in) AS tokens_in, SUM(tokens_out) AS tokens_out,
       ROUND(SUM(usd_micros) / 1000000.0, 4) AS usd
FROM api_calls GROUP BY day, provider, project;

-- ------------------------------------------------------------ app tables (v2)
CREATE TABLE IF NOT EXISTS assets (            -- R2 inventory for the dashboard
  key           TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,                 -- video|image|preview|thumb|subtitle
  short_id      TEXT,
  bytes         INTEGER NOT NULL DEFAULT 0,
  content_type  TEXT NOT NULL DEFAULT 'application/octet-stream',
  created_by    TEXT NOT NULL DEFAULT 'api',   -- api|actions|dashboard
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS assets_kind ON assets(kind, created_at);

CREATE TABLE IF NOT EXISTS usage_counters (    -- free-tier budget, per UTC day
  day           TEXT NOT NULL,                 -- '2026-11-30'
  provider      TEXT NOT NULL,                 -- cloudflare-ai|gemini-tts
  metric        TEXT NOT NULL,                 -- neurons|tts_chars
  amount        INTEGER NOT NULL DEFAULT 0,
  updated_at    TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (day, provider, metric)
);

CREATE VIEW IF NOT EXISTS v_render_health AS
SELECT r.short_id, r.id AS render_id, r.created_at, r.duration_s, r.size_bytes,
       SUM(CASE WHEN q.passed = 0 THEN 1 ELSE 0 END) AS failed_checks,
       COUNT(q.check_name) AS checks
FROM renders r LEFT JOIN qa_checks q ON q.render_id = r.id
GROUP BY r.id;

-- ---------------------------------------------------------------- seed (idempotent)
INSERT OR IGNORE INTO shows(id, name, channel_url)
VALUES ('gisa', '기사클럽', 'https://www.youtube.com/@gisaclub');
