"""Chronological multi-symbol portfolio execution simulator.

Signals, pending orders, fills, exits, equity marks, and risk reservations are
processed on one shared timeline. This is deliberately separate from the
single-symbol research helper in quant_research.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from portfolio_risk import PortfolioRiskLedger
from quant_research import Config, SYMBOLS, _point, _session_expiry, size_position


@dataclass
class _OrderState:
    exposure_id: str
    symbol: str
    row_index: int
    setup: dict[str, Any]
    lots: float
    risk_money: float
    status: str = "PENDING"
    fill_time: pd.Timestamp | None = None
    fill_spread: float = 0.0
    fill_bar_number: int | None = None
    expiry: pd.Timestamp | None = None


def _aware_timestamp(value: Any, label: str) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        raise ValueError(f"{label} timestamps must be timezone-aware")
    return ts


def _validate_inputs(
    setups_by_symbol: dict[str, pd.DataFrame],
    bars_by_symbol: dict[str, pd.DataFrame],
) -> list[pd.Timestamp]:
    event_times: set[pd.Timestamp] = set()
    for symbol, frame in bars_by_symbol.items():
        if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None:
            raise ValueError(f"{symbol} bars require a timezone-aware DatetimeIndex")
        if not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
            raise ValueError(f"{symbol} bars must be sorted with unique timestamps")
        missing = {"open", "high", "low", "close"} - set(frame.columns)
        if missing:
            raise ValueError(f"{symbol} bars missing columns: {sorted(missing)}")
        if not frame.empty:
            event_times.update(frame.index)
    for symbol, setups in setups_by_symbol.items():
        if not setups.empty and "time" not in setups:
            raise ValueError(f"{symbol} setups require a time column")
        for value in setups.get("time", []):
            event_times.add(_aware_timestamp(value, f"{symbol} setup"))
    return sorted(event_times)


def simulate_portfolio(
    setups_by_symbol: dict[str, pd.DataFrame],
    bars_by_symbol: dict[str, pd.DataFrame],
    starting_equity: float,
    cfg: Config,
) -> pd.DataFrame:
    """Run a shared chronological portfolio simulation.

    At each timestamp, bars are processed first (in alphabetical symbol order),
    then equity is marked, then same-time signals are considered alphabetically.
    A symbol may have at most one pending or open exposure. Pending orders reserve
    stop-defined risk from submission until cancellation, expiry, or final exit.
    Unresolved orders remain reserved and are reported as censored at data end.
    """
    if not np.isfinite(starting_equity) or starting_equity <= 0:
        raise ValueError("starting_equity must be finite and positive")
    symbols = sorted(set(setups_by_symbol) | set(bars_by_symbol))
    unsupported = set(symbols) - set(SYMBOLS)
    if unsupported:
        raise ValueError(f"unsupported portfolio symbols: {sorted(unsupported)}")
    setups_map = {
        symbol: setups_by_symbol.get(symbol, pd.DataFrame()) for symbol in symbols
    }
    bars_map = {
        symbol: bars_by_symbol.get(
            symbol,
            pd.DataFrame(
                columns=["open", "high", "low", "close", "volume", "spread"],
                index=pd.DatetimeIndex([], tz="UTC", name="time"),
            ),
        )
        for symbol in symbols
    }

    event_times = _validate_inputs(setups_map, bars_map)
    if cfg.enable_wat_session_filter:
        for symbol in symbols:
            for value in setups_map[symbol].get("time", []):
                event_times.append(_session_expiry(_aware_timestamp(value, f"{symbol} setup")))
        event_times = sorted(set(event_times))

    ledger = PortfolioRiskLedger(
        starting_equity=starting_equity,
        max_correlated_usd_risk_percent=cfg.max_correlated_usd_risk_percent,
        max_single_trade_risk_percent=cfg.max_single_trade_risk_percent,
        daily_max_loss_percent=cfg.daily_max_loss_percent,
        weekly_max_loss_percent=cfg.weekly_max_loss_percent,
    )
    balance = float(starting_equity)
    last_close: dict[str, float] = {}
    active: dict[str, _OrderState] = {}
    results: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = [{
        "time": None, "balance": balance, "equity": balance,
        "floating_pnl": 0.0, "reserved_risk_money": 0.0,
        "exposure_count": 0, "daily_breaker": False, "weekly_breaker": False,
    }]
    setup_events: dict[pd.Timestamp, list[tuple[str, int, dict[str, Any]]]] = {}
    for symbol in symbols:
        frame = setups_map[symbol]
        if frame.empty:
            continue
        ordered = frame.sort_values("time", kind="stable")
        for sequence, (_, series) in enumerate(ordered.iterrows()):
            setup = series.to_dict()
            ts = _aware_timestamp(setup["time"], f"{symbol} setup")
            setup_events.setdefault(ts, []).append((symbol, sequence, setup))

    bars_at: dict[pd.Timestamp, list[tuple[str, pd.Series, int]]] = {}
    for symbol in symbols:
        bars = bars_map[symbol]
        for bar_number, (ts, bar) in enumerate(bars.iterrows()):
            bars_at.setdefault(ts, []).append((symbol, bar, bar_number))

    def mark_to_market() -> float:
        floating = 0.0
        for symbol, state in active.items():
            if state.status != "OPEN" or symbol not in last_close:
                continue
            entry = float(state.setup["entry"])
            stop = float(state.setup["sl"])
            distance = abs(entry - stop)
            if distance <= 0:
                continue
            direction = int(state.setup["direction"])
            effective_risk_distance = distance + max(0.0, float(state.setup.get("spread_price", 0.0)))
            floating += (
                direction * (last_close[symbol] - entry) / effective_risk_distance
                * state.risk_money
            )
        return max(1e-9, balance + floating)

    def finish(state: _OrderState, outcome: str, exit_time: pd.Timestamp | None) -> None:
        nonlocal balance
        setup = state.setup
        net_r = np.nan
        if outcome in ("WIN", "LOSS"):
            gross_r = float(setup.get("rr", 0.0)) if outcome == "WIN" else -1.0
            point = _point(state.symbol, cfg)
            penalty_price = cfg.slippage_points * point
            penalty_price += max(0.0, state.fill_spread) * point
            risk_distance = abs(float(setup["entry"]) - float(setup["sl"]))
            effective_risk_distance = risk_distance + max(0.0, float(setup.get("spread_price", 0.0)))
            net_r = (
                (gross_r * risk_distance - penalty_price) / effective_risk_distance
                if effective_risk_distance > 0 else np.nan
            )
            balance = max(1e-9, balance + state.risk_money * net_r)
        ledger.release(state.exposure_id)
        row = results[state.row_index]
        row.update({
            "filled": state.fill_time is not None,
            "outcome": outcome,
            "fill_time": state.fill_time if state.fill_time is not None else pd.NaT,
            "exit_time": exit_time if exit_time is not None else pd.NaT,
            "lots": state.lots,
            "dollar_risk": state.risk_money,
            "R": net_r,
            "equity_after_trade": balance if np.isfinite(net_r) else np.nan,
            "risk_reserved_at_end": False,
        })
        if state.fill_time is not None and state.fill_bar_number is not None:
            row["FillDelayBars"] = max(0, state.fill_bar_number - row["_signal_bar_number"])
        active.pop(state.symbol, None)

    for timestamp in event_times:
        # 1. Process every symbol's bar at this timestamp before considering signals.
        for symbol, bar, bar_number in sorted(bars_at.get(timestamp, []), key=lambda item: item[0]):
            last_close[symbol] = float(bar["close"])
            state = active.get(symbol)
            if state is None:
                continue
            high, low = float(bar["high"]), float(bar["low"])
            direction = int(state.setup["direction"])
            entry, stop, target = (
                float(state.setup["entry"]), float(state.setup["sl"]),
                float(state.setup["tp"]),
            )
            if state.status == "PENDING":
                if state.expiry is not None and timestamp > state.expiry:
                    finish(state, "EXPIRED", state.expiry)
                    continue
                target_hit = high >= target if direction > 0 else low <= target
                entry_hit = low <= entry <= high
                stop_hit = low <= stop if direction > 0 else high >= stop
                if target_hit and not entry_hit:
                    finish(state, "CANCEL_TP_BEFORE_FILL", timestamp)
                    continue
                if target_hit and entry_hit and not stop_hit:
                    finish(state, "CANCEL_TP_BEFORE_FILL", timestamp)
                    continue
                if not entry_hit:
                    continue
                state.status = "OPEN"
                state.fill_time = timestamp
                state.fill_bar_number = bar_number
                spread = bar.get("spread", np.nan)
                state.fill_spread = (
                    max(0.0, float(spread))
                    if pd.notna(spread) and np.isfinite(float(spread)) else 0.0
                )
                results[state.row_index]["filled"] = True
                results[state.row_index]["fill_time"] = timestamp
                if stop_hit:
                    finish(state, "LOSS", timestamp)
                elif target_hit:
                    # Defensive fallback; target+entry without stop is cancelled above.
                    finish(state, "CANCEL_TP_BEFORE_FILL", timestamp)
                continue

            # Existing open positions: conservative SL-first resolution.
            stop_hit = low <= stop if direction > 0 else high >= stop
            target_hit = high >= target if direction > 0 else low <= target
            if stop_hit:
                finish(state, "LOSS", timestamp)
            elif target_hit:
                finish(state, "WIN", timestamp)

        # 2. Expire legacy pending orders at the cutoff, after any cutoff bar is processed.
        for state in list(active.values()):
            if state.status == "PENDING" and state.expiry is not None and timestamp >= state.expiry:
                finish(state, "EXPIRED", state.expiry)

        # 3. Mark combined balance plus open-position floating P/L before new signals.
        equity = mark_to_market()
        ledger.mark_equity(timestamp.to_pydatetime(), equity)
        snapshot = ledger.snapshot()
        equity_curve.append({
            "time": timestamp, "balance": balance, "equity": equity,
            "floating_pnl": equity - balance,
            "reserved_risk_money": snapshot["reserved_risk_money"],
            "exposure_count": snapshot["exposure_count"],
            "daily_breaker": snapshot["day_halted"],
            "weekly_breaker": snapshot["week_halted"],
        })

        # 4. Consider new signals in deterministic alphabetical order.
        for symbol, sequence, setup in sorted(
            setup_events.get(timestamp, []), key=lambda item: (item[0], item[1])
        ):
            row = dict(setup)
            row.update({
                "symbol": symbol,
                "filled": False,
                "outcome": "",
                "fill_time": pd.NaT,
                "exit_time": pd.NaT,
                "lots": 0.0,
                "dollar_risk": 0.0,
                "R": np.nan,
                "FillDelayBars": np.nan,
                "risk_rejection_reason": "",
                "risk_reserved_at_end": False,
                "_signal_bar_number": int(
                    bars_map[symbol].index.searchsorted(timestamp, side="right")
                ),
            })
            result_index = len(results)
            results.append(row)
            if symbol in active:
                row["outcome"] = "SKIP_EXISTING_EXPOSURE"
                row["risk_rejection_reason"] = "SYMBOL_ALREADY_HAS_PENDING_OR_OPEN_EXPOSURE"
                continue
            if not {"entry", "sl", "tp", "direction", "rr"}.issubset(setup):
                row["outcome"] = "SKIP_INVALID_SETUP"
                row["risk_rejection_reason"] = "MISSING_REQUIRED_SETUP_FIELDS"
                continue
            try:
                spread_price = float(setup.get("spread_price", np.nan))
            except (TypeError, ValueError):
                spread_price = np.nan
            if not np.isfinite(spread_price) or spread_price < 0.0:
                # Unknown execution cost is not a zero-spread assumption.
                row["outcome"] = "SKIP_UNKNOWN_SPREAD"
                row["risk_rejection_reason"] = "MISSING_OR_INVALID_SPREAD_PRICE"
                continue
            lots, risk_money, size_ok = size_position(
                symbol, float(setup["entry"]), float(setup["sl"]), equity, cfg,
                spread_price=spread_price,
            )
            if not size_ok:
                row["outcome"] = "SKIP_MIN_LOT_RISK"
                row["dollar_risk"] = risk_money
                row["risk_rejection_reason"] = "POSITION_SIZE_NOT_PERMITTED"
                continue
            exposure_id = f"{symbol}:{sequence}:{timestamp.isoformat()}"
            approved, reason = ledger.reserve(
                exposure_id, symbol, risk_money, timestamp.to_pydatetime(), equity
            )
            if not approved:
                row["outcome"] = "SKIP_PORTFOLIO_RISK"
                row["dollar_risk"] = risk_money
                row["risk_rejection_reason"] = reason
                continue
            expiry = _session_expiry(timestamp) if cfg.enable_wat_session_filter else None
            state = _OrderState(
                exposure_id=exposure_id,
                symbol=symbol,
                row_index=result_index,
                setup=setup,
                lots=lots,
                risk_money=risk_money,
                expiry=expiry,
            )
            active[symbol] = state
            row["outcome"] = "PENDING_AT_DATA_END"
            row["lots"] = lots
            row["dollar_risk"] = risk_money
            row["risk_reserved_at_end"] = True

        # Include reservations created by signals at this timestamp in the curve.
        if equity_curve:
            post_signal_snapshot = ledger.snapshot()
            equity_curve[-1]["reserved_risk_money"] = post_signal_snapshot["reserved_risk_money"]
            equity_curve[-1]["exposure_count"] = post_signal_snapshot["exposure_count"]

    # Any still-active order is censored at the end of available data, not assumed closed.
    for state in list(active.values()):
        row = results[state.row_index]
        row["filled"] = state.fill_time is not None
        row["outcome"] = "OPEN_AT_DATA_END" if state.status == "OPEN" else "PENDING_AT_DATA_END"
        row["fill_time"] = state.fill_time if state.fill_time is not None else pd.NaT
        row["lots"] = state.lots
        row["dollar_risk"] = state.risk_money
        row["risk_reserved_at_end"] = True
        if state.fill_time is not None and state.fill_bar_number is not None:
            row["FillDelayBars"] = max(0, state.fill_bar_number - row["_signal_bar_number"])

    output = pd.DataFrame(results)
    if "_signal_bar_number" in output:
        output = output.drop(columns=["_signal_bar_number"])
    if not output.empty:
        output = output.sort_values(["time", "symbol"], kind="stable").reset_index(drop=True)
    output.attrs["portfolio_snapshot"] = ledger.snapshot()
    output.attrs["ending_balance"] = balance
    output.attrs["marked_equity_at_data_end"] = mark_to_market()
    output.attrs["equity_curve"] = pd.DataFrame(equity_curve)
    return output
