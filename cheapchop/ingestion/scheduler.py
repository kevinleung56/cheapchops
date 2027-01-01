from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Mapping
from uuid import UUID

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, sessionmaker

from cheapchop.ingestion.runner import IngestionService, RunReport
from cheapchop.ingestion.schemas import FetchRequest
from cheapchop.models import (
    CatalogSweep,
    CatalogSweepPage,
    CurrentPrice,
    Location,
    ProductGroup,
    ProductGroupMembership,
    RawDocument,
    RetailerSku,
    SourceSchedule,
)
from cheapchop.timeutil import ensure_aware, utcnow

DEFAULT_FAILURE_BACKOFF = (15, 30, 60, 120, 360)
DEFAULT_COOLDOWN_MINUTES = (240, 720, 1440, 2880)


@dataclass(frozen=True)
class SchedulePolicy:
    """Per-source cadence. Timings are in minutes so sources.yml stays readable."""

    # "interval" (full run), "adaptive" (one due request), or "manual" (never scheduled)
    mode: str = "interval"
    interval_minutes: int = 720
    discovery_interval_minutes: int = 720
    product_refresh_after_minutes: int = 1440
    # Full-catalogue browse pages are re-crawled slowly; default 14 days.
    browse_refresh_minutes: int = 20160
    browse_index_interval_minutes: int = 1440
    sweep_max_age_minutes: int = 28800
    # While the first full catalogue sweep is incomplete, use a faster spacing.
    browse_backfill_spacing_minutes: int | None = None
    # Fetch multiple due browse pages in one tick to cut sweep catch-up time.
    browse_batch_size: int = 1
    withdraw_after_missing_sweeps: int = 2
    min_spacing_minutes: int = 60
    cooldown_minutes: tuple[int, ...] = DEFAULT_COOLDOWN_MINUTES
    cooldown_step_down_minutes: int = 1440
    failure_backoff_minutes: tuple[int, ...] = DEFAULT_FAILURE_BACKOFF
    jitter_ratio: float = 0.1
    claim_lease_minutes: int = 10

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "SchedulePolicy":
        raw = dict(data or {})
        mode = str(raw.get("mode", "interval")).lower()
        if mode not in ("interval", "adaptive", "manual"):
            raise ValueError(
                f"schedule.mode must be 'interval', 'adaptive' or 'manual', got {mode!r}"
            )

        def positive_int(key: str, default: int) -> int:
            value = raw.get(key)
            if value is None:
                value = default
            try:
                parsed = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"schedule.{key} must be an integer") from exc
            if parsed <= 0:
                raise ValueError(f"schedule.{key} must be greater than zero")
            return parsed

        def minutes_list(key: str, default: tuple[int, ...]) -> tuple[int, ...]:
            value = raw.get(key)
            if value is None:
                value = default
            if not isinstance(value, (list, tuple)) or not value:
                raise ValueError(f"schedule.{key} must be a non-empty list of minutes")
            parsed = []
            for item in value:
                try:
                    minutes = int(item)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"schedule.{key} entries must be integers") from exc
                if minutes <= 0:
                    raise ValueError(f"schedule.{key} entries must be greater than zero")
                parsed.append(minutes)
            return tuple(parsed)

        jitter_value = raw.get("jitter_ratio")
        if jitter_value is None:
            jitter_value = 0.1
        try:
            jitter = float(jitter_value)
        except (TypeError, ValueError) as exc:
            raise ValueError("schedule.jitter_ratio must be a number between 0 and 1") from exc
        if not 0.0 <= jitter < 1.0:
            raise ValueError("schedule.jitter_ratio must be between 0 and 1")

        backfill_value = raw.get("browse_backfill_spacing_minutes")
        browse_backfill_spacing_minutes: int | None = None
        if backfill_value is not None:
            try:
                browse_backfill_spacing_minutes = int(backfill_value)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "schedule.browse_backfill_spacing_minutes must be an integer"
                ) from exc
            if browse_backfill_spacing_minutes <= 0:
                raise ValueError(
                    "schedule.browse_backfill_spacing_minutes must be greater than zero"
                )

        return cls(
            mode=mode,
            interval_minutes=positive_int("interval_minutes", 720),
            discovery_interval_minutes=positive_int("discovery_interval_minutes", 720),
            product_refresh_after_minutes=positive_int("product_refresh_after_minutes", 1440),
            browse_refresh_minutes=positive_int("browse_refresh_minutes", 20160),
            browse_index_interval_minutes=positive_int("browse_index_interval_minutes", 1440),
            sweep_max_age_minutes=positive_int("sweep_max_age_minutes", 28800),
            browse_backfill_spacing_minutes=browse_backfill_spacing_minutes,
            browse_batch_size=positive_int("browse_batch_size", 1),
            withdraw_after_missing_sweeps=positive_int("withdraw_after_missing_sweeps", 2),
            min_spacing_minutes=positive_int("min_spacing_minutes", 60),
            cooldown_minutes=minutes_list("cooldown_minutes", DEFAULT_COOLDOWN_MINUTES),
            cooldown_step_down_minutes=positive_int(
                "cooldown_step_down_minutes", 1440
            ),
            failure_backoff_minutes=minutes_list(
                "failure_backoff_minutes", DEFAULT_FAILURE_BACKOFF
            ),
            jitter_ratio=jitter,
            claim_lease_minutes=positive_int("claim_lease_minutes", 10),
        )

    def spacing_minutes_for(
        self, *, browse_backlog: bool, allow_backfill: bool = True
    ) -> int:
        if (
            allow_backfill
            and browse_backlog
            and self.browse_backfill_spacing_minutes is not None
        ):
            return self.browse_backfill_spacing_minutes
        return self.min_spacing_minutes


@dataclass
class TickResult:
    source_id: str
    action: str  # "ran" | "skipped"
    status: str  # run status, "skipped"
    mode: str
    request_key: str | None = None
    request_kind: str | None = None
    report: RunReport | None = None
    message: str | None = None
    next_attempt_at: datetime | None = None
    cooldown_until: datetime | None = None
    cooldown_level: int = 0
    consecutive_successes: int = 0
    consecutive_failures: int = 0


@dataclass
class _AdaptivePlan:
    chosen: FetchRequest | None
    chosen_due: datetime | None
    demand_next: datetime | None
    browse_backlog: bool = False
    chosen_requests: list[FetchRequest] = field(default_factory=list)


def _truncate(text: str | None, limit: int = 500) -> str | None:
    if text is None:
        return None
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _mapped_last_checked(session: Session, retailer_id: str | None) -> dict[str, datetime]:
    if not retailer_id:
        return {}
    rows = session.execute(
        select(RetailerSku.external_sku, func.max(CurrentPrice.last_checked_at))
        .join(
            ProductGroupMembership,
            ProductGroupMembership.retailer_sku_id == RetailerSku.id,
        )
        .join(ProductGroup, ProductGroup.id == ProductGroupMembership.group_id)
        .join(
            Location,
            and_(
                Location.retailer_id == RetailerSku.retailer_id,
                Location.is_default.is_(True),
            ),
        )
        .join(
            CurrentPrice,
            and_(
                CurrentPrice.retailer_sku_id == RetailerSku.id,
                CurrentPrice.location_id == Location.id,
            ),
        )
        .where(
            RetailerSku.retailer_id == retailer_id,
            RetailerSku.active.is_(True),
            ProductGroupMembership.active.is_(True),
            ProductGroupMembership.source.in_(("curated", "manual")),
            ProductGroup.active.is_(True),
        )
        .group_by(RetailerSku.external_sku)
    ).all()
    return {row[0]: ensure_aware(row[1]) for row in rows if row[1] is not None}


def _browse_last_success(
    session: Session, retailer_id: str | None, request_keys: list[str]
) -> dict[str, datetime | None]:
    """Latest successful parsed fetch per browse request key.

    A failed/blocked latest document means the key is due immediately once the
    global cooldown clears, rather than waiting for the refresh interval.
    """
    if not retailer_id or not request_keys:
        return {}
    rows = session.execute(
        select(RawDocument.request_key, RawDocument.fetched_at, RawDocument.parse_status)
        .where(
            RawDocument.retailer_id == retailer_id,
            RawDocument.request_key.in_(request_keys),
        )
        .order_by(
            RawDocument.request_key,
            RawDocument.fetched_at.desc(),
            RawDocument.id.desc(),
        )
    ).all()
    latest: dict[str, datetime | None] = {}
    for request_key, fetched_at, parse_status in rows:
        if request_key in latest:
            continue
        latest[request_key] = (
            ensure_aware(fetched_at) if parse_status in ("parsed", "partial") else None
        )
    return latest


def _browse_successful_keys(
    session: Session, retailer_id: str | None, request_keys: list[str]
) -> set[str]:
    if not retailer_id or not request_keys:
        return set()
    return set(
        session.scalars(
            select(RawDocument.request_key)
            .where(
                RawDocument.retailer_id == retailer_id,
                RawDocument.request_key.in_(request_keys),
                RawDocument.parse_status.in_(("parsed", "partial")),
            )
            .distinct()
        ).all()
    )


class IngestionScheduler:
    """Tick-driven ingestion scheduler.

    Interval sources run their full plan when due. Adaptive sources make at most
    one due request per tick, preferring discovery, then the least-recently
    checked mapped product page. All state is persisted in `source_schedules`.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        service: IngestionService,
        policies: Mapping[str, SchedulePolicy | Mapping[str, Any]] | None = None,
        *,
        clock: Callable[[], datetime] = utcnow,
        rng: random.Random | None = None,
    ):
        self.session_factory = session_factory
        self.service = service
        self.policies: dict[str, SchedulePolicy] = {}
        for source_id, policy in (policies or {}).items():
            self.policies[source_id] = (
                policy if isinstance(policy, SchedulePolicy) else SchedulePolicy.from_dict(policy)
            )
        self.clock = clock
        self._rng = rng or random.Random()

    def policy_for(self, source_id: str) -> SchedulePolicy:
        return self.policies.get(source_id, SchedulePolicy())

    def tick(self, source_ids: Iterable[str]) -> list[TickResult]:
        return [self.tick_source(source_id) for source_id in source_ids]

    def tick_source(self, source_id: str) -> TickResult:
        if source_id not in self.service.adapters:
            raise KeyError(f"adapter not registered: {source_id}")
        policy = self.policy_for(source_id)
        now = ensure_aware(self.clock())
        if policy.mode == "manual":
            return TickResult(
                source_id=source_id,
                action="skipped",
                status="skipped",
                mode="manual",
                message="manual schedule",
            )
        if policy.mode == "adaptive":
            return self._tick_adaptive(source_id, policy, now)
        return self._tick_interval(source_id, policy, now)

    # ── helpers ─────────────────────────────────────────────────────────────

    def _delay(self, minutes: int, policy: SchedulePolicy) -> timedelta:
        if minutes <= 0:
            return timedelta(0)
        factor = 1.0 + self._rng.uniform(-policy.jitter_ratio, policy.jitter_ratio)
        return timedelta(minutes=max(0.0, minutes * factor))

    @staticmethod
    def _get_schedule(session: Session, source_id: str, now: datetime) -> SourceSchedule:
        schedule = session.get(SourceSchedule, source_id, with_for_update=True)
        if schedule is None:
            schedule = SourceSchedule(
                source_id=source_id,
                consecutive_successes=0,
                consecutive_failures=0,
                cooldown_level=0,
                runs_attempted=0,
                runs_succeeded=0,
                runs_blocked=0,
            )
            session.add(schedule)
            session.flush()
        return schedule

    @staticmethod
    def _skipped(
        source_id: str,
        policy: SchedulePolicy,
        schedule: SourceSchedule,
        message: str,
    ) -> TickResult:
        return TickResult(
            source_id=source_id,
            action="skipped",
            status="skipped",
            mode=policy.mode,
            message=message,
            next_attempt_at=schedule.next_attempt_at,
            cooldown_until=schedule.cooldown_until,
            cooldown_level=schedule.cooldown_level,
            consecutive_successes=schedule.consecutive_successes,
            consecutive_failures=schedule.consecutive_failures,
        )

    @staticmethod
    def _report_error(report: RunReport | None, failure_message: str | None) -> str | None:
        if failure_message:
            return _truncate(failure_message)
        if report is None:
            return "scheduled attempt did not return a report"
        if report.errors:
            return _truncate(report.errors[0])
        if report.status == "blocked":
            return "source blocked"
        return _truncate(f"run finished with status {report.status}")

    def _record_counters(
        self,
        schedule: SourceSchedule,
        report: RunReport | None,
        *,
        success: bool,
        blocked: bool,
    ) -> None:
        schedule.runs_attempted += 1
        if success:
            schedule.runs_succeeded += 1
            schedule.consecutive_successes += 1
            schedule.consecutive_failures = 0
        else:
            schedule.consecutive_successes = 0
            schedule.consecutive_failures += 1
            if blocked:
                schedule.runs_blocked += 1

    def _step_down_cooldown(
        self,
        schedule: SourceSchedule,
        policy: SchedulePolicy,
        now: datetime,
    ) -> None:
        if schedule.cooldown_level <= 0:
            schedule.cooldown_decay_at = None
            return
        if schedule.cooldown_decay_at is None:
            schedule.cooldown_decay_at = now + timedelta(
                minutes=policy.cooldown_step_down_minutes
            )
            return
        if now < ensure_aware(schedule.cooldown_decay_at):
            return
        schedule.cooldown_level -= 1
        if schedule.cooldown_level <= 0:
            schedule.cooldown_level = 0
            schedule.cooldown_decay_at = None
        else:
            schedule.cooldown_decay_at = now + timedelta(
                minutes=policy.cooldown_step_down_minutes
            )

    def _failure_delay(
        self,
        schedule: SourceSchedule,
        policy: SchedulePolicy,
        *,
        blocked: bool,
        now: datetime,
    ) -> tuple[timedelta, int]:
        if blocked:
            level = min(schedule.cooldown_level + 1, len(policy.cooldown_minutes))
            schedule.cooldown_level = level
            schedule.cooldown_decay_at = now + timedelta(
                minutes=policy.cooldown_step_down_minutes
            )
            return self._delay(policy.cooldown_minutes[level - 1], policy), level
        index = min(schedule.consecutive_failures - 1, len(policy.failure_backoff_minutes) - 1)
        return self._delay(policy.failure_backoff_minutes[max(0, index)], policy), schedule.cooldown_level

    # ── interval mode ───────────────────────────────────────────────────────

    def _tick_interval(self, source_id: str, policy: SchedulePolicy, now: datetime) -> TickResult:
        with self.session_factory() as session:
            schedule = self._get_schedule(session, source_id, now)
            if schedule.next_attempt_at is not None and now < ensure_aware(schedule.next_attempt_at):
                return self._skipped(source_id, policy, schedule, "next attempt not due")
            schedule.last_attempt_at = now
            schedule.last_request_kind = "full"
            schedule.last_request_key = None
            schedule.next_attempt_at = now + timedelta(minutes=policy.claim_lease_minutes)
            session.commit()

        report: RunReport | None = None
        failure_message: str | None = None
        try:
            report = self.service.run_source(source_id)
        except Exception as exc:  # source isolation: record the failure and back off
            failure_message = f"{type(exc).__name__}: {exc}"
        finished = ensure_aware(self.clock())

        with self.session_factory() as session:
            schedule = self._get_schedule(session, source_id, finished)
            success = report is not None and report.status == "succeeded"
            blocked = bool(report and report.blocked)
            self._record_counters(schedule, report, success=success, blocked=blocked)
            schedule.last_attempt_at = finished
            if report is not None and report.run_id is not None:
                schedule.last_run_id = report.run_id
            if success:
                self._step_down_cooldown(schedule, policy, finished)
                schedule.last_success_at = finished
                schedule.last_outcome = "succeeded"
                schedule.last_error = None
                schedule.cooldown_until = None
                schedule.next_attempt_at = finished + self._delay(policy.interval_minutes, policy)
            else:
                delay, _level = self._failure_delay(
                    schedule, policy, blocked=blocked, now=finished
                )
                schedule.cooldown_until = finished + delay
                schedule.next_attempt_at = schedule.cooldown_until
                schedule.last_outcome = "blocked" if blocked else ("failed" if report else "error")
                schedule.last_error = self._report_error(report, failure_message)
            session.commit()
            return TickResult(
                source_id=source_id,
                action="ran",
                status=report.status if report else "failed",
                mode=policy.mode,
                request_kind="full",
                report=report,
                message=schedule.last_error,
                next_attempt_at=schedule.next_attempt_at,
                cooldown_until=schedule.cooldown_until,
                cooldown_level=schedule.cooldown_level,
                consecutive_successes=schedule.consecutive_successes,
                consecutive_failures=schedule.consecutive_failures,
            )

    # ── adaptive mode ───────────────────────────────────────────────────────

    def _adaptive_plan(
        self,
        session: Session,
        source_id: str,
        policy: SchedulePolicy,
        schedule: SourceSchedule,
        now: datetime,
    ) -> _AdaptivePlan:
        adapter = self.service.adapters[source_id]
        requests = self.service.plan_source_requests(source_id, session)
        browse = [request for request in requests if request.kind == "browse"]
        index_requests = [
            request for request in requests if request.kind == "browse_index"
        ]
        discovery = [
            request
            for request in requests
            if request.kind not in ("product", "browse", "browse_index")
        ]
        products = [request for request in requests if request.kind == "product"]

        due_candidates: list[datetime] = []
        discovery_due: datetime | None = None
        if discovery:
            if schedule.last_discovery_success_at is None:
                discovery_due = now
            else:
                discovery_due = ensure_aware(schedule.last_discovery_success_at) + timedelta(
                    minutes=policy.discovery_interval_minutes
                )
            due_candidates.append(discovery_due)

        index_due: datetime | None = None
        if index_requests:
            index_last = _browse_last_success(
                session, adapter.retailer_id, [request.key for request in index_requests]
            )
            checked = index_last.get(index_requests[0].key)
            if checked is None:
                index_due = now
            else:
                index_due = checked + timedelta(
                    minutes=policy.browse_index_interval_minutes
                )
            due_candidates.append(index_due)

        last_checked = _mapped_last_checked(session, adapter.retailer_id)
        product_due: list[tuple[datetime, str, FetchRequest]] = []
        for request in products:
            sku = request.key.split(":", 1)[1] if ":" in request.key else request.key
            checked = last_checked.get(sku)
            if checked is None:
                due = now
            else:
                due = checked + timedelta(minutes=policy.product_refresh_after_minutes)
            product_due.append((due, request.key, request))
            due_candidates.append(due)
        product_due.sort(key=lambda entry: (entry[0], entry[1]))

        browse_due: list[tuple[bool, datetime, int, FetchRequest]] = []
        browse_backlog = False
        if browse:
            browse_keys = [request.key for request in browse]
            seen_browse = _browse_successful_keys(
                session, adapter.retailer_id, browse_keys
            )
            browse_backlog = any(key not in seen_browse for key in browse_keys)
            last_browse = _browse_last_success(
                session,
                adapter.retailer_id,
                browse_keys,
            )
            running_sweeps: dict[str, CatalogSweep] = {}
            for sweep in session.scalars(
                select(CatalogSweep).where(
                    CatalogSweep.source_id == source_id,
                    CatalogSweep.status == "running",
                )
            ).all():
                if now >= ensure_aware(sweep.started_at) + timedelta(
                    minutes=policy.sweep_max_age_minutes
                ):
                    sweep.status = "failed"
                    sweep.completed_at = now
                    continue
                running_sweeps[sweep.scope_key] = sweep
            succeeded_by_sweep: dict[UUID, set[str]] = {}
            for sweep in running_sweeps.values():
                succeeded_by_sweep[sweep.id] = set(
                    session.scalars(
                        select(CatalogSweepPage.request_key).where(
                            CatalogSweepPage.sweep_id == sweep.id,
                            CatalogSweepPage.status == "succeeded",
                        )
                    ).all()
                )
            for index, request in enumerate(browse):
                running = (
                    running_sweeps.get(request.catalog_scope)
                    if request.catalog_scope
                    else None
                )
                unvisited_sweep = running is not None and request.key not in succeeded_by_sweep.get(
                    running.id, set()
                )
                if unvisited_sweep:
                    # A sweep in progress treats unvisited pages as due now so
                    # page-order drift or refresh due times cannot strand it.
                    due = now
                else:
                    checked = last_browse.get(request.key)
                    if checked is None:
                        due = now
                    else:
                        due = checked + timedelta(
                            minutes=policy.browse_refresh_minutes
                        )
                browse_due.append((unvisited_sweep, due, index, request))
                due_candidates.append(due)
            browse_due.sort(key=lambda entry: (not entry[0], entry[1], entry[2]))

        verification_due: list[tuple[datetime, int, FetchRequest]] = []
        if adapter.retailer_id:
            candidates = session.scalars(
                select(RetailerSku)
                .where(
                    RetailerSku.retailer_id == adapter.retailer_id,
                    RetailerSku.active.is_(True),
                    RetailerSku.lifecycle_status == "missing",
                    RetailerSku.missing_sweeps >= policy.withdraw_after_missing_sweeps,
                    RetailerSku.product_url.is_not(None),
                )
                .order_by(
                    RetailerSku.last_verified_at.asc().nullsfirst(),
                    RetailerSku.external_sku,
                )
            ).all()
            for index, sku in enumerate(candidates):
                url = adapter.verification_url(sku)
                if not url:
                    continue
                verification_due.append(
                    (
                        now,
                        index,
                        FetchRequest(
                            key=f"verify:{sku.external_sku}",
                            url=url,
                            kind="verify",
                        ),
                    )
                )
                due_candidates.append(now)

        demand_next = min(due_candidates) if due_candidates else None
        chosen: FetchRequest | None = None
        chosen_due: datetime | None = None
        if discovery_due is not None and discovery and discovery_due <= now:
            chosen = discovery[0]
            chosen_due = discovery_due
        elif index_due is not None and index_requests and index_due <= now:
            chosen = index_requests[0]
            chosen_due = index_due
        elif product_due and product_due[0][0] <= now:
            due, _key, request = product_due[0]
            chosen = request
            chosen_due = due
        elif verification_due:
            due, _index, request = verification_due[0]
            chosen = request
            chosen_due = due
        elif browse_due and browse_due[0][1] <= now:
            _unvisited_sweep, due, _index, request = browse_due[0]
            chosen = request
            chosen_due = due
        chosen_requests: list[FetchRequest] = []
        if chosen is not None:
            chosen_requests = [chosen]
            if chosen.kind == "browse" and policy.browse_batch_size > 1:
                for _unvisited, due, _index, request in browse_due:
                    if len(chosen_requests) >= policy.browse_batch_size:
                        break
                    if due > now:
                        continue
                    if request.key == chosen.key:
                        continue
                    if request.catalog_scope != chosen.catalog_scope:
                        continue
                    chosen_requests.append(request)
        return _AdaptivePlan(
            chosen=chosen,
            chosen_due=chosen_due,
            demand_next=demand_next,
            browse_backlog=browse_backlog,
            chosen_requests=chosen_requests,
        )

    @staticmethod
    def _next_from_demand(
        demand_next: datetime | None, spacing_until: datetime | None
    ) -> datetime | None:
        if demand_next is None:
            return None
        if spacing_until is not None and spacing_until > demand_next:
            return spacing_until
        return demand_next

    def _tick_adaptive(self, source_id: str, policy: SchedulePolicy, now: datetime) -> TickResult:
        chosen_request: FetchRequest | None = None
        with self.session_factory() as session:
            schedule = self._get_schedule(session, source_id, now)
            waiting_for_cooldown = False
            if schedule.cooldown_until is not None:
                if now < ensure_aware(schedule.cooldown_until):
                    return self._skipped(source_id, policy, schedule, "cooldown active")
                # The cooldown was the wait after a failure; the retry may run as
                # soon as the cooldown has elapsed without waiting for spacing again.
                waiting_for_cooldown = True
            plan = self._adaptive_plan(session, source_id, policy, schedule, now)
            spacing_until = None
            if not waiting_for_cooldown:
                if schedule.last_attempt_at is not None:
                    spacing_minutes = policy.spacing_minutes_for(
                        browse_backlog=plan.browse_backlog,
                        allow_backfill=(schedule.runs_blocked == 0),
                    )
                    if spacing_minutes > 0:
                        spacing_until = ensure_aware(
                            schedule.last_attempt_at
                        ) + timedelta(minutes=spacing_minutes)
            next_attempt = self._next_from_demand(plan.demand_next, spacing_until)

            if plan.chosen is None:
                schedule.next_attempt_at = next_attempt
                session.commit()
                return self._skipped(source_id, policy, schedule, "no request due")

            if spacing_until is not None and now < spacing_until:
                schedule.next_attempt_at = spacing_until
                session.commit()
                return self._skipped(source_id, policy, schedule, "minimum spacing active")

            chosen_request = plan.chosen
            chosen_requests = plan.chosen_requests or [chosen_request]
            claim_until = now + timedelta(minutes=policy.claim_lease_minutes)
            schedule.last_attempt_at = now
            schedule.last_request_key = chosen_request.key
            schedule.last_request_kind = chosen_request.kind
            schedule.next_attempt_at = claim_until
            # cooldown_until doubles as the in-flight claim hold for adaptive
            # sources, so an overlapping tick cannot send a duplicate request.
            schedule.cooldown_until = claim_until
            session.commit()

        assert chosen_request is not None
        report: RunReport | None = None
        failure_message: str | None = None
        try:
            report = self.service.run_requests(source_id, chosen_requests)
        except Exception as exc:  # source isolation: record the failure and back off
            failure_message = f"{type(exc).__name__}: {exc}"
        finished = ensure_aware(self.clock())

        with self.session_factory() as session:
            schedule = self._get_schedule(session, source_id, finished)
            success = report is not None and report.status == "succeeded"
            blocked = bool(report and report.blocked)
            self._record_counters(schedule, report, success=success, blocked=blocked)
            schedule.last_attempt_at = finished
            schedule.last_request_key = chosen_request.key
            schedule.last_request_kind = chosen_request.kind
            if report is not None and report.run_id is not None:
                schedule.last_run_id = report.run_id

            if success:
                self._step_down_cooldown(schedule, policy, finished)
                schedule.last_success_at = finished
                schedule.last_outcome = "succeeded"
                schedule.last_error = None
                schedule.cooldown_until = None
                if chosen_request.kind not in (
                    "product",
                    "browse",
                    "browse_index",
                    "verify",
                ):
                    schedule.last_discovery_success_at = finished
                after = self._adaptive_plan(session, source_id, policy, schedule, finished)
                spacing_until = finished + timedelta(
                    minutes=policy.spacing_minutes_for(
                        browse_backlog=after.browse_backlog,
                        allow_backfill=(schedule.runs_blocked == 0),
                    )
                )
                schedule.next_attempt_at = self._next_from_demand(
                    after.demand_next, spacing_until
                )
            else:
                delay, _level = self._failure_delay(
                    schedule, policy, blocked=blocked, now=finished
                )
                schedule.cooldown_until = finished + delay
                schedule.next_attempt_at = schedule.cooldown_until
                schedule.last_outcome = "blocked" if blocked else ("failed" if report else "error")
                schedule.last_error = self._report_error(report, failure_message)
            session.commit()
            return TickResult(
                source_id=source_id,
                action="ran",
                status=report.status if report else "failed",
                mode=policy.mode,
                request_key=chosen_request.key,
                request_kind=chosen_request.kind,
                report=report,
                message=schedule.last_error,
                next_attempt_at=schedule.next_attempt_at,
                cooldown_until=schedule.cooldown_until,
                cooldown_level=schedule.cooldown_level,
                consecutive_successes=schedule.consecutive_successes,
                consecutive_failures=schedule.consecutive_failures,
            )
