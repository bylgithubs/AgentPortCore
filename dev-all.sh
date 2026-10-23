#!/bin/zsh
cd "$PROJECT_DIR$"

PIDS=()
cleanup() {
  echo ""
  echo "=== Stopping all services ==="
  for pid in "${PIDS[@]}"; do
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null
      echo "  stopped pid=$pid"
    fi
  done
  wait 2>/dev/null
  exit 0
}
trap cleanup SIGINT SIGTERM

echo "============================================"
echo "  AgentPortCore - Dev All Backend"
echo "============================================"
echo ""

.venv/bin/python -m uvicorn agentportcore.engine.server.main:app \
  --host 0.0.0.0 --port 5050 --reload &
PIDS+=($!)
echo "[5050] Engine API  started  pid=${PIDS[-1]}"

sleep 2

.venv/bin/python -m uvicorn agentportcore.engine.worker.main:app \
  --host 0.0.0.0 --port 5051 --reload &
PIDS+=($!)
echo "[5051] Engine Worker started pid=${PIDS[-1]}"

sleep 2

.venv/bin/python -m uvicorn agentportcore.apps.product_a.server.main:app \
  --host 0.0.0.0 --port 5060 --reload &
PIDS+=($!)
echo "[5060] Product A  started  pid=${PIDS[-1]}"

echo ""
echo "============================================"
echo "  All services started! Press Ctrl+C to stop."
echo "============================================"

wait