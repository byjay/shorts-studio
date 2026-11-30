#!/usr/bin/env python3
"""shorts.codeb.app 연결 검증 — DNS → HTTPS → 본문 마커.

  python3 scripts/verify_codeb_domain.py [도메인]

종료 코드 0 = 세 검사 모두 통과. 1 = 미연결/불일치.
표준 라이브러리만 사용한다(추가 설치 없음).
"""
from __future__ import annotations

import json
import ssl
import sys
import urllib.request

DOMAIN = sys.argv[1] if len(sys.argv) > 1 else 'shorts.codeb.app'
MARKER = 'Shorts Studio'


def doh(name: str, rtype: str) -> dict:
    url = f'https://dns.google/resolve?name={name}&type={rtype}'
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.load(r)


def check_dns() -> bool:
    print(f'1) DNS — {DOMAIN}')
    for rtype in ('CNAME', 'A'):
        try:
            ans = doh(DOMAIN, rtype)
        except Exception as e:  # noqa: BLE001
            print(f'   {rtype}: 질의 실패 {e}')
            continue
        records = [a['data'] for a in ans.get('Answer', [])]
        print(f'   {rtype}: {records or "응답 없음"}')
        if records:
            return True
    return False


def check_https() -> bool:
    print(f'2) HTTPS — https://{DOMAIN}')
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(f'https://{DOMAIN}', timeout=15, context=ctx) as r:
            body = r.read(200_000).decode('utf-8', 'replace')
            print(f'   HTTP {r.status}, {len(body)} bytes, cert OK')
    except Exception as e:  # noqa: BLE001
        print(f'   실패: {e}')
        return False
    print(f'3) 본문 마커 — "{MARKER}"')
    ok = MARKER in body
    print('   ' + ('있음' if ok else '없음 (다른 사이트가 붙었을 수 있음)'))
    return ok


if __name__ == '__main__':
    d = check_dns()
    h = check_https() if d else False
    print('\n결과: ' + ('연결됨' if (d and h) else '미연결 — docs/CODEB_APP.md 2절 절차 필요'))
    sys.exit(0 if (d and h) else 1)
