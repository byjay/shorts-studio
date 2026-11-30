# GitHub Actions 에 QA 게이트 붙이는 방법 (권한 필요)

이 저장소에 연결된 GitHub App 은 `.github/workflows/` 파일을 수정할 권한(`workflows`)이 없어
워크플로 변경을 푸시할 수 없다. 아래 블록을 `render-shorts.yml` 의
`Render + QA + report` 스텝 **뒤**에 붙여 주면, 그때부터 QA 실패 = 출고 차단이 CI에서 강제된다.

```yaml
      - name: HQ QA gate (voice / photos / review)
        if: steps.select.outputs.count != '0'
        run: |
          set -eo pipefail
          shopt -s nullglob
          for d in out/hq/*/; do
            id=$(basename "$d")
            echo "QA: $id"
            python3 studio/hq/qa_gate.py "$id" ${SHORTS_ALLOW_VOICE_FALLBACK:+--allow-voice-fallback}
          done
```

그리고 `env:` 블록에 한 줄:

```yaml
      SHORTS_VOICE_PROFILE: ${{ vars.SHORTS_VOICE_PROFILE || 'john' }}
      SHORTS_ALLOW_VOICE_FALLBACK: ${{ vars.SHORTS_ALLOW_VOICE_FALLBACK }}
```

로컬에서는 지금도 게이트가 강제된다:

```bash
SHORTS_VOICE_PROFILE=john python3 studio/hq/qa_gate.py 02-qcy-t13
# 복제 음성이 아니면 FAIL(종료코드 1) — --allow-voice-fallback 없이는 출고 금지
```
