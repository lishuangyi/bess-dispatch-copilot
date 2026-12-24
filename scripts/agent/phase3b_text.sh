#!/usr/bin/env bash
# Phase 3B stage 2 (docs/text_events_experiment.md): the text readers on the sealed cases. Local models only, one at a time on the GPU.
#   scripts/agent/phase3b_text.sh qwen     # start the pinned llama-server, record every answer, repeat every 8th case, stop it
#   scripts/agent/phase3b_text.sh tev1     # the same with tev1 on the running Ollama service
#   scripts/agent/phase3b_text.sh report   # no model: replay, deterministic arms, gates
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT=${OUT:-results/agent/phase3b_text}
CASES=${CASES:-evals/text/sealed_cases.yaml}
GGUF=${GGUF:-$HOME/code/BESS_agent/models/qwen3.5-4b-q4_k_m-text.gguf}
SERVER=${SERVER:-$HOME/code/llama.cpp/build/bin/llama-server}
EVAL=(.venv/bin/python -m copilot.agent.text_eval)
mkdir -p "$OUT/repeat"

record() {
  "${EVAL[@]}" record --model "$1" --cases $CASES --out "$OUT"
  "${EVAL[@]}" record --model "$1" --cases $CASES --out "$OUT/repeat" --every 8
  "${EVAL[@]}" same "$OUT/$1_recording.jsonl" "$OUT/repeat/$1_recording.jsonl"
}

case "$1" in
  qwen)
    curl -sf http://127.0.0.1:8081/health > /dev/null && { echo "port 8081 is in use"; exit 1; }
    "$SERVER" -m "$GGUF" -a qwen3.5-4b-text -c 12288 -ngl 99 -np 1 -nocb --no-cache-prompt --cache-reuse 0 --cache-ram 0 \
      -s 0 --reasoning auto --host 127.0.0.1 --port 8081 > "$OUT/llama_server.log" 2>&1 &
    pid=$!
    trap 'kill $pid 2>/dev/null; wait $pid 2>/dev/null || true' EXIT
    for _ in $(seq 60); do curl -sf http://127.0.0.1:8081/health > /dev/null && break; sleep 1; done
    curl -sf http://127.0.0.1:8081/health > /dev/null || { echo "llama-server did not start, see $OUT/llama_server.log"; exit 1; }
    record qwen ;;
  tev1) record tev1 ;;
  report) "${EVAL[@]}" report --cases $CASES --out "$OUT" ${LABELS:+--labels "$LABELS"} ;;
esac
