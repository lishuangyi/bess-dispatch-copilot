#!/usr/bin/env bash
# Phase 3D stage 1 (docs/confirm_release_experiment.md), CPU only, no model. Needs BESS_ARTIFACT_ROOT.
#   scripts/agent/phase3d.sh episodes [DIR]    # the 24 episode days in six parallel shards (DIR: episodes)
#   scripts/agent/phase3d.sh parity            # M7: P1 of phase 3B with the new code, and the rules arm with an empty ledger
#   scripts/agent/phase3d.sh report            # M6-M9 of `episodes`, with `episodes2` as the second run
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${BESS_ARTIFACT_ROOT:?set it to the bess-da-arbitrage checkout}"
OUT=results/agent/phase3d
PY=.venv/bin/python

case "$1" in
  episodes)
    D=$OUT/${2:-episodes}
    [[ ! -e $D ]] || { echo "$D exists" >&2; exit 1; } # a report must not mix two runs
    mkdir -p "$D"
    pids=() bad=0
    for i in 1 2 3 4 5 6; do
      $PY -m copilot.agent.hold_episodes run --out "$D" --shard $i/6 > "$D/shard-$i.log" 2>&1 &
      pids+=($!)
    done
    for p in "${pids[@]}"; do wait "$p" || bad=1; done
    tail -qn 1 "$D"/shard-*.log
    exit $bad ;;
  parity)
    $PY -m copilot.agent.hold_episodes empty --out $OUT/empty
    PARITY_OUT=$OUT scripts/agent/phase3b.sh parity ;;
  report)
    $PY -m copilot.agent.hold_episodes report $OUT/episodes --second $OUT/episodes2 ;;
esac
