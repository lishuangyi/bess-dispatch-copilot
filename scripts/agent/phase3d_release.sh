#!/usr/bin/env bash
# Phase 3D stage 2 (docs/confirm_release_experiment.md): floor and proposals on a case file. Local model only.
#   scripts/agent/phase3d_release.sh qwen     # start the pinned llama-server, record every answer, repeat every 8th case, stop it
#   scripts/agent/phase3d_release.sh report   # no model
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT=${OUT:-results/agent/phase3d_release/sealed}
CASES=${CASES:-evals/release/sealed_cases.yaml}
GGUF=${GGUF:-$HOME/code/BESS_agent/models/qwen3.5-4b-q4_k_m-text.gguf}
SERVER=${SERVER:-$HOME/code/llama.cpp/build/bin/llama-server}
EVAL=(.venv/bin/python -m copilot.agent.release_eval)
mkdir -p "$OUT/repeat"

case "$1" in
  qwen) # the server flags are those of phase 3C
    curl -sf http://127.0.0.1:8081/health > /dev/null && { echo "port 8081 is in use"; exit 1; }
    "$SERVER" -m "$GGUF" -a qwen3.5-4b-text -c 12288 -ngl 99 -np 1 -nocb --no-cache-prompt --cache-reuse 0 --cache-ram 0 \
      -s 0 --reasoning auto --host 127.0.0.1 --port 8081 > "$OUT/llama_server.log" 2>&1 &
    pid=$!
    trap 'kill $pid 2>/dev/null; wait $pid 2>/dev/null || true' EXIT
    for _ in $(seq 60); do curl -sf http://127.0.0.1:8081/health > /dev/null && break; sleep 1; done
    curl -sf http://127.0.0.1:8081/health > /dev/null || { echo "llama-server did not start, see $OUT/llama_server.log"; exit 1; }
    "${EVAL[@]}" record --cases $CASES --out "$OUT"
    if [ -z "${NO_REPEAT:-}" ]; then
      "${EVAL[@]}" record --cases $CASES --out "$OUT/repeat" --every 8
      .venv/bin/python -m copilot.agent.clarify_eval same "$OUT/qwen_recording.jsonl" "$OUT/repeat/qwen_recording.jsonl"
    fi ;;
  report) "${EVAL[@]}" report --cases $CASES --out "$OUT" ${LABELS:+--labels "$LABELS"} ${REPORT_LANG:+--lang "$REPORT_LANG"} ${VERBOSE:+--verbose} ;;
esac
