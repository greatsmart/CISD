"""Shared portfolio risk ledger for chronological multi-symbol simulations.

The ledger reserves stop-defined risk for pending orders and open positions.
It intentionally does not simulate fills or exits; the portfolio event engine
owns those events and must call reserve/release/mark_equity in timestamp order.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from zoneinfo import ZoneInfo

WAT = ZoneInfo("Africa/Lagos")


def _wat_datetime(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError("timestamp must be a datetime-like value")
    if value.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(WAT)


@dataclass(frozen=True)
class Exposure:
    exposure_id: str
    symbol: str
    risk_money: float
    reserved_at: datetime


class PortfolioRiskLedger:
    """Risk reservations and latched WAT daily/weekly equity circuit breakers."""

    def __init__(
        self,
        starting_equity: float,
        max_correlated_usd_risk_percent: float = 3.0,
        max_single_trade_risk_percent: float = 2.5,
        daily_max_loss_percent: float = 4.0,
        weekly_max_loss_percent: float = 10.0,
    ) -> None:
        values = (
            starting_equity,
            max_correlated_usd_risk_percent,
            max_single_trade_risk_percent,
            daily_max_loss_percent,
            weekly_max_loss_percent,
        )
        if not all(isfinite(float(v)) for v in values):
            raise ValueError("equity and risk limits must be finite")
        if starting_equity <= 0:
            raise ValueError("starting_equity must be positive")
        if not 0 < max_correlated_usd_risk_percent <= 100:
            raise ValueError("correlated risk limit must be in (0, 100]")
        if not 0 < max_single_trade_risk_percent <= 100:
            raise ValueError("single-trade risk limit must be in (0, 100]")
        if not 0 < daily_max_loss_percent <= 100:
            raise ValueError("daily loss limit must be in (0, 100]")
        if not 0 < weekly_max_loss_percent <= 100:
            raise ValueError("weekly loss limit must be in (0, 100]")

        self.starting_equity = float(starting_equity)
        self.max_correlated_usd_risk_percent = float(max_correlated_usd_risk_percent)
        self.max_single_trade_risk_percent = float(max_single_trade_risk_percent)
        self.daily_max_loss_percent = float(daily_max_loss_percent)
        self.weekly_max_loss_percent = float(weekly_max_loss_percent)
        self.exposures: dict[str, Exposure] = {}
        self.day_key: tuple[int, int, int] | None = None
        self.week_key: tuple[int, int] | None = None
        self.day_start_equity: float | None = None
        self.week_start_equity: float | None = None
        self.day_halted = False
        self.week_halted = False
        self.last_timestamp: datetime | None = None

    @staticmethod
    def _period_keys(ts: datetime) -> tuple[tuple[int, int, int], tuple[int, int]]:
        iso = ts.isocalendar()
        return (ts.year, ts.month, ts.day), (iso.year, iso.week)

    def mark_equity(self, timestamp: datetime, equity: float) -> dict[str, float | bool]:
        """Update period baselines and latch breakers from account equity snapshots."""
        ts = _wat_datetime(timestamp)
        value = float(equity)
        if not isfinite(value) or value <= 0:
            self.day_halted = self.week_halted = True
            raise ValueError("equity snapshot must be finite and positive")
        if self.last_timestamp is not None and ts < self.last_timestamp:
            raise ValueError("portfolio risk events must be processed chronologically")
        self.last_timestamp = ts
        day_key, week_key = self._period_keys(ts)

        if day_key != self.day_key:
            self.day_key = day_key
            self.day_start_equity = value
            self.day_halted = False
        if week_key != self.week_key:
            self.week_key = week_key
            self.week_start_equity = value
            self.week_halted = False

        assert self.day_start_equity is not None
        assert self.week_start_equity is not None
        day_drawdown = max(0.0, 100.0 * (self.day_start_equity - value) / self.day_start_equity)
        week_drawdown = max(0.0, 100.0 * (self.week_start_equity - value) / self.week_start_equity)
        if day_drawdown >= self.daily_max_loss_percent:
            self.day_halted = True
        if week_drawdown >= self.weekly_max_loss_percent:
            self.week_halted = True
        return {
            "equity": value,
            "day_start_equity": self.day_start_equity,
            "week_start_equity": self.week_start_equity,
            "daily_drawdown_percent": day_drawdown,
            "weekly_drawdown_percent": week_drawdown,
            "day_halted": self.day_halted,
            "week_halted": self.week_halted,
        }

    @property
    def reserved_risk_money(self) -> float:
        return sum(item.risk_money for item in self.exposures.values())

    def reserve(
        self,
        exposure_id: str,
        symbol: str,
        risk_money: float,
        timestamp: datetime,
        equity: float,
    ) -> tuple[bool, str]:
        """Reserve risk for a pending order or open position if portfolio limits allow."""
        self.mark_equity(timestamp, equity)
        if not exposure_id or not symbol:
            return False, "INVALID_EXPOSURE_ID_OR_SYMBOL"
        risk = float(risk_money)
        if not isfinite(risk) or risk <= 0:
            return False, "INVALID_RISK_AMOUNT"
        if exposure_id in self.exposures:
            return False, "DUPLICATE_EXPOSURE_ID"
        if self.day_halted:
            return False, "DAILY_CIRCUIT_BREAKER"
        if self.week_halted:
            return False, "WEEKLY_CIRCUIT_BREAKER"

        single_limit = float(equity) * self.max_single_trade_risk_percent / 100.0
        if risk > single_limit + 1e-9:
            return False, "SINGLE_TRADE_RISK_LIMIT"
        limit = float(equity) * self.max_correlated_usd_risk_percent / 100.0
        if self.reserved_risk_money + risk > limit + 1e-9:
            return False, "CORRELATED_RISK_LIMIT"
        self.exposures[exposure_id] = Exposure(
            exposure_id=exposure_id,
            symbol=symbol,
            risk_money=risk,
            reserved_at=_wat_datetime(timestamp),
        )
        return True, "APPROVED"

    def release(self, exposure_id: str) -> float:
        """Release a pending/open risk reservation; return released risk, or zero."""
        exposure = self.exposures.pop(exposure_id, None)
        return exposure.risk_money if exposure is not None else 0.0

    def snapshot(self) -> dict[str, object]:
        return {
            "reserved_risk_money": self.reserved_risk_money,
            "exposure_count": len(self.exposures),
            "exposures": tuple(self.exposures.values()),
            "day_halted": self.day_halted,
            "week_halted": self.week_halted,
            "day_start_equity": self.day_start_equity,
            "week_start_equity": self.week_start_equity,
        }
