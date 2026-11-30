"""통합 저장소 — 한 번의 실행을 SQLite에 남기고, 같은 내용을 products_multi.json 으로 낸다.

JSON이 배포물이고 SQLite가 조회용이다(둘은 같은 실행 결과에서 나온다).
이전 실행의 값을 지우고 새 실행으로 갈아끼우되, 실행 이력(runs)은 남긴다.
"""
from __future__ import annotations

import json
import os
import sqlite3

from .models import Offer, now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at TEXT NOT NULL, finished_at TEXT, keywords TEXT, networks TEXT,
  summary_json TEXT
);
CREATE TABLE IF NOT EXISTS network_runs (
  run_id INTEGER NOT NULL, network TEXT NOT NULL, status TEXT NOT NULL,
  message TEXT, products INTEGER DEFAULT 0, offers INTEGER DEFAULT 0,
  elapsed_ms INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS products (
  run_id INTEGER NOT NULL, product_key TEXT NOT NULL, network TEXT NOT NULL,
  product_id TEXT NOT NULL, name TEXT, category TEXT, keyword TEXT, gtin TEXT,
  best_price_krw INTEGER, best_commission_krw INTEGER,
  PRIMARY KEY (run_id, product_key)
);
CREATE TABLE IF NOT EXISTS offers (
  run_id INTEGER NOT NULL, product_key TEXT NOT NULL, network TEXT NOT NULL,
  name TEXT, price_krw INTEGER, currency TEXT, price_native REAL,
  commission_rate REAL, commission_source TEXT, expected_commission_krw INTEGER,
  link TEXT, checked_at TEXT, epistemic TEXT, extras_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_offers_run ON offers(run_id);
"""


def default_db() -> str:
    return os.environ.get("CRAWLERS_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                      "state", "affiliate_multi.db"))


class Store:
    def __init__(self, path: str | None = None):
        self.path = path or default_db()
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.run_id: int | None = None

    def close(self) -> None:
        self.conn.close()

    # -- 쓰기 ----------------------------------------------------------
    def start_run(self, keywords: list[str], networks: list[str]) -> int:
        cur = self.conn.execute(
            "INSERT INTO runs(started_at, keywords, networks) VALUES(?,?,?)",
            (now_iso(), json.dumps(keywords, ensure_ascii=False),
             json.dumps(networks, ensure_ascii=False)))
        self.conn.commit()
        self.run_id = int(cur.lastrowid)
        return self.run_id

    def save(self, report_dict: dict, results) -> int:
        """Runner가 만든 report를 그대로 저장한다."""
        if self.run_id is None:
            self.start_run(report_dict.get("query", {}).get("keywords", []),
                           [r["name"] for r in report_dict.get("networks", [])])
        rid = self.run_id
        for row in report_dict.get("networks", []):
            self.conn.execute(
                "INSERT INTO network_runs(run_id,network,status,message,products,offers,elapsed_ms) "
                "VALUES(?,?,?,?,?,?,?)",
                (rid, row["name"], row["status"], row.get("message", ""),
                 row.get("products", 0), row.get("offers", 0), row.get("elapsed_ms", 0)))
        for product in report_dict.get("products", []):
            self.conn.execute(
                "INSERT OR REPLACE INTO products(run_id,product_key,network,product_id,name,category,"
                "keyword,gtin,best_price_krw,best_commission_krw) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (rid, product["id"], product["network"], product["product_id"], product["name"],
                 product.get("category", ""), product.get("keyword", ""), product.get("gtin", ""),
                 (product.get("best_price") or {}).get("price_krw"),
                 (product.get("best_commission") or {}).get("expected_commission_krw")))
            for offer in product.get("offers", []):
                self.conn.execute(
                    "INSERT INTO offers(run_id,product_key,network,name,price_krw,currency,price_native,"
                    "commission_rate,commission_source,expected_commission_krw,link,checked_at,epistemic,"
                    "extras_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rid, product["id"], offer["network"], offer["name"], offer.get("price_krw"),
                     offer.get("currency"), offer.get("price_native"), offer.get("commission_rate"),
                     offer.get("commission_source"), offer.get("expected_commission_krw"),
                     offer.get("link"), offer.get("checked_at"), offer.get("price_epistemic"),
                     json.dumps(offer.get("extras") or {}, ensure_ascii=False)))
        self.conn.execute("UPDATE runs SET finished_at=?, summary_json=? WHERE id=?",
                          (now_iso(), json.dumps(report_dict.get("summary") or {}, ensure_ascii=False), rid))
        self.conn.commit()
        return rid

    # -- 읽기 ----------------------------------------------------------
    def latest_offers(self) -> list[dict]:
        if self.run_id is None:
            row = self.conn.execute("SELECT MAX(id) AS id FROM runs").fetchone()
            if not row or not row["id"]:
                return []
            self.run_id = int(row["id"])
        rows = self.conn.execute(
            "SELECT * FROM offers WHERE run_id=? ORDER BY price_krw IS NULL, price_krw",
            (self.run_id,)).fetchall()
        return [dict(r) for r in rows]

    def run_history(self, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, started_at, finished_at, keywords, summary_json FROM runs "
            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def write_json(report_dict: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(report_dict, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


__all__ = ["Store", "write_json", "load_json", "Offer"]
