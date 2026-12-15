FROM agentportcore:slim

WORKDIR /app

COPY contracts/src/ contracts/src/
COPY shared/src/ shared/src/
COPY apps/product_a/src/ apps/product_a/src/

ENV PYTHONPATH=/app/contracts/src:/app/shared/src:/app/apps/product_a/src \
    AGENTPORTCORE_PROCESS_ROLE=api

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -f http://localhost:8080/health || exit 1

CMD ["uvicorn", "agentportcore.apps.product_a.server.main:app", "--host", "0.0.0.0", "--port", "8080"]