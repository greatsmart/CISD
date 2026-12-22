"""Tests for shared portfolio risk reservations and circuit breakers."""

from datetime import datetime, timezone

import pytest

from portfolio_risk import PortfolioRiskLedger


def ts(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def test_aggregate_risk_is_reserved_across_symbols_and_released():
    ledger = PortfolioRiskLedger(100_000.0)
    when = ts("2026-01-05T08:00:00")

    assert ledger.reserve("eur-1", "EURUSD", 1_500, when, 100_000)[0]
    assert ledger.reserve("xau-1", "XAUUSD", 1_500, when, 100_000)[0]
    approved, reason = ledger.reserve("btc-1", "BTCUSD", 1, when, 100_000)

    assert not approved
    assert reason == "CORRELATED_RISK_LIMIT"
    assert ledger.reserved_risk_money == pytest.approx(3_000)
    assert ledger.release("xau-1") == pytest.approx(1_500)
    assert ledger.reserve("btc-1", "BTCUSD", 1_500, when, 100_000)[0]


def test_daily_breaker_latches_until_next_wat_day():
    ledger = PortfolioRiskLedger(100_000.0)
    ledger.mark_equity(ts("2026-01-05T08:00:00"), 100_000)
    snapshot = ledger.mark_equity(ts("2026-01-05T12:00:00"), 96_000)

    assert snapshot["daily_drawdown_percent"] == pytest.approx(4.0)
    assert snapshot["day_halted"] is True
    # Recovering equity intraday must not clear a latched breaker.
    assert ledger.mark_equity(ts("2026-01-05T13:00:00"), 99_000)["day_halted"] is True
    # UTC 23:30 is 00:30 the next day in WAT.
    next_day = ledger.mark_equity(ts("2026-01-05T23:30:00"), 99_000)
    assert next_day["day_halted"] is False
    assert next_day["day_start_equity"] == pytest.approx(99_000)


def test_weekly_breaker_latches_until_next_wat_iso_week():
    ledger = PortfolioRiskLedger(100_000.0)
    ledger.mark_equity(ts("2026-01-05T08:00:00"), 100_000)  # Monday WAT
    result = ledger.mark_equity(ts("2026-01-07T08:00:00"), 90_000)

    assert result["weekly_drawdown_percent"] == pytest.approx(10.0)
    assert result["week_halted"] is True
    assert ledger.mark_equity(ts("2026-01-09T08:00:00"), 95_000)["week_halted"] is True
    next_week = ledger.mark_equity(ts("2026-01-12T08:00:00"), 95_000)
    assert next_week["week_halted"] is False
    assert next_week["week_start_equity"] == pytest.approx(95_000)


def test_daily_and_weekly_breakers_block_new_reservations():
    ledger = PortfolioRiskLedger(10_000.0)
    when = ts("2026-01-05T08:00:00")
    ledger.mark_equity(when, 10_000)
    ledger.mark_equity(ts("2026-01-05T10:00:00"), 9_600)

    approved, reason = ledger.reserve(
        "blocked", "EURUSD", 100, ts("2026-01-05T10:05:00"), 9_600
    )
    assert not approved
    assert reason == "DAILY_CIRCUIT_BREAKER"


def test_invalid_or_duplicate_reservations_fail_closed():
    ledger = PortfolioRiskLedger(10_000.0)
    when = ts("2026-01-05T08:00:00")

    assert ledger.reserve("one", "EURUSD", 100, when, 10_000) == (True, "APPROVED")
    assert ledger.reserve("one", "XAUUSD", 100, when, 10_000) == (
        False, "DUPLICATE_EXPOSURE_ID"
    )
    assert ledger.reserve("bad", "BTCUSD", 0, when, 10_000) == (
        False, "INVALID_RISK_AMOUNT"
    )


def test_wat_period_boundaries_are_used_for_equity_baselines():
    ledger = PortfolioRiskLedger(10_000.0)
    # 23:30 UTC is 00:30 Tuesday in Lagos.
    snapshot = ledger.mark_equity(ts("2026-01-05T23:30:00"), 9_900)
    assert ledger.day_key == (2026, 1, 6)
    assert snapshot["day_start_equity"] == pytest.approx(9_900)


def test_out_of_order_events_and_naive_timestamps_are_rejected():
    ledger = PortfolioRiskLedger(10_000.0)
    ledger.mark_equity(ts("2026-01-05T08:00:00"), 10_000)

    with pytest.raises(ValueError, match="chronologically"):
        ledger.mark_equity(ts("2026-01-05T07:59:00"), 10_000)
    with pytest.raises(ValueError, match="timezone-aware"):
        ledger.mark_equity(datetime(2026, 1, 5, 8, 0), 10_000)



def test_single_trade_risk_ceiling_is_enforced():
    ledger = PortfolioRiskLedger(10_000.0)
    approved, reason = ledger.reserve(
        "oversized", "EURUSD", 251, ts("2026-01-05T08:00:00"), 10_000
    )
    assert not approved
    assert reason == "SINGLE_TRADE_RISK_LIMIT"


def test_weekly_breaker_blocks_new_reservations_after_daily_reset():
    ledger = PortfolioRiskLedger(10_000.0)
    ledger.mark_equity(ts("2026-01-05T08:00:00"), 10_000)
    ledger.mark_equity(ts("2026-01-07T08:00:00"), 9_000)
    # New WAT day resets daily breaker but weekly breaker remains latched.
    approved, reason = ledger.reserve(
        "blocked-week", "BTCUSD", 100, ts("2026-01-08T08:00:00"), 9_000
    )
    assert not approved
    assert reason == "WEEKLY_CIRCUIT_BREAKER"
