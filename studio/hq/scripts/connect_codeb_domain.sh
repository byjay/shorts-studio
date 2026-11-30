#!/usr/bin/env bash
# shorts.codeb.app → Cloudflare Pages(shorts-studio) 커스텀 도메인 연결.
# 필요한 토큰 권한: Pages:Edit, Zone:DNS:Edit (계정 소유자만 발급 가능)
#
#   CF_ACCOUNT_ID=... CF_API_TOKEN=... bash scripts/connect_codeb_domain.sh [도메인] [프로젝트]
#
# 토큰이 없으면 아무것도 하지 않고 안내만 출력한다(대시보드 절차는 docs/CODEB_APP.md).
set -euo pipefail

DOMAIN="${1:-shorts.codeb.app}"
PROJECT="${2:-shorts-studio}"

if [[ -z "${CF_ACCOUNT_ID:-}" || -z "${CF_API_TOKEN:-}" ]]; then
  cat <<'EOF'
[중단] CF_ACCOUNT_ID / CF_API_TOKEN 이 없습니다.
  대시보드로 하세요(2분): Workers & Pages → shorts-studio → Custom domains
  → Set up a custom domain → shorts.codeb.app → Activate.
  자세한 절차: docs/CODEB_APP.md
EOF
  exit 2
fi

echo "→ Pages 프로젝트 '$PROJECT' 에 '$DOMAIN' 추가 요청"
RESP=$(curl -sS -X POST \
  "https://api.cloudflare.com/client/v4/accounts/${CF_ACCOUNT_ID}/pages/projects/${PROJECT}/domains" \
  -H "Authorization: Bearer ${CF_API_TOKEN}" \
  -H "Content-Type: application/json" \
  --data "{\"name\":\"${DOMAIN}\"}")

echo "$RESP" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps(d.get("result") or d.get("errors"), ensure_ascii=False, indent=1))'

echo "$RESP" | python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin).get("success") else 1)' \
  || { echo "[실패] 위 오류를 확인하세요. 이미 추가된 도메인이면 대시보드에서 상태만 확인하면 됩니다."; exit 1; }

echo "→ 검증"
python3 "$(dirname "$0")/verify_codeb_domain.py" "$DOMAIN"
