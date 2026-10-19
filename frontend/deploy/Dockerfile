FROM node:20-alpine AS builder
WORKDIR /app

COPY pnpm-workspace.yaml package.json ./
COPY packages/ ./packages/
COPY apps/ ./apps/

RUN npm install -g pnpm && pnpm install
RUN pnpm --filter product-a build
RUN pnpm --filter admin-console build

FROM nginx:1.31.7-alpine3.24

COPY --from=builder /app/deploy/dist /var/www
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]