FROM python:3.14-slim

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY contracts/pyproject.toml contracts/
COPY shared/pyproject.toml shared/
COPY apps/product_a/pyproject.toml apps/product_a/

COPY pyproject.toml uv.lock ./ || true
RUN if [ -f uv.lock ]; then uv sync --no-dev; else uv sync --no-dev --no-lock; fi

COPY contracts/src/ contracts/src/
COPY shared/src/ shared/src/
COPY apps/product_a/src/ apps/product_a/src/

ENV AGENTMESH_PROCESS_ROLE=api
EXPOSE 8080

CMD ["uvicorn", "agenthexcore.apps.product_a.server.main:app", "--host", "0.0.0.0", "--port", "8080"]