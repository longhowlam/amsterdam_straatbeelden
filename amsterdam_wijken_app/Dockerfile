# ==============================================================================
# Stage 1: Bouw de React + TypeScript + Vite frontend
# ==============================================================================
FROM node:22-alpine AS frontend-builder

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi

COPY frontend/ ./
RUN npm run build


# ==============================================================================
# Stage 2: Slanke Python 3.11 CPU-only runtime (FastAPI + SigLIP 2 + React SPA)
# ==============================================================================
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/app/hf_cache \
    DATA_DIR=/app/data \
    STATIC_DIR=/app/frontend/dist \
    MODEL_ID=google/siglip2-base-patch16-naflex \
    DROP_VISION_MODEL=true

WORKDIR /app

# Installeer CPU-only PyTorch eerst (bespaart ~2.5 GB t.o.v. CUDA-wheel)
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu \
    torch==2.6.0+cpu

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r ./backend/requirements.txt

# Kopieer backend, scripts en de gebouwde React SPA
COPY backend/ ./backend/
COPY scripts/ ./scripts/
COPY --from=frontend-builder /build/frontend/dist ./frontend/dist

# Niet-root gebruiker voor veilige VPS-deployment
RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /app/data /app/hf_cache \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request, sys; r = urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4); sys.exit(0 if r.status == 200 else 1)"

# Belangrijk: --workers 1 zodat het SigLIP 2-model maar 1x in RAM geladen wordt
CMD ["uvicorn", "app.main:app", "--app-dir", "/app/backend", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
