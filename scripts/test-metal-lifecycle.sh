#!/bin/bash
# Run inside the same exclusive compute lock as other model tests, after the
# Swift build. The two installed model stores are read-only inputs.
set -euo pipefail
umask 077
ulimit -c 0
ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
source "$ROOT/scripts/lib.sh"
[[ $# == 2 && "$1" == /* && "$2" == /* ]] || {
  echo "Usage: scripts/test-metal-lifecycle.sh APPLICATION_SUPPORT_DIR SILERO_GGUF" >&2
  exit 2
}
export CHECK_SUPPORT="$1" HEX_APPLICATION_SUPPORT_DIR="$1/hex"
work="$(mktemp -d /tmp/hex-life.XXXXXX)"
trap 'rm -rf "$work"' EXIT
export HOME="$work/home" TMPDIR="$work/tmp" CFFIXED_USER_HOME="$work/home"
export CHECK_PROFILE="$HOME/Library/Application Support/Hex Metal"
export XDG_CACHE_HOME="$work/cache" BLOOD_HEX_SILENT=1
unset BLOOD_HEX_HOME BLOOD_HEX_MODEL CHECK_AGAIN
src="$work/source"
bin="$work/Contents/MacOS"
swift="${METAL_SWIFT_STAGE:-$ROOT/.build/cohere}"
mkdir -p "$src" "$bin" "$work/Contents/Resources" "$CHECK_PROFILE" "$TMPDIR" "$XDG_CACHE_HOME"
cp -cR "$ROOT"/{cmd,libs,pkg,resources,shaders,src,tools,vendor,workspace.blood} "$src/"
cp -cR "$swift"/{libHexCohereMetal.dylib,CohereMetalKernels} "$bin/"
cp "$2" "$work/Contents/Resources/silero-vad-v6.2-F32.gguf"
cp "$ROOT/evals/metal_lifecycle/check.blood" "$src/src/metal_check.blood"
cd "$src"
python3 -B - <<'PY'
from pathlib import Path
p = Path('src/main.blood')
s = p.read_text()
start = s.index('    let opts = match parse_cli_args(std.os.args())')
assert s[start:].rstrip().endswith('}')
p.write_text(s[:start] + '    check_model_lifecycle()\n}\n')
PY
"$BLOOD" --db "$work/store" --store-branch main load --stage-only "$src"
"$BLOOD" --db "$work/store" --store-branch main build hex_cmd.main --release -o "$bin/verify"
"$bin/verify"
CHECK_AGAIN=1 "$bin/verify"
