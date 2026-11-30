"""올리브영 쇼핑 큐레이터 — 공식 상품 API가 없다.

사실 관계(2026-11-30 확인)
- 프로그램: 올리브영 쇼핑 큐레이터. 앱/모바일웹에서 약관 동의만 하면 시작.
- 요율: 링크로 들어와 추천 상품 구매 7%, 다른 상품 구매 3%. 클릭 후 24시간 내 구매만 인정.
- 링크: 큐레이터 대시보드에서 상품별로 사람이 발급한다(앱 전용).
- 공개 API/피드: 없다. 상품·랭킹 페이지 자동 수집은 약관이 금지한다.

그래서 이 어댑터가 하는 일은 '수집'이 아니라 **검수**다. 사람이 대시보드에서
내려받은 내보내기(JSON/CSV)를 읽고, 링크·가격·확인일이 갖춰진 항목만 통과시킨다.
파일이 없으면 NO_PUBLIC_API로 끝난다 — 빈손인 것을 빈손이라고 말한다.
"""
from __future__ import annotations

import csv
import glob
import json
import os
import time

from ..config import env
from ..http import HttpClient
from ..models import NetworkResult, Product, Status
from .base import NetworkAdapter, Query, money

DEFAULT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "inbox", "oliveyoung")
REQUIRED = ("product_id", "name", "price_krw", "affiliate_url", "checked_at")


def export_dir() -> str:
    return env("OLIVEYOUNG_EXPORT_DIR") or DEFAULT_DIR


def load_items(directory: str) -> tuple[list[dict], list[str]]:
    """내보내기 파일을 읽는다. 깨진 파일은 건너뛰고 이유를 남긴다(값을 만들지 않는다)."""
    items: list[dict] = []
    notes: list[str] = []
    for path in sorted(glob.glob(os.path.join(directory, "*.json")) +
                       glob.glob(os.path.join(directory, "*.csv"))):
        try:
            if path.endswith(".csv"):
                with open(path, encoding="utf-8-sig", newline="") as fh:
                    rows = list(csv.DictReader(fh))
            else:
                with open(path, encoding="utf-8") as fh:
                    payload = json.load(fh)
                rows = payload.get("items") if isinstance(payload, dict) else payload
                rows = rows or []
        except (OSError, ValueError) as exc:
            notes.append(f"{os.path.basename(path)}: 읽기 실패({exc})")
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            missing = [k for k in REQUIRED if not str(row.get(k) or "").strip()]
            if missing:
                notes.append(f"{os.path.basename(path)}: {row.get('product_id') or '?'} — "
                             f"필수값 없음({', '.join(missing)}) → 제외")
                continue
            row["_source_file"] = os.path.basename(path)
            items.append(row)
    return items, notes


class OliveYoungAdapter(NetworkAdapter):
    name = "oliveyoung"
    label = "올리브영 쇼핑 큐레이터"

    def __init__(self, client: HttpClient | None = None, settings: dict | None = None,
                 directory: str | None = None):
        super().__init__(client=client, settings=settings)
        self.directory = directory or export_dir()

    def readiness(self) -> tuple[Status, str]:
        files = glob.glob(os.path.join(self.directory, "*.json")) + \
            glob.glob(os.path.join(self.directory, "*.csv"))
        if not files:
            return Status.NO_PUBLIC_API, (
                "올리브영은 공식 상품 API가 없다. 큐레이터 대시보드에서 링크를 발급받아 "
                f"{self.directory}/ 에 내보내기(JSON/CSV)를 넣으면 그때 읽는다. "
                "상품·랭킹 페이지 자동 수집은 약관상 하지 않는다.")
        return Status.OK, f"내보내기 {len(files)}개"

    def collect(self, query: Query) -> NetworkResult:
        self.started = time.monotonic()
        status, why = self.readiness()
        if status is not Status.OK:
            return self._result(status, why)

        rows, notes = load_items(self.directory)
        if not rows:
            return self._result(Status.NO_PUBLIC_API, why + " / 통과한 항목 없음", [], notes)

        keywords = [k.lower() for k in query.keywords]
        products: list[Product] = []
        for row in rows:
            name = str(row.get("name") or "").strip()
            if keywords and not any(k in name.lower() or k in str(row.get("category", "")).lower()
                                    for k in keywords):
                continue
            pid = str(row["product_id"]).strip()
            category = str(row.get("category") or "")
            offer = self._offer(
                product_id=pid, name=name, url=str(row.get("affiliate_url")),
                price=money(row.get("price_krw")), currency="KRW", category=category,
                affiliate_url=str(row.get("affiliate_url")),
                extras={
                    "checked_at_from_export": str(row.get("checked_at")),
                    "source_file": row.get("_source_file"),
                    "note": row.get("note", ""),
                    "commission_note": "직접 7%·간접 3% (큐레이터 안내) — 정산 화면에서 확정",
                },
            )
            offer.checked_at = str(row.get("checked_at")) or offer.checked_at
            products.append(Product(network=self.name, product_id=pid, name=name,
                                    category=category, offers=[offer]))

        if not products:
            notes.append("키워드에 맞는 내보내기 항목이 없었다.")
        return self._result(Status.OK, f"내보내기에서 {len(products)}건 읽음", products, notes)
