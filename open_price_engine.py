"""Deterministic multiple-open context engine for CISD research.

All timestamps must be timezone-aware. Input OHLCV indexes identify bar-open
times. A bar is visible only when its close time is <= asof. Daily and weekly
opens come from supplied broker D1/W1 candles; session references use the
first available M5 bar at/after the configured local session boundary.
This module is context-only and does not generate trade signals.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import time
from enum import Enum
from math import isfinite
from typing import Mapping
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd

class OpenContextState(str, Enum):
    BULLISH_ALIGNED = "BULLISH_ALIGNED"
    BEARISH_ALIGNED = "BEARISH_ALIGNED"
    MIXED = "MIXED"
    NEUTRAL = "NEUTRAL"
    TRANSITIONING = "TRANSITIONING"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"

@dataclass(frozen=True)
class SessionDefinition:
    timezone: str
    start: time

@dataclass(frozen=True)
class OpenPriceConfig:
    neutral_atr: float = 0.05
    min_directional_score: float = 0.50
    reclaim_lookback_bars: int = 3
    session_max_delay_minutes: int = 15
    atr_period: int = 14
    session_definitions: Mapping[str, SessionDefinition] = field(default_factory=lambda: {
        "ny_midnight": SessionDefinition("America/New_York", time(0, 0)),
        "asia": SessionDefinition("Asia/Tokyo", time(0, 0)),
        "london": SessionDefinition("Europe/London", time(8, 0)),
        "new_york": SessionDefinition("America/New_York", time(8, 0)),
    })
    weights: Mapping[str, float] = field(default_factory=lambda: {
        "weekly": 0.25, "daily": 0.25, "ny_midnight": 0.20,
        "asia": 0.10, "london": 0.10, "new_york": 0.10,
    })

    def __post_init__(self):
        if not np.isfinite(self.neutral_atr) or self.neutral_atr < 0:
            raise ValueError("neutral_atr must be finite and non-negative")
        if not np.isfinite(self.min_directional_score) or not 0 < self.min_directional_score <= 1:
            raise ValueError("min_directional_score must be finite and in (0, 1]")
        if self.reclaim_lookback_bars < 1 or self.atr_period < 1:
            raise ValueError("lookback and ATR periods must be positive")
        if self.session_max_delay_minutes < 0:
            raise ValueError("session_max_delay_minutes must be non-negative")
        required = {"weekly", "daily", "ny_midnight", "asia", "london", "new_york"}
        if set(self.weights) != required:
            raise ValueError("weights must define all six open references")
        if any(not isfinite(float(v)) or float(v) < 0 for v in self.weights.values()):
            raise ValueError("weights must be finite and non-negative")
        if sum(self.weights.values()) <= 0:
            raise ValueError("at least one open weight must be positive")
        for definition in self.session_definitions.values():
            ZoneInfo(definition.timezone)

@dataclass(frozen=True)
class OpenLevel:
    name: str
    price: float | None
    timestamp_utc: pd.Timestamp | None
    source: str
    status: str
    position: int | None
    distance_atr: float | None

@dataclass(frozen=True)
class OpenPriceContext:
    symbol: str
    timestamp_utc: pd.Timestamp
    reference_price: float | None
    atr: float | None
    levels: Mapping[str, OpenLevel]
    bullish_score: float | None
    coverage: float
    state: OpenContextState
    crossed_levels: tuple[str, ...]
    bullish_reclaims: tuple[str, ...]
    bearish_reclaims: tuple[str, ...]
    data_quality: tuple[str, ...]

    def to_dict(self):
        return {
            "symbol": self.symbol, "timestamp_utc": self.timestamp_utc.isoformat(),
            "reference_price": self.reference_price, "atr": self.atr,
            "levels": {name: {
                "price": level.price,
                "timestamp_utc": level.timestamp_utc.isoformat() if level.timestamp_utc is not None else None,
                "source": level.source, "status": level.status,
                "position": level.position, "distance_atr": level.distance_atr,
            } for name, level in self.levels.items()},
            "bullish_score": self.bullish_score, "coverage": self.coverage,
            "state": self.state.value, "crossed_levels": list(self.crossed_levels),
            "bullish_reclaims": list(self.bullish_reclaims),
            "bearish_reclaims": list(self.bearish_reclaims),
            "data_quality": list(self.data_quality),
        }

def _aware_utc(value, label):
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        raise ValueError(f"{label} must be timezone-aware")
    return ts.tz_convert("UTC")

def _utc_frame(frame, label):
    if frame is None or frame.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close"],
                            index=pd.DatetimeIndex([], tz="UTC"))
    missing = {"open", "high", "low", "close"} - set(frame.columns)
    if missing:
        raise ValueError(f"{label} is missing OHLC columns: {sorted(missing)}")
    if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None:
        raise ValueError(f"{label} index must be timezone-aware")
    if not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
        raise ValueError(f"{label} index must be sorted and unique")
    out = frame[["open", "high", "low", "close"]].copy()
    out.index = out.index.tz_convert("UTC")
    for col in ("open", "high", "low", "close"):
        out[col] = pd.to_numeric(out[col], errors="coerce")
    if out[list(("open", "high", "low", "close"))].isna().any().any():
        raise ValueError(f"{label} contains missing or non-numeric OHLC values")
    values = out[["open", "high", "low", "close"]].to_numpy(dtype=float)
    if not np.isfinite(values).all() or (values <= 0).any():
        raise ValueError(f"{label} contains non-finite or non-positive OHLC values")
    if (out["high"] < out["low"]).any():
        raise ValueError(f"{label} contains high < low")
    return out

def _closed(frame, asof, minutes):
    if frame.empty:
        return frame
    return frame.loc[frame.index + pd.Timedelta(minutes=minutes) <= asof]

def _atr(frame, period):
    if len(frame) < period:
        return None
    previous = frame["close"].shift(1)
    tr = pd.concat([
        frame["high"] - frame["low"],
        (frame["high"] - previous).abs(),
        (frame["low"] - previous).abs(),
    ], axis=1).max(axis=1)
    # MetaTrader 5 iATR uses the simple moving average of the period's true ranges.
    # Keep this reference engine aligned with the EA's CopyBuffer(PERIOD_M5) values.
    value = tr.rolling(window=period, min_periods=period).mean().iloc[-1]
    return float(value) if pd.notna(value) and value > 0 else None

def _utc_day_open_fallback(m5, asof):
    """Use the first M5 open of the UTC calendar day when broker D1 is not yet visible.

    This is explicitly a fallback, not a substitute for a broker D1 candle when
    the broker's trading-day boundary differs from UTC.
    """
    if m5.empty:
        return None, None, "MISSING"
    day_start = asof.normalize()
    candidates = m5.loc[(m5.index >= day_start) & (m5.index <= asof)]
    if candidates.empty:
        return None, None, "MISSING"
    source_time = candidates.index[0]
    return float(candidates.iloc[0]["open"]), source_time, "M5_UTC_DAY_FALLBACK"


def _session_level(m5, asof, definition, max_delay_minutes):
    zone = ZoneInfo(definition.timezone)
    local = asof.tz_convert(zone)
    boundary_local = pd.Timestamp.combine(local.date(), definition.start).tz_localize(zone)
    boundary = boundary_local.tz_convert("UTC")
    if asof < boundary:
        return None, None, "NOT_YET_OPEN"
    candidates = m5.loc[
        (m5.index >= boundary)
        & (m5.index <= boundary + pd.Timedelta(minutes=max_delay_minutes))
        & (m5.index <= asof)
    ]
    if candidates.empty:
        if asof <= boundary + pd.Timedelta(minutes=max_delay_minutes):
            return None, None, "WAITING_FOR_FIRST_BAR"
        return None, None, "MISSING_OR_LATE"
    ts = candidates.index[0]
    return float(candidates.iloc[0]["open"]), ts, "AVAILABLE"

def _event_flags(bars, level, lookback):
    if len(bars) < 2:
        return False, False, False
    recent = bars.tail(lookback + 1)
    closes = recent["close"].to_numpy(dtype=float)
    crossed = any(
        (closes[i - 1] <= level < closes[i]) or (closes[i - 1] >= level > closes[i])
        for i in range(1, len(closes))
    )
    lows = recent["low"].to_numpy(dtype=float)
    highs = recent["high"].to_numpy(dtype=float)
    bullish = any(
        lows[i] < level and any(closes[j] > level for j in range(i, len(closes)))
        for i in range(len(recent))
    )
    bearish = any(
        highs[i] > level and any(closes[j] < level for j in range(i, len(closes)))
        for i in range(len(recent))
    )
    return crossed, bullish, bearish

def build_open_price_context(*, symbol, m5, d1, w1, asof, config=None,
                             daily_bar_minutes=1440, weekly_bar_minutes=10080):
    """Build a past-only snapshot. All input indexes identify bar-open times."""
    cfg = config or OpenPriceConfig()
    timestamp = _aware_utc(asof, "asof")
    m5_all = _utc_frame(m5, "m5")
    d1_all = _utc_frame(d1, "d1")
    w1_all = _utc_frame(w1, "w1")
    m5_closed = _closed(m5_all, timestamp, 5)
    # The open of the current broker D1/W1 candle is known as soon as that
    # candle starts; do not wait for its close to use the reference price.
    d1_visible = d1_all.loc[d1_all.index <= timestamp]
    w1_visible = w1_all.loc[w1_all.index <= timestamp]
    quality = []
    if m5_closed.empty:
        current_price = None
        quality.append("NO_CLOSED_M5_BAR")
    else:
        current_price = float(m5_closed.iloc[-1]["close"])
    current_atr = _atr(m5_closed, cfg.atr_period)
    if current_atr is None:
        quality.append("ATR_UNAVAILABLE")

    raw = {}
    for name, frame, source, duration_minutes in (
        ("daily", d1_visible, "BROKER_D1_OPEN", daily_bar_minutes),
        ("weekly", w1_visible, "BROKER_W1_OPEN", weekly_bar_minutes),
    ):
        if frame.empty:
            raw[name] = (None, None, source, "MISSING")
            continue
        latest_time = frame.index[-1]
        # A previous D1 candle must not be carried into a new broker day.
        # W1 feeds can publish the new weekly candle late around the market
        # reopen, so retain the last known weekly open for a bounded 24-hour
        # rollover grace and label it explicitly. Older weekly references are
        # stale; they are never silently treated as current-week data.
        grace_minutes = 1440 if name == "weekly" else 0
        expiry = latest_time + pd.Timedelta(minutes=duration_minutes)
        if timestamp >= expiry + pd.Timedelta(minutes=grace_minutes):
            raw[name] = (None, None, source, "STALE")
        elif timestamp >= expiry:
            raw[name] = (
                float(frame.iloc[-1]["open"]), latest_time, source, "ROLLOVER_GRACE"
            )
        else:
            raw[name] = (
                float(frame.iloc[-1]["open"]), latest_time, source, "AVAILABLE"
            )
    # If the current D1 candle is absent (or the latest supplied D1 candle
    # has expired), derive a clearly labelled UTC-day reference from observed
    # completed M5 bars only. This is an approximation, not broker parity.
    if raw["daily"][0] is None:
        fallback_price, fallback_time, fallback_status = _utc_day_open_fallback(
            m5_closed, timestamp
        )
        if fallback_price is not None:
            raw["daily"] = (
                fallback_price, fallback_time, "M5_UTC_DAY_FALLBACK", fallback_status
            )
    for name, definition in cfg.session_definitions.items():
        price, level_time, status = _session_level(
            m5_all, timestamp, definition, cfg.session_max_delay_minutes
        )
        raw[name] = (price, level_time, f"M5_{definition.timezone}", status)

    levels, crossed, bullish_reclaims, bearish_reclaims = {}, [], [], []
    weighted_score = available_weight = 0.0
    for name in ("weekly", "daily", "ny_midnight", "asia", "london", "new_york"):
        price, level_time, source, status = raw.get(
            name, (None, None, "UNCONFIGURED", "MISSING")
        )
        position = distance = None
        if price is not None and current_price is not None:
            delta = current_price - price
            distance = delta / current_atr if current_atr is not None else None
            position = (
                0 if distance is not None and abs(distance) <= cfg.neutral_atr
                else (1 if delta > 0 else (-1 if delta < 0 else 0))
            )
            weight = float(cfg.weights[name])
            weighted_score += weight * position
            available_weight += weight
            cross, bull, bear = _event_flags(m5_closed, price, cfg.reclaim_lookback_bars)
            if cross:
                crossed.append(name)
            if bull:
                bullish_reclaims.append(name)
            if bear:
                bearish_reclaims.append(name)
        levels[name] = OpenLevel(
            name, price, level_time, source, status, position, distance
        )
        if status not in ("AVAILABLE", "NOT_YET_OPEN"):
            quality.append(f"{name.upper()}_{status}")
        if source == "M5_UTC_DAY_FALLBACK":
            quality.append("DAILY_OPEN_APPROXIMATE_UTC_BOUNDARY")

    total_weight = sum(float(v) for v in cfg.weights.values())
    coverage = available_weight / total_weight
    score = weighted_score / available_weight if available_weight > 0 else None
    if current_price is None or available_weight <= 0:
        state = OpenContextState.INSUFFICIENT_DATA
    elif bullish_reclaims or bearish_reclaims or crossed:
        state = OpenContextState.TRANSITIONING
    elif score >= cfg.min_directional_score:
        state = OpenContextState.BULLISH_ALIGNED
    elif score <= -cfg.min_directional_score:
        state = OpenContextState.BEARISH_ALIGNED
    elif all(level.position == 0 for level in levels.values() if level.position is not None):
        state = OpenContextState.NEUTRAL
    else:
        state = OpenContextState.MIXED

    return OpenPriceContext(
        symbol=symbol, timestamp_utc=timestamp, reference_price=current_price,
        atr=current_atr, levels=levels, bullish_score=score, coverage=coverage,
        state=state, crossed_levels=tuple(crossed),
        bullish_reclaims=tuple(bullish_reclaims),
        bearish_reclaims=tuple(bearish_reclaims),
        data_quality=tuple(dict.fromkeys(quality)),
    )
