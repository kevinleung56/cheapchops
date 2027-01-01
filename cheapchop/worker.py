"""Long-lived low-priority scheduler worker.

Runs the recurring ingestion commands in one process so the relatively heavy
Python/SQLAlchemy imports happen once instead of on every cron invocation.
The container is started with ``nice -n 19`` so background work yields CPU to
the API process.
"""
from __future__ import annotations

import logging
import os
import sys
import time
from datetime import datetime, timezone
from typing import Callable

logger = logging.getLogger("cheapchop.worker")

TICK_MINUTE_MULTIPLE = 5
PRICE_MINUTES = (7, 22, 37, 52)
SNAPSHOT_MINUTE_MODULO = 10
SNAPSHOT_MINUTE_OFFSET = 3
CATALOGUE_HOUR_UTC = 15
CATALOGUE_MINUTE = 13
WOOLWORTHS_HOUR_MODULO = 6
WOOLWORTHS_MINUTE = 41


def minute_slot(now: datetime) -> tuple:
    return (now.year, now.month, now.day, now.hour, now.minute)


def should_run_tick(now: datetime) -> bool:
    return now.minute % TICK_MINUTE_MULTIPLE == 0


def should_run_prices(now: datetime) -> bool:
    return now.minute in PRICE_MINUTES


def should_run_catalogue(now: datetime) -> bool:
    return now.hour == CATALOGUE_HOUR_UTC and now.minute == CATALOGUE_MINUTE


def should_run_snapshot(now: datetime) -> bool:
    return now.minute % SNAPSHOT_MINUTE_MODULO == SNAPSHOT_MINUTE_OFFSET


def should_run_woolworths(now: datetime) -> bool:
    return now.hour % WOOLWORTHS_HOUR_MODULO == 0 and now.minute == WOOLWORTHS_MINUTE


def _run_job(label: str, fn: Callable[[], object]) -> None:
    started = time.monotonic()
    try:
        fn()
        logger.info("%s completed in %.1fs", label, time.monotonic() - started)
    except KeyboardInterrupt:
        raise
    except BaseException as exc:  # keep the worker alive across job failures
        logger.exception("%s failed: %s", label, exc)


def _flush_and_exit(code: int) -> None:
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


def _fork_job(label: str, fn: Callable[[], object]) -> None:
    """Run one job in a short-lived child of the pre-imported worker.

    The parent keeps modules imported (no repeated 8 s CLI startup) while all
    crawl/parse/grouping memory is released as soon as the child exits.
    """
    started = time.monotonic()
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        try:
            fn()
        except KeyboardInterrupt:
            _flush_and_exit(130)
        except BaseException as exc:
            logger.exception("%s failed: %s", label, exc)
            _flush_and_exit(1)
        _flush_and_exit(0)

    while True:
        try:
            _, status = os.waitpid(pid, 0)
            break
        except InterruptedError:
            continue
    elapsed = time.monotonic() - started
    if os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0:
        logger.info("%s completed in %.1fs", label, elapsed)
    elif os.WIFSIGNALED(status):
        logger.error("%s killed by signal %s after %.1fs", label, os.WTERMSIG(status), elapsed)
    else:
        logger.error("%s exited with status %s after %.1fs", label, os.WEXITSTATUS(status), elapsed)


def tick_once(
    now: datetime,
    *,
    last_slots: dict[str, tuple],
    run_tick: Callable[[], object],
    run_prices: Callable[[], object],
    run_catalogue: Callable[[], object],
    run_snapshot: Callable[[], object] | None = None,
    run_woolworths: Callable[[], object] | None = None,
    run_job: Callable[[str, Callable[[], object]], None] | None = None,
) -> None:
    """Execute any jobs due for the given wall-clock minute."""
    job_runner = run_job or _run_job
    slot = minute_slot(now)
    if should_run_tick(now) and last_slots.get("tick") != slot:
        last_slots["tick"] = slot
        job_runner("tick", run_tick)
    if should_run_prices(now) and last_slots.get("prices") != slot:
        last_slots["prices"] = slot
        job_runner("prices", run_prices)
    if run_snapshot is not None and should_run_snapshot(now) and last_slots.get("snapshot") != slot:
        last_slots["snapshot"] = slot
        job_runner("snapshot", run_snapshot)
    if should_run_catalogue(now) and last_slots.get("catalogue") != slot:
        last_slots["catalogue"] = slot
        job_runner("catalogue", run_catalogue)
    if (
        run_woolworths is not None
        and should_run_woolworths(now)
        and last_slots.get("woolworths") != slot
    ):
        last_slots["woolworths"] = slot
        job_runner("woolworths", run_woolworths)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    from cheapchop import cli

    # Load the PostgreSQL driver/dialect once before forking so short jobs do
    # not pay the first-import/first-connect cost on every tick. Disposing the
    # engine leaves the parent with no open connections to inherit across fork.
    try:
        from sqlalchemy import text

        from cheapchop.db import create_db_engine
        from cheapchop.settings import Settings

        warm_engine = create_db_engine(Settings().database_url)
        with warm_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        warm_engine.dispose()
    except Exception:
        logger.warning("worker warm-up connection failed", exc_info=True)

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

    def run_snapshot() -> None:
        from cheapchop.catalogue.serving import write_groups_snapshot
        from cheapchop.settings import Settings

        build_settings = Settings()
        snapshot = write_groups_snapshot(
            build_settings.read_cache_dir, settings=build_settings
        )
        logger.info(
            "groups snapshot built version=%s rows=%s",
            snapshot.get("version"),
            len(snapshot.get("rows") or []),
        )

    def run_woolworths() -> None:
        cli.ingest_woolworths(dry_run=False, reconcile=True)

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
                run_snapshot=run_snapshot,
                run_woolworths=run_woolworths,
                run_job=_fork_job,
            )
        except Exception:
            logger.exception("worker loop error")
        time.sleep(5)


if __name__ == "__main__":
    main()
