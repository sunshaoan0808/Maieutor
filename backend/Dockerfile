FROM python:3.11-slim

WORKDIR /app
ENV MNEMOX_DATA_DIR=/app/data

# Install system dependencies for psycopg/asyncpg
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ARG MNEMOX_REVISION=unknown
LABEL org.opencontainers.image.revision=$MNEMOX_REVISION

EXPOSE 8000

CMD ["sh", "-c", "python run_migrations.py && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
