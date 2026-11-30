# codeb.app 연결 — `shorts.codeb.app`

작성 2026-11-30 · 대상 저장소 `byjay/shorts-studio` · 대상 프로젝트 Cloudflare Pages
`shorts-studio` (현재 주소 `https://shorts-studio-1ey.pages.dev`)

> **상태: 설정 준비 완료, 실제 DNS 변경은 미실행.**
> 이 작업 환경에는 Cloudflare API 토큰도, `wrangler login` 세션도 없다.
> 추측으로 "연결됨"이라고 쓰지 않는다. 아래 절차 중 하나를 계정 주인이 실행하면 끝난다.

## 0. 실측한 현재 상태 (2026-11-30 19:40 KST)

| 항목 | 값 | 확인 방법 |
|---|---|---|
| `codeb.app` 네임서버 | `mimi.ns.cloudflare.com` (Cloudflare 관리 존) | DNS over HTTPS CNAME 질의 |
| `gisa.codeb.app` | 200, Cloudflare 경유(104.21.89.93 / 172.67.139.183), 기사클럽 웹 Pages | `curl -I` |
| `line.codeb.app` | 200, Cloudflare 경유 (경계온) | `curl -I` |
| `shorts.codeb.app` | **레코드 없음(NXDOMAIN)** | DoH CNAME/A 질의 |
| `shorts-studio-1ey.pages.dev` | 200, Cloudflare Pages | `curl -I` |

`gisa`/`line`은 A 레코드가 Cloudflare 프록시 IP로 보인다 → Pages 커스텀 도메인을 붙이면
Cloudflare가 같은 존에 프록시드 CNAME을 자동 생성하고, 외부 질의에는 A로 평탄화되어 보인다.
즉 **존과 Pages 프로젝트가 같은 Cloudflare 계정에 있으면 DNS를 손으로 만들 필요가 없다.**

## 1. 목표 레코드

| Type | Name | Content | Proxy | TTL | 비고 |
|---|---|---|---|---|---|
| CNAME | `shorts` | `shorts-studio-1ey.pages.dev` | Proxied(주황) | Auto | Pages 커스텀 도메인 추가 시 자동 생성 |
| (자동) TXT `_cf-pages-verify.shorts` | | Pages가 발급하는 값 | — | Auto | 존이 다른 계정일 때만 수동 |

- `A`/`AAAA`를 직접 만들지 말 것. Pages 도메인은 CNAME이 정본이고, 프록시가 켜져야
  HTTPS 인증서 자동 발급·HSTS가 gisa/line과 같게 동작한다.
- 서브도메인 깊이 1단계(`shorts.codeb.app`)라 Universal SSL(`*.codeb.app`)로 커버된다.
  `shorts-studio.codeb.app`처럼 2단계를 쓰면 Advanced Certificate가 필요하다.

## 2. 실행 방법 (택 1)

### A. 대시보드 (가장 빠름, 2분)
1. Cloudflare Dashboard → **Workers & Pages** → 프로젝트 **shorts-studio**
2. **Custom domains** → **Set up a custom domain**
3. `shorts.codeb.app` 입력 → **Continue** → **Activate domain**
4. 상태가 `Active`가 되면 완료. (같은 계정이면 DNS 레코드 자동 생성)

### B. API (토큰: `Pages:Edit` + `Zone:DNS:Edit`)
```bash
export CF_ACCOUNT_ID=...        # 대시보드 우측 하단 계정 ID
export CF_API_TOKEN=...         # 위 권한만 가진 토큰
curl -sS -X POST \
  "https://api.cloudflare.com/client/v4/accounts/$CF_ACCOUNT_ID/pages/projects/shorts-studio/domains" \
  -H "Authorization: Bearer $CF_API_TOKEN" -H "Content-Type: application/json" \
  --data '{"name":"shorts.codeb.app"}' | python3 -m json.tool
```
레포에 있는 스크립트로 같은 일을 할 수 있다:
```bash
CF_ACCOUNT_ID=... CF_API_TOKEN=... bash scripts/connect_codeb_domain.sh
```

### C. 배포 자체
- Pages 프로젝트가 이 저장소와 Git 연동돼 있으면 `main` 푸시로 자동 배포된다(현재 사이트가
  `web/` 내용을 서빙 중이라 연동된 것으로 보이나, 대시보드에서 확인 필요).
- 수동 배포: `npx wrangler pages deploy web --project-name shorts-studio`

## 3. 검증

```bash
python3 scripts/verify_codeb_domain.py          # DNS → HTTPS → 본문 마커 순서로 확인
```
통과 조건
1. `shorts.codeb.app` CNAME(또는 평탄화된 A)이 응답할 것
2. `https://shorts.codeb.app` 가 200이고 인증서가 유효할 것
3. 본문에 `Shorts Studio` 문자열이 있을 것 (다른 사이트가 붙는 사고 방지)

## 4. 앱 쪽 연동 (이번 커밋에 포함)

| 위치 | 내용 |
|---|---|
| `wrangler.toml` `[vars]` | `PUBLIC_BASE_URL = "https://shorts.codeb.app"` |
| `studio/hq/publish.py` | 완성 MP4의 공개 주소·QR·공유 문구를 `PUBLIC_BASE_URL` 기준으로 생성 |
| `web/` | 대시보드 상단에 공개 주소 표시(환경변수 없으면 pages.dev 주소로 폴백) |

도메인이 붙기 전에도 `PUBLIC_BASE_URL`만 `https://shorts-studio-1ey.pages.dev`로 두면
같은 코드가 그대로 동작한다. 도메인 활성화 후 변수 한 줄만 바꾸면 된다.

## 5. 남은 확인 (계정 주인만 가능)

- [ ] Pages 프로젝트 `shorts-studio`가 이 GitHub 저장소와 Git 연동돼 있는지
- [ ] `shorts.codeb.app` 커스텀 도메인 추가 (A 또는 B)
- [ ] 활성화 후 `python3 scripts/verify_codeb_domain.py` 통과 확인
