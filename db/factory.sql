-- Shorts Studio · 자체 생산 공장(factory) 스키마
-- Worker 크론이 외부 예약 호출 없이 이 테이블들로 글·쇼츠 대본·쿠팡 링크를 무한 생산한다.
--   npx wrangler d1 execute shorts-studio --file=db/factory.sql --remote
--   npx wrangler d1 execute shorts-studio --file=db/factory_products.sql --remote   (상품 1059건)

-- 상품 원장 — crawlers 가 모은 쿠팡 파트너스 상품 검색 결과(products_1000.json)를 그대로 적재.
--   실제 스펙·성능 주장은 담지 않는다. 수집된 메타데이터만 기록한다.
CREATE TABLE IF NOT EXISTS factory_products (
  id                    TEXT PRIMARY KEY,   -- P0001
  name                  TEXT NOT NULL,
  brand                 TEXT,
  category              TEXT,               -- household | appliance ...
  category_name         TEXT,               -- 생활용품 ...
  price_krw             INTEGER,
  price_band_lo         INTEGER,
  price_band_hi         INTEGER,
  discount_pct          INTEGER,
  selling_point         TEXT,               -- 수집된 비교 포인트(자동 생성 문장)
  commission_rate_pct   REAL,
  est_commission_krw    INTEGER,
  conversion_fit        INTEGER,            -- 0~100 (수집 스코어)
  source_query          TEXT,
  collected_at          TEXT,
  last_used_at          TEXT,
  used_count            INTEGER NOT NULL DEFAULT 0,
  target_url            TEXT,               -- 실제 제휴 링크가 생기면 여기에 채운다
  created_at            TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS factory_products_pick
  ON factory_products(last_used_at, conversion_fit);

-- 한 번의 생산 틱 기록
CREATE TABLE IF NOT EXISTS factory_runs (
  id            TEXT PRIMARY KEY,
  tick_at       TEXT NOT NULL,
  trigger       TEXT NOT NULL DEFAULT 'cron',  -- cron | api | manual
  posts         INTEGER NOT NULL DEFAULT 0,
  shorts        INTEGER NOT NULL DEFAULT 0,
  links         INTEGER NOT NULL DEFAULT 0,
  hub_links     INTEGER NOT NULL DEFAULT 0,
  status        TEXT NOT NULL DEFAULT 'ok',
  detail_json   TEXT,
  ms            INTEGER
);

-- 생산된 글·대본 (발행 전 초안. published 는 실제 발행 흔적이 있을 때만)
CREATE TABLE IF NOT EXISTS factory_posts (
  id            TEXT PRIMARY KEY,
  product_id    TEXT,
  kind          TEXT NOT NULL,                -- blog | short
  title         TEXT NOT NULL,
  slug          TEXT,
  body_md       TEXT,
  short_url     TEXT,                         -- go.codeb.app/<slug>
  status        TEXT NOT NULL DEFAULT 'scripted',  -- scripted | queued | published | rejected
  channel       TEXT,                         -- naver | tistory | hub | youtube | 'none'
  created_at    TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS factory_posts_kind ON factory_posts(kind, created_at);
CREATE INDEX IF NOT EXISTS factory_posts_status ON factory_posts(status, created_at);

-- 공장 설정 — 키/값. 대시보드·API·J-Hub 가 같은 값을 본다.
CREATE TABLE IF NOT EXISTS factory_settings (
  key         TEXT PRIMARY KEY,
  value       TEXT NOT NULL,
  updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
