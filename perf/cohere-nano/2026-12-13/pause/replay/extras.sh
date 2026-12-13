#!/bin/bash
set -euo pipefail
d="$(cd "$(dirname "$0")" && pwd)"
export HEX_MODES=single,h380 HEX_CASES=overlap.txt HEX_OUT=overlap.jsonl
bash "$d/launch.sh"
