FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CHEAPCHOP_RAW_DATA_DIR=/data/raw \
    CHEAPCHOP_STATE_DIR=/data/state

WORKDIR /app

# Chromium + matching chromedriver + Xvfb for the Coles SeleniumBase bootstrap.
# tk supplies libtk/libpython tkinter, needed by SeleniumBase's MouseInfo import.
RUN apt-get update && apt-get install -y --no-install-recommends \
    chromium chromium-driver xvfb xauth x11-utils tk fonts-liberation ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md alembic.ini ./
COPY cheapchop ./cheapchop
COPY migrations ./migrations
COPY config ./config
COPY web ./web

RUN pip install --no-cache-dir .

EXPOSE 8000

CMD ["cheapchop", "serve", "--host", "0.0.0.0", "--port", "8000"]
