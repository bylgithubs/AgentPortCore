#!/usr/bin/env bash
# AWS KMS 密钥集成脚本 — 实施方案6.2.
# PG_APP_KEY (pgcrypto对称密钥) 从 AWS KMS 解密后注入 K8s Secret.
# 生产部署前运行此脚本更新 agentportcore-secrets 的 pg-app-key.
#
# 前置条件: aws cli configured, 或环境变量 AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY/AWS_REGION
#
# 用法:
#   export KMS_KEY_ID=alias/agentportcore-pgcrypto
#   export K8S_NAMESPACE=multiagent
#   ./scripts/deploy-secrets.sh

set -euo pipefail

KMS_KEY_ID="${KMS_KEY_ID:-alias/agentportcore-pgcrypto}"
K8S_NAMESPACE="${K8S_NAMESPACE:-multiagent}"

echo "=== AgentPortCore KMS → K8s Secret 部署 ==="
echo "KMS Key:  ${KMS_KEY_ID}"
echo "Namespace: ${K8S_NAMESPACE}"

if ! command -v aws &> /dev/null; then
    echo "❌ aws cli not found"
    exit 1
fi

if ! command -v kubectl &> /dev/null; then
    echo "❌ kubectl not found"
    exit 1
fi

echo ""
echo "1. 从 KMS 解密 PG_APP_KEY..."
PG_APP_KEY_B64=$(aws kms decrypt \
    --key-id "${KMS_KEY_ID}" \
    --ciphertext-blob fileb://<(echo "${PG_APP_KEY_ENCRYPTED:-}" | base64 -d) \
    --output text \
    --query Plaintext 2>/dev/null || echo "")

if [ -z "${PG_APP_KEY_B64}" ]; then
    echo "⚠️  PG_APP_KEY_ENCRYPTED 未设置或 KMS 解密失败."
    echo "   本地开发: 直接 export PG_APP_KEY=local-dev-pgcrypto-key 跳过此脚本"
    echo "   生产环境: kubectl create secret generic agentportcore-secrets -n ${K8S_NAMESPACE} \\"
    echo "     --from-literal=pg-app-key=\$(aws kms decrypt ...)"
    exit 0
fi

echo "   ✅ PG_APP_KEY 解密成功"

echo ""
echo "2. 更新 K8s Secret agentportcore-secrets..."
kubectl create secret generic agentportcore-secrets \
    --namespace "${K8S_NAMESPACE}" \
    --from-literal=pg-app-key="${PG_APP_KEY_B64}" \
    --from-literal=pg-dsn="${PG_DSN:-postgresql://postgres:changeme@pg-primary.multiagent.svc.cluster.local:5432/multiagent}" \
    --from-literal=redis-url="${REDIS_URL:-redis://redis-master.multiagent.svc.cluster.local:6379/0}" \
    --from-literal=langsmith-api-key="${LANGSMITH_API_KEY:-}" \
    --dry-run=client -o yaml | kubectl apply -f -

echo "   ✅ Secret 更新完成"

echo ""
echo "3. 重启 Worker Deployment 使密钥生效..."
kubectl rollout restart deployment/agentportcore-worker -n "${K8S_NAMESPACE}" 2>/dev/null || true
kubectl rollout restart deployment/pg-redis-relay -n "${K8S_NAMESPACE}" 2>/dev/null || true

echo ""
echo "=== 部署完成 ✅ ==="