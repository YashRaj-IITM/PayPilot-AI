# One service: Flask serves the API and the built React app on the same origin.
FROM node:22-slim AS web
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PAYPILOT_DEMO_MODE=true \
    FRONTEND_DIST=/app/frontend/dist
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY --from=web /app/frontend/dist frontend/dist
WORKDIR /app/backend
# Render and most hosts provide PORT. One worker: SQLite and the demo seed
# expect a single process.
CMD ["sh", "-c", "gunicorn -w 1 -b 0.0.0.0:${PORT:-8000} run:app"]
