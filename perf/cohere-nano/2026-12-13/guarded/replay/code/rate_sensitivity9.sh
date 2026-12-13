set -eu
export PYTHONUNBUFFERED=1
for packet in 20 10 32;do
 key="local-ring-$packet"
 HEX_REPLAY_PACKET_MS="$packet" "$PY" code/replay.py "$key" local --build bench9 --policy actual48 --seed 91017 --modes full,off,proof,proof18 >"logs/$key" 2>&1 || { echo "error $key"; exit 1; }
 tail -1 "logs/$key"
done
"$PY" code/replay.py local-echo9 local --build bench9 --policy actual --seed 437278 --modes full,off,proof,proof18,proof380 >logs/local-echo9 2>&1
tail -1 logs/local-echo9
for offset in 100 300;do
 key="local-ring-offset-$offset"
 "$PY" code/replay.py "$key" local --build bench9 --policy actual48 --offset "$offset" --seed 31311 --modes full,off,proof,proof18 >"logs/$key" 2>&1 || { echo "error $key"; exit 1; }
 tail -1 "logs/$key"
done
