# Production web image: build the Vite app, then serve it with Nginx.
# docker-compose.prod.yml builds this with the repository root as context.
# The optional full development stack uses the frontend-dev stage.

FROM node:22-bookworm-slim AS frontend-dev

WORKDIR /src

# Match CI (pnpm 10). Dev dependencies are required for `tsc` and `vite build`.
RUN npm install -g pnpm@10

COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

COPY VERSION /VERSION
COPY frontend/ ./

FROM frontend-dev AS frontend
ARG DEMO_MODE=false
RUN VITE_DEMO_MODE="$DEMO_MODE" pnpm run build

FROM nginx:1.25-alpine

RUN apk add --no-cache wget

COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=frontend /src/dist /usr/share/nginx/html

EXPOSE 80
