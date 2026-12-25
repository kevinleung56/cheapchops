FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CHEAPCHOP_RAW_DATA_DIR=/data/raw

WORKDIR /app

COPY pyproject.toml README.md alembic.ini ./
COPY cheapchop ./cheapchop
COPY migrations ./migrations
COPY config ./config
COPY web ./web

RUN pip install --no-cache-dir .

EXPOSE 8000

CMD ["cheapchop", "serve", "--host", "0.0.0.0", "--port", "8000"]
