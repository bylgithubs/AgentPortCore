#!/usr/bin/env bash
set -euo pipefail

OUT="${1:-./.secrets}"
mkdir -p "$OUT"

generate_password() {
  openssl rand -base64 32 | tr -d '\n' | cut -c1-32
}

echo "==> Generating AgentPortCore secrets -> $OUT"

cat > "$POSTGRES_FILE" 2>/dev/null || true
POSTGRES_FILE="$OUT/langgraph_db_password.txt"
GRAFANA_FILE="$OUT/grafana_admin_password.txt"
ALERT_FILE="$OUT/alertmanager_webhook_url.txt"
LLM_FILE="$OUT/llm_api_key.txt"

generate_password > "$POSTGRES_FILE"
generate_password > "$GRAFANA_FILE"

echo "https://oapi.dingtalk.com/robot/send?access_token=REPLACE_ME" > "$ALERT_FILE"
echo "${AGENTPORTCORE_LLM_API_KEY:-sk-REPLACE_ME}" > "$LLM_FILE"

chmod 600 "$OUT"/*.txt

echo "==> Done. Secrets generated:"
ls -la "$OUT"
echo ""
echo "==> To use with docker-compose:"
echo "    docker compose --env-file .env -f docker-compose.yml -f docker-compose.secrets.yml up -d"
