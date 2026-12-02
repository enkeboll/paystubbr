# syntax=docker/dockerfile:1.7

FROM node:22-bookworm-slim AS builder
WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm install

COPY . .
RUN npm run build && npm prune --omit=dev

FROM node:22-bookworm-slim AS runtime
WORKDIR /app

RUN groupadd -g 10001 paystubr \
    && useradd -u 10001 -g paystubr -m -s /bin/bash paystubr

COPY --from=builder --chown=paystubr:paystubr /app/build ./build
COPY --from=builder --chown=paystubr:paystubr /app/node_modules ./node_modules
COPY --from=builder --chown=paystubr:paystubr /app/package.json ./package.json

ENV NODE_ENV=production \
    PORT=3000 \
    HOST=0.0.0.0

USER paystubr
EXPOSE 3000
CMD ["node", "build"]
