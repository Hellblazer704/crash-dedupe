FROM node:22-slim AS ui
WORKDIR /build/ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci
COPY ui/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
COPY --from=ui /build/src/crash_dedupe/service/static/ src/crash_dedupe/service/static/
RUN pip install --no-cache-dir ".[service,model]" && useradd --system app
USER app
EXPOSE 8000
CMD ["crash-dedupe", "serve", "--host", "0.0.0.0"]
