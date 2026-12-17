# original: python:3.14.6-slim
FROM registry.cn-shenzhen.aliyuncs.com/bylaliyun/python:3.14.6-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential curl \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir aiohttp kubernetes

FROM registry.cn-shenzhen.aliyuncs.com/bylaliyun/python:3.14.6-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tini \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 1000 agenthexcore \
    && useradd --system --uid 1000 --gid agenthexcore --shell /usr/sbin/nologin --create-home agenthexcore

COPY --from=builder /usr/local/lib/python3.14/site-packages /usr/local/lib/python3.14/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

WORKDIR /controller
COPY deploy/k8s/controller/main.py ./main.py

RUN chown -R agenthexcore:agenthexcore /controller

USER agenthexcore

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "main"]