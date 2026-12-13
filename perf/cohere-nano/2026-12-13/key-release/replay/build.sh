#!/bin/bash
# Run from an unpacked kit with its own clean source directory named study.
set -eu
umask 077
variant=${1:-key3}
case "$variant" in key1|key2|key3) ;; *) exit 2;; esac
export D="$(cd "$(dirname "$0")" && pwd)"
cd "$D"
test -d study/.git && test ! -L study
test "$(git -C study rev-parse HEAD)" = 89c55746b4693888238d737855d345624ce628ea
test "$(git -C study/native/cohere_metal/cohere-metal rev-parse HEAD)" = e7611bee7006809b59dbf3233b163e1f16e95718
test -z "$(git -C study status --porcelain)"
test ! -e study/target
test ! -e support/models
export RUSTUP_TOOLCHAIN=1.100.1 HEX_PAUSE_STUDY="$D" HEX_NO_AUDIO=1
export GGML_METAL_TENSOR_DISABLE=1 HEX_APPLICATION_SUPPORT_DIR="$D/support"
models="${HEX_BENCH_MODELS:-$HOME/Library/Application Support/hex-test/models}"
export HEX_VAD_MODEL="${HEX_VAD_MODEL:-$models/silero-vad-v6.2-F32.gguf}"
test -d "$models/cohere-metal-nano-q8q4" && test -f "$HEX_VAD_MODEL"
mkdir -p support bin results analysis logs data report
ln -s "$models" support/models
cd study
git apply --check "$D/$variant.patch"
git apply "$D/$variant.patch"
git add -N src/dictation/pause_study.rs src/dictation/release_tail/
# Work around this revision's existing format and source-size failures in the disposable tree.
rustfmt --edition 2024 --config skip_children=true crates/capture/src/capture.rs src/transcription/subtitle_credits.rs
export GIT_INDEX_FILE="$D/temp-index"
cp .git/index "$GIT_INDEX_FILE"
git update-index --force-remove ios/HEXShared/FullKeyboard/Autocorrect/AutocorrectEngine.swift
if command -v cargo-nextest >/dev/null 2>&1;then
 echo "Use a PATH with Rust and Cargo and without optional cargo-nextest for this fallback-runner recipe." >&2; exit 2
fi
cargo() {
 if [[ "$1" == test ]]; then shift; command cargo test --release --bin hex "$@"; else command cargo "$@"; fi
}
export -f cargo
scripts/check pause_study::compare --ignored --nocapture --test-threads=1 >"$D/logs/build" 2>&1 || { tail -30 "$D/logs/build"; exit 1; }
test_binary="$(sed -nE 's/^.* Running unittests src\/main.rs \(([^)]*)\)$/\1/p' "$D/logs/build" | tail -1)"
test -x "$test_binary"
cp "$test_binary" "$D/bin/$variant"
cp -R target/release/CohereMetalKernels "$D/bin/"
echo 'Built the local benchmark runner.'
