#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
target_dir="${CARGO_TARGET_DIR:-$root/target}"
profile="${HEX_SMOKE_PROFILE:-debug}"

model_dir="${1:-${COHERE_METAL_MODEL_DIR:-$HOME/.cache/cohere-metal/nano-q8q4}}"
short_wav="${2:-${COHERE_SHORT_WAV:-}}"
long_wav="${3:-${COHERE_LONG_WAV:-}}"

if [ -z "$short_wav" ] || [ -z "$long_wav" ]; then
  echo "Usage: $0 [model_dir] <short.wav> <long.wav>" >&2
  echo "Or set COHERE_SHORT_WAV and COHERE_LONG_WAV." >&2
  exit 2
fi

if [ ! -d "$model_dir" ]; then
  echo "ERROR: model folder not found: $model_dir" >&2
  exit 1
fi
if [ ! -f "$short_wav" ] || [ ! -f "$long_wav" ]; then
  echo "ERROR: WAV fixture not found ($short_wav, $long_wav)" >&2
  exit 1
fi

find_bridge_obj() {
  build_dir="$target_dir/$profile/build"
  if [ ! -d "$build_dir" ]; then
    return 1
  fi
  # Cargo profiles can contain old objects from before the striped kernel ABI.
  find "$build_dir" -type f -name 'cohere_metal.o' -exec ls -t {} + 2>/dev/null |
    while IFS= read -r obj; do
      out_dir=$(dirname "$obj")
      if [ -f "$out_dir/cohere_metal.stamp" ] &&
         cmp -s "$out_dir/Kernels.metal" "$kernels_src/Kernels.metal"; then
        printf '%s\n' "$obj"
        break
      fi
    done
}

kernels_src="$target_dir/$profile/CohereMetalKernels"
cohere_obj=$(find_bridge_obj || true)
if [ -z "$cohere_obj" ] || [ ! -d "$kernels_src" ]; then
  echo "Building cohere_metal.o via cargo check --locked --bin hex..." >&2
  cargo_profile="$profile"
  if [ "$profile" = debug ]; then cargo_profile=dev; fi
  (cd "$root" && cargo check --locked --bin hex --profile "$cargo_profile") >&2
  cohere_obj=$(find_bridge_obj || true)
fi

if [ -z "$cohere_obj" ] || [ ! -f "$cohere_obj" ]; then
  echo "ERROR: cohere_metal.o not found under $target_dir/$profile/build" >&2
  exit 1
fi
if [ ! -d "$kernels_src" ]; then
  echo "ERROR: CohereMetalKernels not found at $kernels_src" >&2
  exit 1
fi

dev_dir=$(xcode-select -p)
sdk_path=$(xcrun --sdk macosx --show-sdk-path)
swift_sdk_lib="$sdk_path/usr/lib/swift"
swift_tc_lib="$dev_dir/Toolchains/XcodeDefault.xctoolchain/usr/lib/swift/macosx"
swift_55_lib="$dev_dir/Toolchains/XcodeDefault.xctoolchain/usr/lib/swift-5.5/macosx"

tmp_base="${TMPDIR:-/tmp}"
work_dir=$(mktemp -d "${tmp_base%/}/hex-cohere-smoke.XXXXXX")
trap 'rm -rf "$work_dir"' EXIT

native="$root/native/cohere_metal"
sed 's/final class Detokenizer/final class UpstreamDetokenizer/' \
  "$native/cohere-metal/Sources/CohereMetal/Tokenizer.swift" > "$work_dir/UpstreamDetokenizer.swift"
xcrun swiftc -O "$work_dir/UpstreamDetokenizer.swift" "$native/Detokenizer.swift" \
  "$native/DetokenizerTests.swift" -o "$work_dir/test-detokenizer"
"$work_dir/test-detokenizer" "$model_dir" "$work_dir"

app_dir="$work_dir/Smoke.app"
exe="$app_dir/Contents/MacOS/smoke"
resources_dir="$app_dir/Contents/Resources"
mkdir -p "$app_dir/Contents/MacOS" "$resources_dir"
cp -R "$kernels_src" "$resources_dir/CohereMetalKernels"
kernel="$resources_dir/CohereMetalKernels/Kernels.metal"
cmp "$(dirname "$cohere_obj")/Kernels.metal" "$kernel"
grep -qF 'kernel void sub_conv0_striped(' "$kernel"
grep -qF 'kernel void sub_dw_striped(' "$kernel"

cat >"$app_dir/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>smoke</string>
  <key>CFBundleIdentifier</key>
  <string>anomaly.hex.cohere-smoke</string>
  <key>CFBundleName</key>
  <string>Smoke</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
</dict>
</plist>
EOF

echo "Linking smoke harness against $cohere_obj"
xcrun clang \
  -Wall -Wextra -Werror -O2 \
  -mmacosx-version-min=15.0 \
  -I"$root/native/cohere_metal" \
  "$root/native/cohere_metal/smoke.c" \
  "$cohere_obj" \
  -L"$swift_sdk_lib" \
  -L"$swift_tc_lib" \
  -Wl,-rpath,/usr/lib/swift \
  -Wl,-rpath,"$swift_55_lib" \
  -Wl,-rpath,"$swift_tc_lib" \
  -framework Accelerate \
  -framework AVFoundation \
  -framework CoreML \
  -framework Foundation \
  -framework IOKit \
  -framework Metal \
  -o "$exe"

if [ -e "$app_dir/Contents/MacOS/CohereMetalKernels" ]; then
  echo "ERROR: CohereMetalKernels must not exist beside executable" >&2
  exit 1
fi

echo "=== 1. Smoke run from $app_dir (path (a): Contents/Resources/CohereMetalKernels) ==="
"$exe" "$model_dir" "$short_wav" "$long_wav"

echo "=== 2. HEX_COHERE_METAL_UNSUPPORTED=1 check ==="
HEX_COHERE_METAL_UNSUPPORTED=1 "$exe" --check-unsupported

echo "=== 3. Missing kernels check (removing Contents/Resources/CohereMetalKernels) ==="
rm -rf "$resources_dir/CohereMetalKernels"
"$exe" --check-missing-kernels "$model_dir"

echo "=== All smoke checks passed ==="
