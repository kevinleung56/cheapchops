from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from cheapchop.catalogue.freshness import compute_freshness

NOW = datetime(2026, 12, 26, 2, 0, tzinfo=timezone.utc)  # 13:00 in Sydney


def test_automated_offer_is_fresh_within_36_hours():
    fresh = compute_freshness(
        source_type="retailer_page",
        availability="in_stock",
        observed_at=NOW - timedelta(hours=37),
        last_checked_at=NOW - timedelta(hours=35),
        valid_until=None,
        now=NOW,
        source_stale_minutes=36 * 60,
    )
    assert fresh == "fresh"


def test_automated_offer_is_stale_after_36_hours():
    assert (
        compute_freshness(
            source_type="retailer_page",
            availability="in_stock",
            observed_at=NOW - timedelta(hours=37),
            last_checked_at=NOW - timedelta(hours=37),
            valid_until=None,
            now=NOW,
            source_stale_minutes=36 * 60,
        )
        == "stale"
    )


def test_manual_offer_uses_valid_until_through_end_of_sydney_day():
    # NOW is 13:00 Dec 26 in Sydney; valid_until Dec 26 is still fresh.
    assert (
        compute_freshness(
            source_type="manual",
            availability="in_stock",
            observed_at=NOW - timedelta(days=3),
            last_checked_at=NOW - timedelta(days=3),
            valid_until=date(2026, 12, 26),
            now=NOW,
            source_stale_minutes=36 * 60,
        )
        == "fresh"
    )
    # At 01:00 Dec 27 Sydney (14:00 UTC Dec 26), Dec 26 has expired.
    after_midnight = datetime(2026, 12, 26, 14, 0, tzinfo=timezone.utc)
    assert (
        compute_freshness(
            source_type="manual",
            availability="in_stock",
            observed_at=after_midnight - timedelta(days=3),
            last_checked_at=after_midnight - timedelta(days=3),
            valid_until=date(2026, 12, 26),
            now=after_midnight,
            source_stale_minutes=36 * 60,
        )
        == "expired"
    )


def test_manual_offer_without_valid_until_stays_fresh_for_14_days_then_stale():
    assert (
        compute_freshness(
            source_type="manual",
            availability="in_stock",
            observed_at=NOW - timedelta(days=14),
            last_checked_at=NOW,
            valid_until=None,
            now=NOW,
            source_stale_minutes=36 * 60,
            manual_freshness_days=14,
        )
        == "fresh"
    )
    assert (
        compute_freshness(
            source_type="manual",
            availability="in_stock",
            observed_at=NOW - timedelta(days=15),
            last_checked_at=NOW,
            valid_until=None,
            now=NOW,
            source_stale_minutes=36 * 60,
            manual_freshness_days=14,
        )
        == "stale"
    )


def test_unavailable_beats_other_states():
    assert (
        compute_freshness(
            source_type="manual",
            availability="unavailable",
            observed_at=NOW,
            last_checked_at=NOW,
            valid_until=None,
            now=NOW,
            source_stale_minutes=36 * 60,
        )
        == "unavailable"
    )


def test_expired_promotion_beats_fresh_check_window():
    assert (
        compute_freshness(
            source_type="retailer_page",
            availability="in_stock",
            observed_at=NOW,
            last_checked_at=NOW,
            valid_until=date(2026, 12, 25),
            now=NOW,
            source_stale_minutes=36 * 60,
        )
        == "expired"
    )


def test_manual_offer_does_not_become_fresh_again_just_because_now_moves():
    # A stale manual offer remains stale; a re-import cannot change its observed_at.
    stale = compute_freshness(
        source_type="manual",
        availability="in_stock",
        observed_at=NOW - timedelta(days=15),
        last_checked_at=NOW,
        valid_until=None,
        now=NOW,
        source_stale_minutes=36 * 60,
        manual_freshness_days=14,
    )
    later = compute_freshness(
        source_type="manual",
        availability="in_stock",
        observed_at=NOW - timedelta(days=15),
        last_checked_at=NOW,
        valid_until=None,
        now=NOW + timedelta(days=1),
        source_stale_minutes=36 * 60,
        manual_freshness_days=14,
    )
    assert (stale, later) == ("stale", "stale")
