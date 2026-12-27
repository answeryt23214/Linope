FROM node:24-bookworm AS runtime
WORKDIR /opt/linope
COPY package*.json ./
RUN npm ci --no-audit --no-fund --ignore-scripts --fetch-retries=2
COPY headless.yml ./
RUN mkdir -p dist && cp /usr/local/bin/node dist/node && ./dist/node node_modules/@deepseek-ai/dsh/lib/bin.js headless --help && tar -czf /runtime.tar.gz -C /opt linope
FROM scratch
COPY --from=runtime /runtime.tar.gz /
