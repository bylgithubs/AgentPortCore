# Langfuse external code-eval executor：复用 engine 完整运行时，在线执行平台 code evaluator。
# 与本地离线 L1 共享 eval.l1_gate 单一事实源，确保线上线下口径一致。
FROM agentportcore-agentportcore-api:latest

WORKDIR /app

# eval 评测体系（含 golden trace 数据集）+ 测试源码（L1 ast_test_presence 子项扫描 test_ 函数）
COPY eval/ /app/eval/
COPY tests/ /app/tests/
COPY engine/tests/ /app/engine/tests/

# /app 置顶让 eval 包可导入；其余继承基底镜像的引擎 src 路径。
# 不覆盖 AGENTPORTCORE_PROCESS_ROLE，继承基底的 api（executor 仅消费引擎模块，role 无实际影响）。
ENV PYTHONPATH=/app:/app/engine/src:/app/shared/src:/app/contracts/src:/app/evaluation/src:/app/apps/product_a/src:/app/mcp_ecosystem/src \
    EXECUTOR_PORT=8080 \
    EXECUTOR_TIMEOUT_S=12 \
    PYTHONUNBUFFERED=1

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/health').read()" || exit 1

CMD ["python", "-m", "eval.executor.server"]