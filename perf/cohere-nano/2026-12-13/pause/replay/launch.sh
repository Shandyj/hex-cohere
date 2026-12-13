#!/bin/bash
set -euo pipefail
export d="$(cd "$(dirname "$0")" && pwd)" RUSTUP_TOOLCHAIN=1.100.1
export GGML_METAL_TENSOR_DISABLE=1 HEX_NO_AUDIO=1 HEX_APPLICATION_SUPPORT_DIR="$d/support" HEX_VAD_MODEL="${HEX_VAD_MODEL:-$HOME/Library/Application Support/hex/models/silero-vad-v6.2-F32.gguf}"
export HEX_PAUSE_STUDY="$d"
export HEX_MODES="${HEX_MODES:-off,h380,h300,h360,single300,sunKeep,sunSkip}" HEX_REPEATS=1 HEX_CASES="${HEX_CASES:-all.txt}" HEX_OUT="${HEX_OUT:-results.jsonl}"
test ! -e "$d/$HEX_OUT"
executable="$(sed -nE 's/^.* Running unittests src\/main.rs \(([^)]*)\)$/\1/p' "$d/compile2.log" | tail -1)"
"$executable" --ignored --exact dictation::pause_study::compare --nocapture --test-threads=1
