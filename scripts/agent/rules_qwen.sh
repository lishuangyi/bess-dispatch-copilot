#!/usr/bin/env bash
# The long run of rules+qwen (docs/rules_qwen_experiment.md, addendum): the days and faults of phase 2.
#   scripts/agent/rules_qwen.sh run      # start the pinned llama-server and record, about 33 h; run it again to resume
#   scripts/agent/rules_qwen.sh check    # replay from the recording (no model), checks 4, 6 and 7, tables, the answer
#   scripts/agent/rules_qwen.sh status   # days done so far
# START, END and OUT can be set for a trial.
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT=${OUT:-results/agent/rules_qwen/run}
PHASE2=results/agent/phase2
START=${START:-2025-01-01}; END=${END:-2026-06-30}
GGUF=${GGUF:-$HOME/code/BESS_agent/models/qwen3.5-4b-q4_k_m-text.gguf}
SERVER=${SERVER:-$HOME/code/llama.cpp/build/bin/llama-server}
URL=http://127.0.0.1:8081/health
F=()
for m in 2025-0{1..9} 2025-1{0..2} 2026-0{1..6}; do
  for f in "timeout:$m-10:capacity" "derate:$m-20:0.8"; do
    d=${f#*:}; d=${d%%:*}
    if [[ ! $d < $START && ! $d > $END ]]; then F+=(--fault "$f"); fi
  done
done
RUN=(.venv/bin/python -m copilot.agent.run --start "$START" --end "$END" --info-time 08:30 "${F[@]}" --brain rules+qwen)
REPORT=(.venv/bin/python -m copilot.agent.report)
mkdir -p "$OUT/record"

pid=
stop_server() { if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; pid=; fi; }
start_server() {
  curl -sf $URL > /dev/null && { echo "port 8081 is in use"; exit 1; }
  "$SERVER" -m "$GGUF" -a qwen3.5-4b-text -c 12288 -ngl 99 -np 1 -nocb --no-cache-prompt --cache-reuse 0 --cache-ram 0 \
    -s 0 --reasoning auto --host 127.0.0.1 --port 8081 >> "$OUT/llama_server.log" 2>&1 &
  pid=$!
  for _ in $(seq 60); do curl -sf $URL > /dev/null && return; sleep 1; done
  echo "llama-server did not start, see $OUT/llama_server.log"; exit 1
}

case "$1" in
  run)
    trap stop_server EXIT
    for try in 1 2 3 4 5; do  # after three failed model calls in a row the run stops; a new server resumes it
      start_server
      echo "$(date -Is) attempt $try" | tee -a "$OUT/attempts.log"
      if "${RUN[@]}" --out "$OUT/record" >> "$OUT/run.log" 2>&1; then echo "$(date -Is) finished" | tee -a "$OUT/attempts.log"; exit 0; fi
      echo "$(date -Is) stopped: $(tail -n 1 "$OUT/run.log" | cut -c1-300)" | tee -a "$OUT/attempts.log"
      stop_server
    done
    exit 1 ;;
  check)
    "${RUN[@]}" --out "$OUT/replay" --mode replay --recording "$OUT/record/rules_qwen_recording.jsonl"
    "${REPORT[@]}" verify "$OUT/replay" rules_qwen --replay-of "$OUT/record"
    "${REPORT[@]}" reach "$OUT/record" $PHASE2/arms
    if [ "$START $END" = "2025-01-01 2026-06-30" ]; then
      "${REPORT[@]}" table "$OUT" bess=$PHASE2/arms rules=$PHASE2/arms qwen=$PHASE2/qwen rules_qwen="$OUT/record"
    fi ;;
  status)
    cat "$OUT/attempts.log" 2>/dev/null || true
    grep -c '"clock": "12:00", "kind": "\(freeze\|escalate\)"' "$OUT/record/rules_qwen_trace.jsonl" || true
    tail -n 1 "$OUT/record/rules_qwen_trace.jsonl" | cut -c1-60 ;;
  *) echo "run | check | status"; exit 2 ;;
esac
