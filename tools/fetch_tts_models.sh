#!/usr/bin/env bash
# 내 목소리 복제 나레이션용 로컬 모델 내려받기 (무료·오픈소스, GPU 불필요)
#
#   bash tools/fetch_tts_models.sh            # 실행파일 + CosyVoice3 + ASR 검증모델
#   bash tools/fetch_tts_models.sh --qwen3     # Qwen3-TTS 0.6B도 함께(실행은 메모리 2GiB 제한으로 실패할 수 있음)
#
# 결과물은 models/ 아래에 두고 .gitignore로 커밋에서 제외한다(모델은 저장소에 넣지 않는다).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD/models"
mkdir -p "$ROOT/crispasr" "$ROOT/tts"

# 1) CrispASR 실행 파일 (ggml, CPU) — AVX-512 빌드
if [ ! -x "$ROOT/crispasr/crispasr" ]; then
  URL="https://github.com/CrispStrobe/CrispASR/releases/latest/download/crispasr-linux-x86_64-avx512.tar.gz"
  echo "· crispasr 내려받기: $URL"
  curl -L --fail -o "$ROOT/ca.tar.gz" "$URL"
  tar xzf "$ROOT/ca.tar.gz" -C "$ROOT/crispasr" --strip-components=1
  rm -f "$ROOT/ca.tar.gz"
fi
"$ROOT/crispasr/crispasr" --version | head -3

hf() { # hf <repo> <file> <dest>
  echo "· $2"
  curl -L --fail -o "$3" "https://huggingface.co/$1/resolve/main/$2"
}

# 2) CosyVoice3 0.5B (Apache-2.0) — 파일 3개 합계 ~745MB, 각 512MiB 이하
hf cstr/cosyvoice3-0.5b-2512-GGUF cosyvoice3-llm-q4_k.gguf      "$ROOT/tts/cosyvoice3-llm-q4_k.gguf"
hf cstr/cosyvoice3-0.5b-2512-GGUF cosyvoice3-flow-q8_0.gguf     "$ROOT/tts/cosyvoice3-flow-q8_0.gguf"
hf cstr/cosyvoice3-0.5b-2512-GGUF cosyvoice3-hift-f16.gguf      "$ROOT/tts/cosyvoice3-hift-f16.gguf"
hf cstr/cosyvoice3-0.5b-2512-GGUF cosyvoice3-s3tok-f16.gguf     "$ROOT/tts/cosyvoice3-s3tok-f16.gguf"
hf cstr/cosyvoice3-0.5b-2512-GGUF cosyvoice3-campplus-f16.gguf  "$ROOT/tts/cosyvoice3-campplus-f16.gguf"
hf cstr/cosyvoice3-0.5b-2512-GGUF cosyvoice3-voices.gguf        "$ROOT/tts/cosyvoice3-voices.gguf"

# 3) ASR 검증용 (합성 결과 역검증) — SenseVoice-small
hf cstr/sensevoice-small-GGUF sensevoice-small-f16.gguf         "$ROOT/tts/sensevoice-small-f16.gguf"

# 4) (선택) Qwen3-TTS 0.6B Base (Apache-2.0) — 품질 우선, 메모리 여유 있는 GPU에서
if [ "${1:-}" = "--qwen3" ]; then
  hf cstr/qwen3-tts-0.6b-base-GGUF qwen3-tts-12hz-0.6b-base-q4_k.gguf "$ROOT/tts/qwen3-tts-12hz-0.6b-base-q4_k.gguf"
  hf cstr/qwen3-tts-tokenizer-12hz-GGUF qwen3-tts-tokenizer-12hz.gguf "$ROOT/tts/qwen3-tts-tokenizer-12hz.gguf"
fi

echo
echo "완료. 사용:"
echo "  export CRISPASR_BIN=$ROOT/crispasr/crispasr"
echo "  export CRISPASR_MODELS=$ROOT/tts"
echo "  python3 voice_clone.py doctor"
