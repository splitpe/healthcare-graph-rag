# --- UI build ---
FROM node:22-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- API runtime ---
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt azure-cosmos azure-storage-blob
COPY src ./src
COPY tests/__init__.py ./tests/__init__.py
COPY tests/red_team ./tests/red_team
COPY data/sample ./data/sample
COPY docs ./docs
COPY --from=ui /ui/dist ./frontend/dist
ENV PORT=8000 WORKERS=2
EXPOSE 8000
CMD ["sh", "-c", "uvicorn src.api.main:app --host 0.0.0.0 --port ${PORT} --workers ${WORKERS}"]
