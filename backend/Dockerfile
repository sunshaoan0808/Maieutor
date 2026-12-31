FROM python:3.11-slim

WORKDIR /app
ENV MNEMOX_DATA_DIR=/app/data

# Install system dependencies for psycopg/asyncpg, PDF rasterization (pdftoppm),
# and headless Word/PPT original-layout PDF preview (LibreOffice + CJK/math fonts).
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev poppler-utils fonts-noto-cjk libreoffice-writer-nogui fonts-wqy-zenhei fonts-dejavu-core fonts-liberation && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
# PDF 文字层体检用：requirements.lock 走 --require-hashes，新增依赖单独钉版本装
RUN pip install --no-cache-dir jieba==0.42.1 fonttools==4.69.1 pypdfium2==5.15.2 pdfplumber==0.11.11

# The long-running backend and migrations must never run as root. /app/data
# is a Compose-managed volume and is made writable by backend-volume-init.
RUN groupadd --gid 10001 app \
    && useradd --create-home --uid 10001 --gid 10001 --shell /usr/sbin/nologin app \
    && mkdir -p /app/data/uploads \
    && chown -R 10001:10001 /app/data
COPY --chown=10001:10001 . .

ARG MNEMOX_REVISION=unknown
LABEL org.opencontainers.image.revision=$MNEMOX_REVISION

ENV HOME=/home/app
USER app

EXPOSE 8000

CMD ["sh", "-c", "python run_migrations.py && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
