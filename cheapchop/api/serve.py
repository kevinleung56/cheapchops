"""Lightweight production API entrypoint for the container image.

Importing the full CLI (Typer + Rich + adapters) costs several seconds on the
small VM; the API container only needs FastAPI/uvicorn.
"""
from __future__ import annotations

from cheapchop.api.app import app
from cheapchop.settings import get_settings


def main() -> None:
    settings = get_settings()
    if not settings.api_token:
        raise SystemExit(
            "CHEAPCHOP_API_TOKEN is required to serve the API on 0.0.0.0"
        )
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()
