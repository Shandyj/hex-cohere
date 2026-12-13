set -eu
cd "$D/study"
export RUSTUP_TOOLCHAIN=1.100.1
args=()
for path in target/release/build/*/*/out; do args+=(-L "dependency=$path"); done
args+=(--extern "transcribe_cpp=$(find target/release/build -name 'libtranscribe_cpp-*.rlib' | head -1)")
rustc --edition 2024 -O "${args[@]}" -L target/release/build/transcribe-cpp-sys/*/out/lib -l c++ -l framework=Accelerate -l framework=Metal -l framework=Foundation "$D/code/gate.rs" -o "$D/bin/gate"
