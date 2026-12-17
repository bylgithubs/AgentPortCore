# 阿里云镜像仓库迁移清单

> 目标仓库：`registry.cn-shenzhen.aliyuncs.com/bylaliyun`
> 架构：下表所有镜像均已验证支持 `linux/amd64` + `linux/arm64`（`minio` 的 arm64 具体为 `arm64/v8`）
> 生成日期：2026-12-17

## 一、已上传镜像（原值 → 阿里云地址）

配置文件中引用原始地址的位置均已替换为下表阿里云地址，并在引用处保留 `# original: <原值>` 注释；镜像版本以已上传成功的阿里云镜像为准（原 `:latest` 浮动 tag 已固定为具体版本）。

| # | 原始镜像 | 阿里云镜像 |
|---|---------|-----------|
| 1 | `grafana/tempo:main-fe73c1d-2558-1` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/tempo:main-fe73c1d-2558-1` |
| 2 | `authzed/spicedb:v1.57.1` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/spicedb:v1.57.1` |
| 3 | `openpolicyagent/opa:1.23.0` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/opa:1.23.0` |
| 4 | `otel/opentelemetry-collector-contrib:0.168.0-nightly.d6ea30a` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/opentelemetry-collector-contrib:0.168.0-nightly.d6ea30a` |
| 5 | `python:3.14.6-slim` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/python:3.14.6-slim` |
| 6 | `node:27.0.0-alpha.0.3.0-alpine3.24` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/node:27.0.0-alpha.0.3.0-alpine3.24` |
| 7 | `nginx:1.31.7-alpine3.24` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/nginx:1.31.7-alpine3.24` |
| 8 | `clickhouse/clickhouse-server:26.9` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/clickhouse-server:26.9` |
| 9 | `langfuse/langfuse:4.88` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/langfuse:4.88` |
| 10 | `langfuse/langfuse-worker:4.88` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/langfuse-worker:4.88` |
| 11 | `cleanstart/minio:0.20260330.001845` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/minio:0.20260330.001845` |
| 12 | `pgsty/mc:RELEASE.2026-12-16T00-00-00Z` | `registry.cn-shenzhen.aliyuncs.com/bylaliyun/mc:RELEASE.2026-12-16T00-00-00Z` |

> 说明：第 11 项由原清单 `minio/mc:RELEASE.2024-12-20T09-20-53Z` 调整替换而来。
> 说明：第 12 项原引用 `minio/mc:RELEASE.2024-12-20T09-20-53Z`，但该镜像在 Docker Hub 官方已下架（拉取返回 401）；`pgsty/mc` 是基于 MinIO 技术的 `mc` 客户端维护 fork（命令行完全兼容 `mc alias set` / `mc mb`），镜像内含 `/bin/sh`、`cat`，可直接覆盖 `docker-compose.prod.yml` 中 `minio-init` 服务的 `entrypoint: /bin/sh` 用法。

## 二、未上传 / 暂不迁移

| 镜像 | 原因 | 现状 |
|------|------|------|
| `alexsuntop/mineru:3.4.2` | 双架构压缩层合计约 26GB，体积过大，按「复杂先跳过」策略暂不迁移 | `docker-compose.yml` / `docker-compose.prod.yml` 实际引用的是 `opendatalab/mineru:latest`，亦未迁移，保持官方源 |

## 三、迁移背景

阿里云 ACR（Alibaba Cloud Container Registry，阿里云容器镜像服务）对 OCI 1.1 的空配置清单（`application/vnd.oci.empty.v1+json`，常见于含 attestation 的官方镜像）不兼容，直接跨仓库复制会报 `403 Forbidden: denied: unknown manifest class`。已上传镜像通过「单平台拉取 → ACR 临时 tag 中转 → digest 组合干净多架构索引」的方式生成，仅保留 amd64 / arm64 两个真实平台的传统 manifest，规避了该问题。