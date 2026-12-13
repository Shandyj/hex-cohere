set -eu
cd "$D/study"
export RUSTUP_TOOLCHAIN=1.100.1
args=()
for path in target/release/build/*/*/out; do args+=(-L "dependency=$path"); done
for name in transcribe_cpp color_eyre tracing; do args+=(--extern "$name=$(find target/release/build -name "lib$name-*.rlib" | head -1)"); done
rustc -Awarnings --edition 2024 -O "${args[@]}" -L target/release/build/transcribe-cpp-sys/*/out/lib -l c++ -l framework=Accelerate -l framework=Metal -l framework=Foundation "$D/code/tailprob.rs" -o "$D/bin/tailprob"
