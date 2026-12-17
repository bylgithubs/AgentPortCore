# original: node:27.0.0-alpha.0.3.0-alpine3.24
FROM registry.cn-shenzhen.aliyuncs.com/bylaliyun/node:27.0.0-alpha.0.3.0-alpine3.24 AS builder
WORKDIR /app

COPY pnpm-workspace.yaml package.json pnpm-lock.yaml ./
COPY packages/ ./packages/
COPY apps/ ./apps/

RUN npm install -g pnpm@9 && pnpm install --frozen-lockfile
RUN pnpm -r --parallel build

# original: nginx:1.31.7-alpine3.24
FROM registry.cn-shenzhen.aliyuncs.com/bylaliyun/nginx:1.31.7-alpine3.24

ENV ENGINE_UPSTREAM=agentportcore-api:5050
ENV PRODUCT_UPSTREAM=product-a:8080
ENV NGINX_RESOLVER=127.0.0.11

COPY --from=builder /app/deploy/dist /var/www
COPY deploy/nginx.conf /etc/nginx/templates/default.conf.template

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]