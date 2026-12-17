FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Apenas a instalacao base: sem modelos de IA, Chromium ou ChromaDB.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt supervisor

COPY . .

# Nao rodar como root.
RUN useradd --create-home --uid 10001 ryo \
    && mkdir -p /app/uploads /app/output /app/chroma_db /app/logs \
    && chown -R ryo:ryo /app
USER ryo

EXPOSE 8000
EXPOSE 8321

CMD ["supervisord", "-n", "-c", "/app/supervisord.conf"]
