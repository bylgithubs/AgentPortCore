FROM python:3.13-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential curl \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir aiohttp kubernetes

FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tini \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 1000 agentmesh \
    && useradd --system --uid 1000 --gid agentmesh --shell /usr/sbin/nologin --create-home agentmesh

COPY --from=builder /usr/local/lib/python3.13/site-packages /usr/local/lib/python3.13/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

WORKDIR /controller
COPY deploy/k8s/controller/main.py ./main.py

RUN chown -R agentmesh:agentmesh /controller

USER agentmesh

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "main"]