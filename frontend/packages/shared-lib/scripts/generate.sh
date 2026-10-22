#!/usr/bin/env bash
set -euo pipefail

SDK_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PROJECT_ROOT="$(cd "${SDK_DIR}/../../.." && pwd)"

echo "🔧 第 1 步: 从 AgentPortCore 后端导出 OpenAPI spec..."
cd "${PROJECT_ROOT}"
uv run python -c "
import json
from agentportcore.engine.server.main import app
spec = app.openapi()
with open('frontend/packages/shared-lib/openapi.json', 'w') as f:
    json.dump(spec, f, indent=2)
print(f'  openapi.json: {len(json.dumps(spec))} bytes')
" 2>&1 | grep -E "(openapi.json|ERROR)" || true

echo ""
echo "🔧 第 2 步: openapi-typescript 生成..."
cd "${SDK_DIR}"
npx --yes openapi-typescript ./openapi.json -o ./src/types/agentportcore.gen.ts

echo ""
echo "✅ SDK 类型生成完成！"
echo "   文件: ${SDK_DIR}/src/types/agentportcore.gen.ts"
echo "   行数: $(wc -l < "${SDK_DIR}/src/types/agentportcore.gen.ts")"
