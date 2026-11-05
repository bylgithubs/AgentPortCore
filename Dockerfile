FROM langchain/langgraph-api:1.3-py3.11-slim

WORKDIR /app

COPY engine/pyproject.toml .
RUN pip install --no-cache-dir . && \
    pip install langgraph-checkpoint-postgres>=2.0 && \
    pip install redis[hiredis]>=5.2 && \
    pip install "deepagents>=0.7,<0.8" && \
    pip install tiktoken httpx alembic pgcrypto psycopg[binary]

COPY engine/ ./engine/
COPY langgraph.json .

CMD ["langgraph", "up", "--port", "8123"]

EXPOSE 8123 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8123/healthz')"