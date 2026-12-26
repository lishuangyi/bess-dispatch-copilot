#!/usr/bin/env bash
# Phase 3B stage 1 (docs/text_events_experiment.md), CPU only. Needs BESS_ARTIFACT_ROOT.
#   scripts/agent/phase3b.sh parity            # P1: bess, rules and the Qwen replay, in parallel, then the comparison
#   scripts/agent/phase3b.sh episodes [DIR]    # the 24 episode days in four parallel shards (DIR: episodes)
#   scripts/agent/phase3b.sh report            # P2-P7 of `episodes`, with `episodes2` as the second run, then P8
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${BESS_ARTIFACT_ROOT:?set it to the bess-da-arbitrage checkout}"
OUT=${PARITY_OUT:-results/agent/phase3b} # phase 3D repeats the parity check into its own folder
P2=results/agent/phase2
PY=.venv/bin/python

join() { # wait for every background job; fail if one failed
  local bad=0
  for p in "$@"; do wait "$p" || bad=1; done
  return $bad
}

case "$1" in
  parity)
    mkdir -p $OUT/parity/arms $OUT/parity/qwen
    F=() Q=()
    for m in 2025-0{1..9} 2025-1{0..2} 2026-0{1..6}; do
      F+=(--fault "timeout:$m-10:capacity" --fault "derate:$m-20:0.8")
      if [[ $m < 2025-04 ]]; then Q+=(--fault "timeout:$m-10:capacity" --fault "derate:$m-20:0.8"); fi
    done
    RUN=($PY -m copilot.agent.run --start 2025-01-01 --info-time 08:30 --no-replay)
    "${RUN[@]}" --end 2026-06-30 "${F[@]}" --brain fixed:S1 --name bess --out $OUT/parity/arms > $OUT/parity/bess.log 2>&1 &
    a=$!
    "${RUN[@]}" --end 2026-06-30 "${F[@]}" --brain rules --out $OUT/parity/arms > $OUT/parity/rules.log 2>&1 &
    b=$!
    "${RUN[@]}" --end 2025-03-31 "${Q[@]}" --brain qwen --mode replay --recording $P2/qwen/qwen_recording.jsonl \
      --out $OUT/parity/qwen > $OUT/parity/qwen.log 2>&1 &
    join $a $b $!
    $PY -m copilot.agent.episodes parity --arms $OUT/parity/arms --qwen $OUT/parity/qwen ;;
  episodes)
    D=$OUT/${2:-episodes}
    mkdir -p "$D"
    pids=()
    for i in 1 2 3 4; do
      $PY -m copilot.agent.episodes run --out "$D" --shard $i/4 > "$D/shard-$i.log" 2>&1 &
      pids+=($!)
    done
    join "${pids[@]}"
    tail -qn 1 "$D"/shard-*.log ;;
  report)
    $PY -m copilot.agent.episodes report $OUT/episodes --second $OUT/episodes2
    "${BESS_PYTHON:-$HOME/code/BESS/.venv/bin/python}" scripts/agent/offer_optimum.py $OUT/episodes ;;
esac
