#!/bin/sh
set -eu
D="$(cd "$(dirname "$0")" && pwd)"
root="$PWD"
src="$root/native/cohere_metal"
test -f "$src/build.rs"
mkdir -p "$D/build/out"
cp "$src/EncoderScratch.swift" "$D/"
sed -e 's/"-emit-object",/"-emit-executable",/' -e '/\.args(\&swift_sources)/a\
            .arg(std::env::var("PROBE_SWIFT").unwrap())
' "$src/build.rs" > "$D/runner.rs"
printf '\nfn main() {compile();}\n' >> "$D/runner.rs"
rustc --edition 2024 -o "$D/compile" "$D/runner.rs"
TARGET=aarch64-apple-darwin CARGO_MANIFEST_DIR="$root" OUT_DIR="$D/build/out" PROBE_SWIFT="$D/Driver.swift" "$D/compile" > "$D/build.log"
cp "$D/build/out/cohere_metal.o" "$D/nano"
if test -d "$root/target/release/CohereMetalKernels"; then
   diff -rq "$D/CohereMetalKernels" "$root/target/release/CohereMetalKernels"
fi
