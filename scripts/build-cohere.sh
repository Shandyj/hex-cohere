#!/bin/bash
# Serial, offline release build for Hex Metal. Signing is a separate operation.
set -euo pipefail
umask 077
ulimit -c 0
ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
cd "$ROOT"
source "$ROOT/scripts/lib.sh"
[[ $# == 0 && "$(uname -sm)" == "Darwin arm64" ]] || {
  echo "Usage on Apple Silicon: scripts/build-cohere.sh (see docs/hex-metal-packaging.md)" >&2
  exit 2
}
export BLOOD_TOOLCHAIN=local
# Avoid inheriting a newer deployment target from the host's active SDK.
export MACOSX_DEPLOYMENT_TARGET=26.0
export GIT_NO_REPLACE_OBJECTS=1 GIT_NO_LAZY_FETCH=1 GIT_TERMINAL_PROMPT=0
out="$ROOT/.build/cohere"
[[ ! -L .build && ! -L "$out" ]] || { echo "Unexpected build directory link" >&2; exit 1; }
mkdir -p "$out"
stage="$(mktemp -d "$out/stage.XXXXXX")"
trap 'rm -rf "$stage"' EXIT

# Extract the pinned tree, validate the toolchain, record the inputs and apply
# the reviewed Engine.swift changes only in the disposable source directory.
python3 -B scripts/metal_inputs.py prepare "$stage" "$BLOOD"
(
  cd "$stage"
  xcrun swiftc -O -wmo -swift-version 5 -parse-as-library -emit-library \
    -module-name HEXCohereMetalBridge -sdk "$(xcrun --sdk macosx --show-sdk-path)" \
    -target arm64-apple-macosx26.0 -framework Accelerate -framework AVFoundation \
    -framework CoreML -framework Foundation -framework IOKit -framework Metal \
    -Xlinker -install_name -Xlinker '@rpath/libHexCohereMetal.dylib' \
    bridge/*.swift engine/*.swift -o libHexCohereMetal.dylib
)
# Build the three signed, noninteractive helper executables separately. They
# have no dependency on a Python runtime, system scripts or developer tools.
swift_flags=(-O -wmo -swift-version 5 -parse-as-library -sdk "$(xcrun --sdk macosx --show-sdk-path)" -target arm64-apple-macosx26.0)
xcrun swiftc "${swift_flags[@]}" -module-name HexLibrary -framework Foundation -framework CryptoKit \
  tools/hex_library/*.swift -lsqlite3 -o "$stage/hex-library"
xcrun swiftc "${swift_flags[@]}" -module-name HexUpdate -framework Foundation -framework Security -framework CryptoKit \
  -lz tools/hex_update/*.swift -o "$stage/hex-update"
xcrun swiftc "${swift_flags[@]}" -module-name HexRustView -framework Foundation -framework CryptoKit \
  tools/hex_rust_view/*.swift -lsqlite3 -o "$stage/hex-rust-view"
db="${BLOOD_DB:-$ROOT/.blood/store}"
branch="${BLOOD_BRANCH:-main}"
if [[ ! -d "$db" ]]; then
  "$BLOOD" --db "$db" --store-branch "$branch" load --stage-only "$ROOT"
fi
"$BLOOD" --db "$db" --store-branch "$branch" build hex_cmd.main --release -o "$stage/blood-hex"
"$BLOOD" --db "$db" --store-branch "$branch" build hex_dsp.c --emit cdylib -o "$stage/libhex_dsp.dylib"

# The receipt moves last. Packaging refuses mixed generations and stale inputs.
python3 -B scripts/metal_inputs.py finish "$stage" "$BLOOD"
echo "Staged arm64 desktop, DSP and Swift with matching kernels in .build/cohere"
