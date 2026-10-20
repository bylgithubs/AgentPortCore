FROM node:20-alpine AS builder
WORKDIR /app

COPY pnpm-workspace.yaml package.json pnpm-lock.yaml ./
COPY packages/ ./packages/
COPY apps/ ./apps/

RUN npm install -g pnpm && pnpm install --frozen-lockfile
RUN pnpm -r --parallel build

FROM nginx:1.31.7-alpine3.24

ENV ENGINE_UPSTREAM=agenthexcore-api:5050
ENV PRODUCT_UPSTREAM=product-a:8080

COPY --from=builder /app/deploy/dist /var/www
COPY deploy/nginx.conf /etc/nginx/templates/default.conf.template

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]