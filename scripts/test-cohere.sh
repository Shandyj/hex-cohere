#!/usr/bin/env bash
# Local opt-in smoke. No devices, real recordings or transcript output.
set -euo pipefail
umask 077
[[ $# -gt 0 ]] || { echo "Usage: $0 /absolute/path/to/cohere-metal-pack [...]" >&2; exit 2; }
cd "$(dirname "$0")/.."
app="${HEX_METAL_EXECUTABLE:-$PWD/.build/cohere/blood-hex}"
[[ -x "$app" ]] || { echo "Run scripts/build-cohere.sh first" >&2; exit 1; }
out="$(mktemp -d /tmp/hex-cohere.XXXXXX)"
pid=""
cleanup() {
  if [[ -n "$pid" ]]; then
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  fi
  rm -rf "$out"
}
trap cleanup EXIT
export HOME="$out" CFFIXED_USER_HOME="$out" TMPDIR="$out" BLOOD_HEX_HOME="$out/data" BLOOD_HEX_SILENT=1
export BLOOD_HEX_CTL_TIMEOUT=60
unset HEX_COHERE_METAL_UNSUPPORTED
pin=7751b76f18fb2db27aea3417a72740ee1e74e704
repo="${COHERE_METAL_REPO:-$PWD/.toolchain/cohere-metal}"
bin="$(cd "$(dirname "$app")" && pwd -P)"
kernels="$bin/CohereMetalKernels"
if [[ "$bin" == */Contents/MacOS ]]; then kernels="$bin/../Resources/CohereMetalKernels"; fi
for kernel in Alignment Compact Draft Kernels; do
  git -C "$repo" show "$pin:Sources/CohereMetal/$kernel.metal" | cmp - "$kernels/$kernel.metal"
done
ln -s "$bin/libHexCohereMetal.dylib" "$out/"
ln -s "$kernels" "$out/"
mac=libs/hex/host/mac
vendor=libs/hex/host/vendor/transcribe
tiny=libs/hex/host/vendor/tinyasr
clang -fobjc-arc -O2 -Wall -Wextra -Werror -I"$mac" -I"$vendor/include" -I"$tiny/include" \
  "$mac"/tests/cohere_metal_tests.c "$mac"/transcribe_parakeet_hooks.m \
  "$mac"/blood_parakeet_{dec,sme2}.c "$vendor"/lib/lib{transcribe,ggml,ggml-cpu,ggml-metal,ggml-base}.a \
  libs/hex/host/asr_tiny.c "$tiny/lib/libtinyasr.a" -lz -lc++ -framework Accelerate -framework Foundation -framework Metal -framework CoreML -o "$out/cohere-test"
python3 - "$out" "$@" <<'PY'
import hashlib
from pathlib import Path
import sys
import wave

packs = {
    "cohere-metal-full-q8q4-head-q8": (
        "aea790894e03a2fa09a1513f42c6d384c640d7466cce9f8c76280531bab0d052",
        ("82d4147ea0e65c2620bbf2a7127d1142e0ba43c9cd1191fdf5e44b6f5fa70413",)),
    "cohere-metal-nano-q8q4": (
        "611d35c61de34ddea2b4671a5b60ee4dd01d93dd563df1a953e6f509bd55629e",
        ("af3daac0b9a218d74a8322bbe0f0896d6de3fcbc5a801ad195973d39fe0bb9e0",
         "de8e0889760a76b8f28f29ce78341ef1bde7f123b2ca338f1ef4935d7de87bb3")),
}
vocab = "71fdbd5e26b07d5310d59ab46e3dda6e2bc9f143e9ed21a4c47b14ab1604517e"
for root in map(Path, sys.argv[2:]):
    if not root.is_absolute() or root.name not in packs:
        sys.exit("Expected an absolute path to a supported pack")
    weights, index = packs[root.name]
    for name, expected in (("weights.bin", (weights,)), ("index.json", index), ("vocab.json", (vocab,))):
        digest = hashlib.sha256()
        with (root / name).open("rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() not in expected:
            sys.exit(f"Unexpected {root.name} {name} SHA-256")
    print(f"Verified {root.name} weights, index and vocabulary")
for name, count in (("short", 16000), ("long", 35 * 16000 + 1)):
    with wave.open(str(Path(sys.argv[1]) / (name + ".wav")), "wb") as f:
        f.setparams((1, 2, 16000, count, "NONE", "uncompressed"))
        f.writeframes(bytes(2 * count))
PY

ctl() { ./scripts/ctl.sh --socket "$out/ctl.sock" "$@"; }
mkdir "$out/plain"
# A bundle-signed binary taken out of Contents/MacOS loses its signed
# Info.plist. Exercise the missing-runtime error with the staged CLI.
cp .build/cohere/blood-hex "$out/plain/blood-hex"
for model in "$@"; do
  "$out/cohere-test" "$model"
  args=(--model "$model" --transcribe-wav "$out/short.wav")
  "$app" "${args[@]}" >"$out/result"
  grep -q '^meta: backend=cohere-metal mode=offline ' "$out/result"
  grep -Eq '^transcript: *$' "$out/result"
  if "$out/plain/blood-hex" "${args[@]}" >"$out/rejected" 2>&1; then exit 1; fi
  grep -Eq 'Missing or incompatible libHexCohereMetal|bundled Metal runtime|Metal kernels are missing' "$out/rejected"
  if "$app" "${args[@]}" --cpu >"$out/rejected" 2>&1; then exit 1; fi
  grep -q 'requires GPU' "$out/rejected"
  if "$app" "${args[@]}" --stream >"$out/rejected" 2>&1; then exit 1; fi
  grep -q 'does not support streaming' "$out/rejected"
  daemon=(--headless-daemon --db :memory: --socket "$out/ctl.sock" --model "$model" --preload)
  HEX_COHERE_METAL_UNSUPPORTED=1 python3 - "$app" "${daemon[@]}" >"$out/rejected" 2>&1 <<'PY'
import subprocess
import sys
result = subprocess.run(sys.argv[1:], timeout=30)
sys.exit(0 if result.returncode == 1 else 1)
PY
  grep -Eq 'Cohere Metal preload failed|invalid Metal pack' "$out/rejected"
  "$app" "${daemon[@]}" >"$out/daemon.log" 2>&1 &
  pid=$!
  for _ in {1..1200}; do
    if grep -q 'daemon ready' "$out/daemon.log"; then break; fi
    kill -0 "$pid"
    sleep 0.05
  done
  grep -q 'daemon ready' "$out/daemon.log"
  state="$(ctl state)"
  [[ "$state" == *"model_loaded=true backend=cohere-metal"* && "$state" == *"display=headless"* ]]
  for clip in short long; do
    ctl transcribe "$out/$clip.wav" | grep -Eq '^ok [0-9]+ms *$'
  done
  ctl quit >/dev/null
  wait "$pid"
  pid=""
  echo "Passed ${model##*/} CLI, rejection checks and memory-only headless daemon (1 s and 35 s + 1 sample)"
done
