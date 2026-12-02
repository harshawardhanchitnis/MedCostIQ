# syntax=docker/dockerfile:1.7
# MedCostIQ web (Next.js 15, standalone output). Build context: apps/web

# Base image pinned by digest (node:22-alpine, multi-arch index) for reproducible builds; bump deliberately.
FROM node:22-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS deps
WORKDIR /app
RUN apk add --no-cache libc6-compat
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM node:22-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS builder
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
# The /api/v1/* rewrite destination is baked into .next/routes-manifest.json at BUILD time; setting
# API_INTERNAL_URL when the container runs has no effect. Pass it as a build argument instead
# (docker compose: services.web.build.args) and rebuild to point the proxy elsewhere.
ARG API_INTERNAL_URL=http://api:8000
ENV API_INTERNAL_URL=${API_INTERNAL_URL}
RUN npm run build

FROM node:22-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
RUN addgroup -S -g 1001 nodejs && adduser -S -u 1001 -G nodejs nextjs
COPY --from=builder --chown=nextjs:nodejs /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
COPY --chown=nextjs:nodejs forwarded-for.cjs ./forwarded-for.cjs
USER nextjs
EXPOSE 3000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD wget -qO- http://127.0.0.1:3000/ >/dev/null 2>&1 || exit 1
# forwarded-for.cjs makes this server append the TCP peer to X-Forwarded-For like a standard reverse proxy, so the
# API (TRUSTED_PROXY_COUNT=1) can rate-limit and audit the real client instead of a client-supplied header.
CMD ["node", "--require", "./forwarded-for.cjs", "server.js"]
