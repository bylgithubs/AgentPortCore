FROM python:3.14-slim

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY contracts/pyproject.toml contracts/
COPY shared/pyproject.toml shared/
COPY engines/deepagents/pyproject.toml engines/deepagents/

COPY pyproject.toml uv.lock ./ || true
RUN uv sync --no-dev

COPY contracts/src/ contracts/src/
COPY shared/src/ shared/src/
COPY engines/deepagents/src/ engines/deepagents/src/

ENV DEEPAGENTS_LLM_PROVIDER=openai
EXPOSE 8003

CMD ["uvicorn", "agentmesh.engines.deepagents.server.main:app", "--host", "0.0.0.0", "--port", "8003"]