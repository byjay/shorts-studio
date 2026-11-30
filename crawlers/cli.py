"""CLI — `python -m crawlers ...`

    python -m crawlers status
    python -m crawlers run --keyword 선크림 --keyword 캡슐세제
    python -m crawlers run --network coupang --network aliexpress --limit 5
    python -m crawlers d1 --out out/d1_links.sql --push-api
    python -m crawlers history
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import NETWORK_NAMES, __version__
from .d1 import pin_from_env, push_api, rows_from_offers, to_json, to_sql
from .models import Offer
from .networks import readiness_table
from .runner import run_networks
from .store import Store, load_json, write_json

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(HERE, "out", "products_multi.json")


def _print_status(rows: list[dict]) -> None:
    print(f"crawlers {__version__}")
    for row in rows:
        print(f'  {row["network"]:12s} {row["status"]:15s} {row["label"]}')
        print(f'  {"":12s} └ {row["message"]}')


def _print_report(report) -> None:
    print(f'\n수집 결과 — wall {report.wall_ms}ms')
    for row in report.networks:
        print(f'  {row["name"]:12s} {row["status"]:15s} 상품 {row["products"]:3d} '
              f'오퍼 {row["offers"]:3d} ({row["elapsed_ms"]}ms)')
        if row["message"]:
            print(f'  {"":12s} └ {row["message"]}')
    summary = report.summary
    print(f'\n요약: 네트워크 {summary["networks"]}개 · 데이터 있음 {summary["networks_with_data"]}개 · '
          f'상품 {summary["products"]} · 가격 있는 오퍼 {summary["priced_offers"]} · '
          f'링크 {summary["links"]}')
    low = summary.get("cheapest")
    if low:
        print(f'  최저가(참고): {low["network"]} {low["price_krw"]:,}원 — {low["name"][:40]}')
    if summary["status_counts"].get("NO_KEY") or summary["status_counts"].get("NO_PUBLIC_API"):
        print("  ※ 키/API가 없는 네트워크는 값을 만들지 않았습니다. 상태만 기록했습니다.")


def _load_keywords(path: str) -> list[str]:
    """키워드 파일: 한 줄에 하나, 또는 JSON 배열 / {"keywords": [...]}."""
    with open(path, encoding="utf-8") as fh:
        raw = fh.read()
    try:
        data = json.loads(raw)
    except ValueError:
        return [line.strip() for line in raw.splitlines() if line.strip() and not line.startswith("#")]
    if isinstance(data, dict):
        return [str(x) for x in data.get("keywords", [])]
    return [str(x) for x in data]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="crawlers", description="멀티 어필리에이트 동시 수집 엔진")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="네트워크별 준비 상태(네트워크 호출 없음)")

    run = sub.add_parser("run", help="동시 수집")
    run.add_argument("--network", action="append", choices=list(NETWORK_NAMES))
    run.add_argument("--keyword", action="append", default=[])
    run.add_argument("--keyword-file")
    run.add_argument("--category", action="append", default=[])
    run.add_argument("--hotel-id", action="append", default=[])
    run.add_argument("--checkin", default="")
    run.add_argument("--checkout", default="")
    run.add_argument("--limit", type=int, default=10)
    run.add_argument("--workers", type=int, default=4)
    run.add_argument("--no-links", action="store_true", help="딥링크 생성 생략")
    run.add_argument("--out", default=DEFAULT_OUT)
    run.add_argument("--db", default=None)
    run.add_argument("--no-db", action="store_true")
    run.add_argument("--json-only", action="store_true", help="표 출력 없이 JSON 경로만")

    d1 = sub.add_parser("d1", help="products_multi.json → J-Hub D1 links SQL/JSON")
    d1.add_argument("--infile", default=DEFAULT_OUT)
    d1.add_argument("--out", default=os.path.join(HERE, "out", "d1_links.sql"))
    d1.add_argument("--json-out", default=os.path.join(HERE, "out", "d1_links.json"))
    d1.add_argument("--push-api", action="store_true", help="DASH_URL·DASH_PIN 이 있을 때 API로 등록")

    sub.add_parser("history", help="최근 실행 이력")

    a = ap.parse_args(argv)

    if a.cmd == "status":
        _print_status(readiness_table())
        return 0

    if a.cmd == "run":
        keywords = list(a.keyword)
        if a.keyword_file:
            keywords += _load_keywords(a.keyword_file)
        if not (keywords or a.category or a.hotel_id):
            print("검색어(--keyword)·카테고리·호텔 ID 중 하나는 필요하다.", file=sys.stderr)
            return 2
        names = a.network or list(NETWORK_NAMES)
        report = run_networks(names=names, keywords=keywords, categories=a.category,
                              limit=a.limit, hotels=a.hotel_id, checkin=a.checkin,
                              checkout=a.checkout, want_links=not a.no_links,
                              max_workers=a.workers)
        doc = report.to_dict()
        path = write_json(doc, a.out)
        if not a.no_db:
            store = Store(a.db)
            store.start_run(keywords, names)
            run_id = store.save(doc, report.networks)
            store.close()
            doc["db_run_id"] = run_id
        if not a.json_only:
            _print_report(report)
        print(f"\n저장: {path}")
        return 0

    if a.cmd == "d1":
        doc = load_json(a.infile)
        offers = []
        for product in doc.get("products", []):
            for raw in product.get("offers", []):
                offers.append(Offer(
                    network=raw["network"], network_product_id=raw["network_product_id"],
                    name=raw["name"], url=raw["url"], affiliate_url=raw.get("affiliate_url"),
                    price_native=raw.get("price_native"), currency=raw.get("currency", "KRW"),
                    price_krw=raw.get("price_krw"), price_epistemic=raw.get("price_epistemic", "UNCONFIRMED"),
                    commission_rate=raw.get("commission_rate"),
                    commission_source=raw.get("commission_source", ""),
                    category=raw.get("category", ""), image_url=raw.get("image_url", ""),
                    checked_at=raw.get("checked_at", ""), extras=raw.get("extras") or {}))
        rows = rows_from_offers(offers)
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(to_sql(rows))
        write_json(to_json(rows), a.json_out)
        print(f"links {len(rows)}행 → {a.out}")
        print(f"JSON → {a.json_out}")
        if a.push_api:
            base, pin = pin_from_env()
            if not (base and pin):
                print("DASH_URL·DASH_PIN 이 없어 API 등록은 건너뛴다(파일은 만들어 두었다).", file=sys.stderr)
                return 3
            result = push_api(rows, base, pin)
            print(json.dumps(result, ensure_ascii=False, indent=1))
            return 0 if not result["failed"] else 1
        return 0

    if a.cmd == "history":
        store = Store()
        for row in store.run_history():
            print(f'{row["id"]:4d} {row["started_at"]} → {row["finished_at"] or "-"} '
                  f'{row["summary_json"] or ""}')
        store.close()
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
