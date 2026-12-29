FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CHEAPCHOP_RAW_DATA_DIR=/data/raw \
    CHEAPCHOP_STATE_DIR=/data/state

WORKDIR /app

# Minimal Chromium + chromedriver + Xvfb for the Coles cookie-only SeleniumBase bootstrap
# (used only when Imperva challenges a GraphQL request; no rendered HTML is harvested).
# tk supplies libtk/libpython tkinter, needed by SeleniumBase's MouseInfo import.
RUN apt-get update && apt-get install -y --no-install-recommends \
    chromium chromium-driver xvfb xauth x11-utils tk fonts-liberation ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
# Install third-party dependencies in their own cached layer so source/config
# and documentation changes do not force a full wheel build on the small VM.
RUN python -c "import subprocess, tomllib; deps = tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']; subprocess.check_call(['pip', 'install', '--no-cache-dir', *deps])"

COPY README.md alembic.ini ./
COPY cheapchop ./cheapchop
COPY migrations ./migrations
COPY config ./config
COPY web ./web

RUN pip install --no-cache-dir --no-deps .

EXPOSE 8000

CMD ["python", "-m", "cheapchop.api.serve"]
