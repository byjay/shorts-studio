"""멀티 어필리에이트 동시 수집 엔진 (coupang · oliveyoung · aliexpress · tripcom).

설계 원칙 한 줄: **수집한 것만 쓴다. 못 가져왔으면 못 가져왔다고 적는다.**

- 공식 API가 있는 네트워크: 키가 있으면 호출하고, 없으면 `NO_KEY`로 멈춘다.
- 공식 상품 API가 없는 네트워크: `NO_PUBLIC_API`로 표시하고 사람이 내려받은
  대시보드 내보내기(manual export)만 받는다.
- 약관/robots가 자동 수집을 금지하는 경로: `BLOCKED`로 거부한다(우회 없음).
- 어느 경우에도 가격·상품명을 만들어 넣지 않는다. 빈 결과는 빈 결과다.

쓰는 법
------
    python -m crawlers status
    python -m crawlers run --keyword 선크림 --keyword 캡슐세제
    python -m crawlers run --from-brief work/affiliate_ops/data/categories_top10.json
    python -m crawlers export --out crawlers/out/products_multi.json
    python -m crawlers d1 --out crawlers/out/d1_links.sql

코드로 쓸 때
------------
    from crawlers import run_networks, NETWORK_NAMES, Store
    report = run_networks(["coupang", "aliexpress"], keywords=["선크림"])
"""
from __future__ import annotations

__version__ = "1.0.0"

NETWORK_NAMES = ("coupang", "oliveyoung", "aliexpress", "tripcom")


def __getattr__(name):
    """무거운 모듈은 필요할 때만 import 한다(테스트·CLI 기동 속도)."""
    if name in {"run_networks", "RunReport"}:
        from . import runner

        return getattr(runner, name)
    if name in {"Store", "NetworkResult", "Offer", "Status"}:
        from . import models, store

        return getattr(models, name, None) or getattr(store, name)
    raise AttributeError(name)


__all__ = ["NETWORK_NAMES", "run_networks", "RunReport", "Store", "Status", "__version__"]
