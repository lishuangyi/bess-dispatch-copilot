#!/usr/bin/env bash
# Phase 2 run (docs/brain_system.md): three arms over 2025-01-01..2026-06-30 with monthly faults.
#   scripts/agent/phase2.sh arms     # bess and rules brain (CPU, minutes)
#   scripts/agent/phase2.sh qwen     # Qwen record run (~30 h; re-run the same command to resume)
#   scripts/agent/phase2.sh replay   # Qwen replay from the recording (check 7)
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT=results/agent/phase2
START=2025-01-01; END=2026-06-30
F=()
for m in 2025-0{1..9} 2025-1{0..2} 2026-0{1..6}; do
  F+=(--fault "timeout:$m-10:capacity" --fault "derate:$m-20:0.8")
done
RUN=(.venv/bin/python -m copilot.agent.run --start $START --end $END --info-time 08:30 "${F[@]}")
case "$1" in
  arms)
    "${RUN[@]}" --brain fixed:S1 --name bess --out $OUT/arms --no-replay
    "${RUN[@]}" --brain rules --out $OUT/arms --no-replay
    ~/code/BESS/.venv/bin/python scripts/agent/replay.py $OUT/arms $START $END bess rules ;;
  qwen)
    mkdir -p $OUT/qwen
    "${RUN[@]}" --brain qwen --out $OUT/qwen ;;
  replay)
    "${RUN[@]}" --brain qwen --out $OUT/qwen_replay --mode replay --recording $OUT/qwen/qwen_recording.jsonl ;;
esac
