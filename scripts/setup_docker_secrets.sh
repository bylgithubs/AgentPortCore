#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════
# AgentPortCore 生产 Docker Secrets 创建脚本
# 用法: bash scripts/setup_docker_secrets.sh .env.production.secrets
# .env.production.secrets 格式: KEY=VALUE (每行一条, 不含引号)
# ═══════════════════════════════════════════════════════════

set -euo pipefail

SECRETS_FILE="${1:-.env.production.secrets}"

if [ ! -f "$SECRETS_FILE" ]; then
    echo "ERROR: $SECRETS_FILE not found"
    echo "  Create it from .env.production.example with only secret values"
    echo "  NEVER commit .env.production.secrets to git!"
    exit 1
fi

declare -A SECRET_MAP=(
    ["AGENTPORTCORE_DB_PASSWORD"]="db_password"
    ["AGENTPORTCORE_LLM_API_KEY"]="llm_api_key"
    ["AGENTPORTCORE_LANGFUSE_SECRET_KEY"]="langfuse_secret_key"
    ["AGENTPORTCORE_KNOWLEDGE_MILVUS_PASSWORD"]="knowledge_milvus_password"
    ["AGENTPORTCORE_KNOWLEDGE_NEO4J_PASSWORD"]="knowledge_neo4j_password"
    ["AGENTPORTCORE_OBJECT_STORE_SECRET_KEY"]="object_store_secret_key"
)

create_secret() {
    local env_key="$1"
    local secret_name="$2"
    local value

    value=$(grep "^${env_key}=" "$SECRETS_FILE" | head -1 | cut -d'=' -f2-)
    if [ -z "$value" ]; then
        echo "SKIP: $env_key not set in $SECRETS_FILE"
        return 0
    fi

    if docker secret ls | grep -q "^${secret_name} "; then
        echo "  Removing existing secret: $secret_name"
        docker secret rm "$secret_name" > /dev/null
    fi

    echo -n "$value" | docker secret create "$secret_name" - > /dev/null
    echo "  CREATED: $secret_name (from $env_key)  [len=${#value}]"
}

echo "=== AgentPortCore Docker Secrets Setup ==="
echo "  Source: $SECRETS_FILE"
echo "  Time: $(date -u)"
echo ""

for env_key in "${!SECRET_MAP[@]}"; do
    create_secret "$env_key" "${SECRET_MAP[$env_key]}"
done

echo ""
echo "=== Result ==="
docker secret ls | grep -E "db_password|llm_api_key|langfuse|milvus|neo4j|object_store"
echo ""
echo "✓ All secrets ready for docker-compose.prod.yml"
echo "  Next: docker compose -f docker-compose.prod.yml up -d"
