# syntax=docker/dockerfile:1
FROM node:22-alpine
WORKDIR /app
COPY package*.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ping --fetch-retries=0 --fetch-timeout=15000 && \
    npm install --no-audit --no-fund --fetch-retries=0 --fetch-timeout=60000 --loglevel=verbose --foreground-scripts
COPY . .
EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]