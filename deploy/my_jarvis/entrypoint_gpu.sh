#!/usr/bin/env bash
set -euo pipefail

# Start local Ollama daemon on the Cloud Run GPU instance
ollama serve &
OLLAMA_PID=$!

# Pull configured starter model in the background so Cloud Run startup probe stays fast
(
  for _ in $(seq 1 30); do
    if curl -fsS http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
  if [ -n "${MY_JARVIS_OLLAMA_MODEL:-}" ]; then
    ollama pull "${MY_JARVIS_OLLAMA_MODEL}" || true
  fi
) &

trap 'kill "$OLLAMA_PID" 2>/dev/null || true' EXIT
exec my-jarvis serve --host 0.0.0.0 --port "${PORT:-8080}"
