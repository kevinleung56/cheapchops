"""Long-lived low-priority scheduler worker.

Runs the recurring ingestion commands in one process so the relatively heavy
Python/SQLAlchemy imports happen once instead of on every cron invocation.
The container is started with ``nice -n 19`` so background work yields CPU to
the API process.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Callable

logger = logging.getLogger("cheapchop.worker")

TICK_MINUTE_MULTIPLE = 5
PRICE_MINUTES = (7, 22, 37, 52)
CATALOGUE_HOUR_UTC = 15
CATALOGUE_MINUTE = 13


def minute_slot(now: datetime) -> tuple:
    return (now.year, now.month, now.day, now.hour, now.minute)


def should_run_tick(now: datetime) -> bool:
    return now.minute % TICK_MINUTE_MULTIPLE == 0


def should_run_prices(now: datetime) -> bool:
    return now.minute in PRICE_MINUTES


def should_run_catalogue(now: datetime) -> bool:
    return now.hour == CATALOGUE_HOUR_UTC and now.minute == CATALOGUE_MINUTE


def _run_job(label: str, fn: Callable[[], object]) -> None:
    started = time.monotonic()
    try:
        fn()
        logger.info("%s completed in %.1fs", label, time.monotonic() - started)
    except KeyboardInterrupt:
        raise
    except BaseException as exc:  # keep the worker alive across job failures
        logger.exception("%s failed: %s", label, exc)


def tick_once(
    now: datetime,
    *,
    last_slots: dict[str, tuple],
    run_tick: Callable[[], object],
    run_prices: Callable[[], object],
    run_catalogue: Callable[[], object],
) -> None:
    """Execute any jobs due for the given wall-clock minute."""
    slot = minute_slot(now)
    if should_run_tick(now) and last_slots.get("tick") != slot:
        last_slots["tick"] = slot
        _run_job("tick", run_tick)
    if should_run_prices(now) and last_slots.get("prices") != slot:
        last_slots["prices"] = slot
        _run_job("prices", run_prices)
    if should_run_catalogue(now) and last_slots.get("catalogue") != slot:
        last_slots["catalogue"] = slot
        _run_job("catalogue", run_catalogue)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    from cheapchop import cli

    def run_tick() -> None:
        cli.ingest_tick(source="all", json_output=False)

    def run_prices() -> None:
        cli.ingest_prices(min_age_minutes=15, limit=350)

    def run_catalogue() -> None:
        cli.ingest_catalogue(
            page_size=500,
            split_threshold=4000,
            dry_run=False,
            reconcile=True,
        )

    from cheapchop.db import create_db_engine, create_session_factory
    from cheapchop.settings import Settings

    # Reuse one SQLAlchemy engine across all scheduled jobs in this process.
    worker_settings = Settings()
    cli._SESSION_FACTORY_OVERRIDE = create_session_factory(
        create_db_engine(worker_settings.database_url)
    )
    logger.info("worker started")
    last_slots: dict[str, tuple] = {}
    while True:
        try:
            tick_once(
                datetime.now(timezone.utc),
                last_slots=last_slots,
                run_tick=run_tick,
                run_prices=run_prices,
                run_catalogue=run_catalogue,
            )
        except Exception:
            logger.exception("worker loop error")
        time.sleep(5)


if __name__ == "__main__":
    main()
