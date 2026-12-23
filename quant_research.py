#!/usr/bin/env python3
"""
CISD Quant Research Engine
==========================

Offline research, vectorized OHLCV preparation, chronological MTF setup detection,
pending-limit simulation, statistical auditing, Monte Carlo, and purged walk-forward
meta-labeling for the CISD + liquidity sweep + FVG model.

Input:
  * MT5 OHLCV CSV files, one per symbol/timeframe, with columns:
      timestamp/time/date, open, high, low, close, [tick_volume/volume], [spread]
    Files may be named SYMBOL_TIMEFRAME.csv (e.g. EURUSD_M5.csv), or supplied
    explicitly with --ohlcv SYMBOL:TIMEFRAME=PATH.
  * Optional MT5 Strategy Tester deal/trade CSV via --trades-csv. Trade exports
    are audited as realized trades; they are not treated as OHLCV and cannot be
    used to reconstruct unobserved intrabar order sequencing.

Timezone:
  All timestamps are normalized to Africa/Lagos (WAT, UTC+1). Naive timestamps
  are interpreted as broker/server time only when --broker-gmt-offset is supplied;
  otherwise they are interpreted as UTC. DST is not applied to WAT.

Important research controls:
  * No look-ahead: all signal logic uses closed bars and past-only structure.
  * Structural history is capped at 5 calendar days of bars (30 H4, 120 H1).
  * Intraday order simulation uses subsequent bars only.
  * OHLC bars cannot reveal exact intrabar ordering when both SL and TP are
    touched. The conservative policy is SL-first.
  * A signal is not a broker fill guarantee. Contract sizing depends on symbol
    tick value, tick size, contract specifications, account currency, and broker.
  * The model's fixed per-symbol buffer defaults are point-based. Verify MT5
    SYMBOL_POINT and contract specifications before using calibrated settings.

Dependencies:
  pip install pandas numpy scipy scikit-learn

Example:
  python quant_research.py --data-dir ./mt5_csv --output-dir ./research_output
  python quant_research.py --ohlcv EURUSD:M5=EURUSD_M5.csv \
      --ohlcv EURUSD:H1=EURUSD_H1.csv --ohlcv EURUSD:H4=EURUSD_H4.csv \
      --ohlcv EURUSD:D1=EURUSD_D1.csv --output-dir out
  python quant_research.py --trades-csv tester_deals.csv --output-dir out

CSV data and broker metadata are user-supplied evidence. This script does not
invent missing spreads, tick values, commission, swap, or contract sizes.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import warnings
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

import numpy as np
import pandas as pd
from scipy import stats
from sklearn.ensemble import RandomForestClassifier, HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import brier_score_loss, precision_score, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from open_price_engine import OpenPriceConfig, build_open_price_context

WAT = "Africa/Lagos"
SYMBOLS = ("EURUSD", "XAUUSD", "BTCUSD")
TIMEFRAMES = ("M5", "M15", "H1", "H4", "D1", "W1")
TF_MINUTES = {"M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440, "W1": 10080}
FEATURES = (
    "FVG_ATR_Ratio",
    "SweepWickBodyRatio",
    "TargetDistanceATR",
    "MinutesToCutoff",
    "ATR_Regime",
    "SessionCode",
    "BreakerOverlap",
)
EA_INPUT_NAMES = (
    "MinFVG_ATR_Ratio",
    "MaxAdjacentATRMultiplier",
    "H4SweepLookbackBars",
    "H4TargetLookbackBars",
    "MaxATR_Multiplier",
    "EntryMode",
    "RiskPercent",
    "MaxSingleTradeRiskPercent",
    "MaxCorrelatedUSDRiskPercent",
    "DailyMaxLossPercent",
    "BrokerGMTOffset",
    "MinProbabilityThreshold",
)

@dataclass(frozen=True)
class Config:
    risk_percent: float = 1.5
    max_single_trade_risk_percent: float = 2.5
    max_correlated_usd_risk_percent: float = 3.0
    daily_max_loss_percent: float = 4.0
    weekly_max_loss_percent: float = 10.0
    min_rr: float = 2.0
    min_fvg_atr_ratio: float = 0.0
    max_adjacent_atr_multiplier: float = 0.5
    max_atr_multiplier: float = 3.0
    min_probability_threshold: float = 0.58
    broker_gmt_offset: int = 0
    execution_timeframe: str = "M5"
    swing_left: int = 2
    swing_right: int = 2
    h4_sweep_lookback_bars: int = 1
    h4_target_lookback_bars: int = 30
    h1_lookback_bars: int = 120
    h1_recent_sweep_bars: int = 6
    execution_scan_bars: int = 24
    manipulation_min_bars: int = 1
    manipulation_max_bars: int = 3

    def __post_init__(self) -> None:
        if self.manipulation_min_bars < 1:
            raise ValueError("manipulation_min_bars must be at least 1")
        if self.manipulation_max_bars < self.manipulation_min_bars:
            raise ValueError("manipulation_max_bars must be >= manipulation_min_bars")
        if not np.isfinite(self.open_price_neutral_atr) or self.open_price_neutral_atr < 0:
            raise ValueError("open_price_neutral_atr must be finite and non-negative")
        if (not np.isfinite(self.open_price_min_directional_score)
                or not 0 < self.open_price_min_directional_score <= 1):
            raise ValueError("open_price_min_directional_score must be finite and in (0, 1]")
        if self.open_price_reclaim_lookback_bars < 1:
            raise ValueError("open_price_reclaim_lookback_bars must be positive")
        if self.open_price_session_max_delay_minutes < 0:
            raise ValueError("open_price_session_max_delay_minutes must be non-negative")
    eurusd_sl_buffer_points: float = 40.0
    xauusd_sl_buffer_points: float = 200.0
    btcusd_sl_buffer_points: float = 20000.0
    eurusd_entry_mode: str = "MODE_CISD_OPEN"
    xauusd_entry_mode: str = "MODE_50_MIDPOINT"
    btcusd_entry_mode: str = "MODE_50_MIDPOINT"
    starting_equity: float = 100.0
    spread_points_default: float = 0.0
    slippage_points: float = 0.0
    point_eurusd: float = 0.00001
    point_xauusd: float = 0.01
    point_btcusd: float = 0.01
    tick_value_eurusd: float = 1.0
    tick_size_eurusd: float = 0.00001
    tick_value_xauusd: float = 1.0
    tick_size_xauusd: float = 0.01
    tick_value_btcusd: float = 1.0
    tick_size_btcusd: float = 0.01
    min_lot: float = 0.01
    lot_step: float = 0.01
    max_lot: float = 100.0
    monte_carlo_runs: int = 1000
    monte_carlo_trades: int = 100
    graduation_min_trades: int = 100
    alpha: float = 0.05
    power: float = 0.80
    embargo_bars: int = 24
    n_splits: int = 5
    random_state: int = 42
    # Appended to preserve positional compatibility for existing Config callers.
    enable_wat_session_filter: bool = False
    # Observational only: these fields never gate or modify setup generation.
    enable_open_price_diagnostics: bool = True
    open_price_neutral_atr: float = 0.05
    open_price_min_directional_score: float = 0.50
    open_price_reclaim_lookback_bars: int = 3
    open_price_session_max_delay_minutes: int = 15

def _first_existing(columns: Iterable[str], candidates: Iterable[str]) -> Optional[str]:
    lower = {str(c).strip().lower(): c for c in columns}
    for name in candidates:
        if name.lower() in lower:
            return lower[name.lower()]
    return None

def parse_timestamp(series: pd.Series, broker_gmt_offset: int) -> pd.DatetimeIndex:
    # Parse values individually: pandas can reject arrays mixing naive and
    # timezone-aware values, even when format="mixed" is requested.
    normalized = []
    bad = 0
    for value in series:
        try:
            ts = pd.Timestamp(value)
        except (TypeError, ValueError, OverflowError):
            bad += 1
            continue
        if pd.isna(ts):
            bad += 1
            continue
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC") - pd.Timedelta(hours=broker_gmt_offset)
        else:
            ts = ts.tz_convert("UTC")
        normalized.append(ts)
    if bad:
        raise ValueError(f"{bad} timestamps could not be parsed")
    return pd.DatetimeIndex(normalized).tz_convert(WAT)

def load_ohlcv(path: Path, broker_gmt_offset: int = 0) -> pd.DataFrame:
    raw = pd.read_csv(path)
    time_col = _first_existing(raw.columns, ("timestamp", "time", "date", "datetime", "open_time"))
    if time_col is None:
        raise ValueError(f"{path}: no timestamp/time/date column")
    mapping = {}
    for canonical, candidates in {
        "open": ("open", "o"), "high": ("high", "h"),
        "low": ("low", "l"), "close": ("close", "c"),
        "volume": ("tick_volume", "volume", "real_volume", "vol"),
        "spread": ("spread", "spread_points"),
    }.items():
        col = _first_existing(raw.columns, candidates)
        if col is not None:
            mapping[col] = canonical
    required = {"open", "high", "low", "close"}
    if not required.issubset(set(mapping.values())):
        raise ValueError(f"{path}: OHLC columns required; found {list(mapping.values())}")
    df = raw.rename(columns=mapping)
    df.index = parse_timestamp(df[time_col], broker_gmt_offset)
    df.index.name = "time"
    df = df.drop(columns=[time_col]).sort_index()
    if df.index.has_duplicates:
        df = df[~df.index.duplicated(keep="last")]
    for c in ("open", "high", "low", "close", "volume", "spread"):
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"])
    if (df["high"] < df["low"]).any():
        raise ValueError(f"{path}: high < low encountered")
    if (df[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError(f"{path}: non-positive OHLC price encountered")
    if "volume" not in df:
        df["volume"] = 0.0
    if "spread" not in df:
        df["spread"] = np.nan
    return df[["open", "high", "low", "close", "volume", "spread"]]

def load_trade_export(path: Path, broker_gmt_offset: int = 0) -> pd.DataFrame:
    raw = pd.read_csv(path)
    cols = {str(c).lower().strip(): c for c in raw.columns}
    def find(*names: str) -> Optional[str]:
        return next((cols[n] for n in names if n in cols), None)
    time_col = find("close time", "closetime", "time", "timestamp", "date")
    profit_col = find("profit", "net profit", "netprofit", "pnl", "result")
    symbol_col = find("symbol", "instrument")
    if time_col is None or profit_col is None:
        raise ValueError("Trade export requires recognizable time and profit columns")
    out = pd.DataFrame()
    out["time"] = pd.Series(parse_timestamp(raw[time_col], broker_gmt_offset), index=raw.index)
    out["profit"] = pd.to_numeric(raw[profit_col], errors="coerce")
    out["symbol"] = raw[symbol_col].astype(str) if symbol_col else "UNKNOWN"
    for name, aliases in {
        "mae": ("mae", "maximum adverse excursion"),
        "mfe": ("mfe", "maximum favorable excursion"),
        "commission": ("commission",), "swap": ("swap",),
    }.items():
        c = find(*aliases)
        if c:
            out[name] = pd.to_numeric(raw[c], errors="coerce")
    out = out.dropna(subset=["time", "profit"]).sort_values("time").reset_index(drop=True)
    return out

def true_range(df: pd.DataFrame) -> pd.Series:
    prev = df["close"].shift(1)
    return pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev).abs(),
        (df["low"] - prev).abs(),
    ], axis=1).max(axis=1)

def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    return true_range(df).ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()

def confirmed_swings(df: pd.DataFrame, left: int = 2, right: int = 2) -> tuple[pd.Series, pd.Series]:
    """Swing point becomes usable only after `right` bars have closed."""
    hi = df["high"]
    lo = df["low"]
    swing_hi = pd.Series(np.nan, index=df.index, dtype=float)
    swing_lo = pd.Series(np.nan, index=df.index, dtype=float)
    for pivot in range(left, len(df) - right):
        h = hi.iloc[pivot]
        l = lo.iloc[pivot]
        hwin = hi.iloc[pivot-left:pivot+right+1]
        lwin = lo.iloc[pivot-left:pivot+right+1]
        if h == hwin.max() and int((hwin == h).sum()) == 1:
            swing_hi.iloc[pivot + right] = h
        if l == lwin.min() and int((lwin == l).sum()) == 1:
            swing_lo.iloc[pivot + right] = l
    return swing_hi, swing_lo

def _bar_session(ts: pd.Timestamp) -> Optional[int]:
    """Return a session bucket across the full permitted 08:00-21:00 WAT window."""
    minute = ts.hour * 60 + ts.minute
    if 8 * 60 <= minute < 13 * 60:
        return 1
    if 13 * 60 <= minute < 17 * 60:
        return 2
    if 17 * 60 <= minute < 21 * 60:
        return 3
    return None

def _is_weekday(ts: pd.Timestamp) -> bool:
    return ts.weekday() < 5

def _session_allowed(ts: pd.Timestamp, cfg: Config) -> bool:
    """Apply the optional legacy WAT weekday/session filter; default permits all timestamps."""
    if not cfg.enable_wat_session_filter:
        return True
    return _is_weekday(ts) and _bar_session(ts) is not None

def _buffer_points(symbol: str, cfg: Config) -> float:
    return {"EURUSD": cfg.eurusd_sl_buffer_points,
            "XAUUSD": cfg.xauusd_sl_buffer_points,
            "BTCUSD": cfg.btcusd_sl_buffer_points}.get(symbol, 0.0)

def _point(symbol: str, cfg: Config) -> float:
    return {"EURUSD": cfg.point_eurusd, "XAUUSD": cfg.point_xauusd,
            "BTCUSD": cfg.point_btcusd}.get(symbol, 0.00001)

def _entry_mode(symbol: str, cfg: Config) -> str:
    return {"EURUSD": cfg.eurusd_entry_mode, "XAUUSD": cfg.xauusd_entry_mode,
            "BTCUSD": cfg.btcusd_entry_mode}.get(symbol, "MODE_CISD_OPEN")

def _is_consecutive_execution_bar(older_timestamp: Any, newer_timestamp: Any, cfg: Config) -> bool:
    """Return whether two indexed bars are adjacent on the configured execution timeframe."""
    minutes = TF_MINUTES.get(cfg.execution_timeframe, 5)
    return pd.Timestamp(newer_timestamp) - pd.Timestamp(older_timestamp) == pd.Timedelta(minutes=minutes)

def _tick_value_size(symbol: str, cfg: Config) -> tuple[float, float]:
    return {
        "EURUSD": (cfg.tick_value_eurusd, cfg.tick_size_eurusd),
        "XAUUSD": (cfg.tick_value_xauusd, cfg.tick_size_xauusd),
        "BTCUSD": (cfg.tick_value_btcusd, cfg.tick_size_btcusd),
    }.get(symbol, (1.0, _point(symbol, cfg)))

def _spread_adjusted_reward_risk(entry: float, sl: float, target: float,
                                 spread_price: float) -> tuple[float, float]:
    """Return gross and spread-adjusted RR without moving structural SL/TP."""
    values = (entry, sl, target, spread_price)
    if not all(np.isfinite(value) for value in values) or spread_price < 0:
        return 0.0, 0.0
    risk = abs(entry - sl)
    reward = abs(target - entry)
    net_risk = risk + spread_price
    net_reward = reward - spread_price
    gross_rr = reward / risk if risk > 0 else 0.0
    net_rr = net_reward / net_risk if net_risk > 0 and net_reward > 0 else 0.0
    return gross_rr, net_rr


def _risk_per_lot(symbol: str, entry: float, sl: float, cfg: Config,
                  spread_price: float = 0.0) -> float:
    tv, ts = _tick_value_size(symbol, cfg)
    if ts <= 0 or tv <= 0 or not np.isfinite(spread_price) or spread_price < 0:
        return math.inf
    return (abs(entry - sl) + spread_price) / ts * tv

def size_position(symbol: str, entry: float, sl: float, equity: float, cfg: Config,
                  spread_price: float = 0.0) -> tuple[float, float, bool]:
    """Return lots, spread-inclusive modeled dollar risk, and permission."""
    if equity <= 0 or not np.isfinite(entry + sl + spread_price) or entry == sl or spread_price < 0:
        return 0.0, 0.0, False
    desired = equity * cfg.risk_percent / 100.0
    risk_one_lot = _risk_per_lot(symbol, entry, sl, cfg, spread_price)
    if not np.isfinite(risk_one_lot) or risk_one_lot <= 0:
        return 0.0, 0.0, False
    raw = desired / risk_one_lot
    step = cfg.lot_step
    lots = math.floor((raw + 1e-9) / step) * step
    if lots < cfg.min_lot:
        min_risk = risk_one_lot * cfg.min_lot
        risk_ceiling = equity * cfg.max_single_trade_risk_percent / 100.0
        if min_risk > risk_ceiling + 1e-8:
            return 0.0, min_risk, False
        lots = cfg.min_lot
    lots = min(lots, cfg.max_lot)
    lots = math.floor((lots + 1e-9) / step) * step
    actual = risk_one_lot * lots
    allowed = actual <= equity * cfg.max_single_trade_risk_percent / 100.0 + 1e-8
    return (lots if allowed else 0.0), actual, allowed

def _last_valid(series: pd.Series, before: int, max_age: int) -> tuple[float, int]:
    start = max(0, before - max_age)
    values = series.iloc[start:before].dropna()
    if values.empty:
        return np.nan, -1
    idx = values.index[-1]
    return float(values.iloc[-1]), int(series.index.get_loc(idx))

def _closed_bars_asof(
    frame: pd.DataFrame, exec_bar_open: pd.Timestamp,
    source_tf_minutes: int, execution_tf_minutes: int,
) -> pd.DataFrame:
    """Return only source bars fully closed by the execution bar's close.

    MT5 OHLCV timestamps identify bar-open times. A higher-timeframe candle
    whose open is earlier than the signal timestamp may still be forming.
    """
    execution_close = exec_bar_open + pd.Timedelta(minutes=execution_tf_minutes)
    source_close = frame.index + pd.Timedelta(minutes=source_tf_minutes)
    return frame.loc[source_close <= execution_close]


def _h4_liquidity_context(
    h4x: pd.DataFrame, pdh: float, pdl: float, direction: int, cfg: Config,
) -> tuple[bool, float]:
    """Mirror GetH4Target: recent D1 sweep confirmation, 30-bar directional swing draw."""
    if direction not in (-1, 1):
        raise ValueError("direction must be 1 (long) or -1 (short)")
    if cfg.h4_sweep_lookback_bars < 1 or cfg.h4_target_lookback_bars < 1:
        raise ValueError("H4 lookback values must be positive")
    if len(h4x) < cfg.h4_target_lookback_bars:
        return False, np.nan
    sweep_window = h4x.tail(cfg.h4_sweep_lookback_bars)
    # EA FindLatestSwing starts at series shift 2; in chronological Python
    # data this means two extra closed bars beyond the right-side confirmation.
    swing_history = h4x.iloc[:-2]
    h4_hi, h4_lo = confirmed_swings(
        swing_history, cfg.swing_left, cfg.swing_right
    )
    latest_close = float(h4x.iloc[-1]["close"])
    if direction > 0:
        # EA confirms only a sweep of the previous closed D1 low. It does not
        # accept an H4 swing-low sweep as a substitute.
        if not (sweep_window["low"] < pdl).any():
            return False, np.nan
        swings = h4_hi.dropna()
        if swings.empty:
            return False, np.nan
        swing = float(swings.iloc[-1])
        target = pdh if pdh > latest_close and pdh < swing else swing
        if target <= latest_close:
            target = max(pdh, swing)
    else:
        if not (sweep_window["high"] > pdh).any():
            return False, np.nan
        swings = h4_lo.dropna()
        if swings.empty:
            return False, np.nan
        swing = float(swings.iloc[-1])
        target = pdl if pdl < latest_close and pdl > swing else swing
        if target >= latest_close:
            target = min(pdl, swing)
    return target > 0.0, float(target)


def _htf_context(exec_idx: pd.Timestamp, h1: pd.DataFrame, h4: pd.DataFrame, d1: pd.DataFrame,
                 direction: int, cfg: Config) -> tuple[bool, float, float, float, bool]:
    """Past-only HTF filter; returns valid, target, H1 POI low/high, breaker overlap."""
    exec_minutes = TF_MINUTES.get(cfg.execution_timeframe, 5)
    h4x = _closed_bars_asof(h4, exec_idx, 240, exec_minutes).tail(cfg.h4_target_lookback_bars)
    h1x = _closed_bars_asof(h1, exec_idx, 60, exec_minutes).tail(cfg.h1_lookback_bars)
    d1x = _closed_bars_asof(d1, exec_idx, 1440, exec_minutes)
    if (len(h4x) < cfg.h4_target_lookback_bars
            or len(h1x) < cfg.h1_lookback_bars or len(d1x) < 2):
        return False, np.nan, np.nan, np.nan, False
    pdh, pdl = float(d1x.iloc[-1]["high"]), float(d1x.iloc[-1]["low"])
    h4_valid, target = _h4_liquidity_context(h4x, pdh, pdl, direction, cfg)
    if not h4_valid:
        return False, np.nan, np.nan, np.nan, False
    h1_valid, h1_level = _h1_liquidity_context(h1x, direction, cfg)
    poi_level = float(h1_level) if h1_valid else np.nan
    return h1_valid, float(target), poi_level, poi_level, False


def _h1_liquidity_context(
    h1x: pd.DataFrame, direction: int, cfg: Config,
) -> tuple[bool, float]:
    """Mirror DetectH1Sweep: delayed confirmed swing and same-candle reclaim.

    The EA's series-indexed FindLatestSwing(..., start_shift=3) requires
    three additional newer closed bars after the right-side confirmation.
    Its sweep and reclaim must occur on the same one of the latest configured
    closed H1 bars. The EA has no opposite-candle POI fallback.
    """
    if direction not in (-1, 1):
        raise ValueError("direction must be 1 (long) or -1 (short)")
    if cfg.h1_recent_sweep_bars < 1:
        raise ValueError("h1_recent_sweep_bars must be positive")
    if not {"high", "low", "close"}.issubset(h1x.columns):
        raise ValueError("h1x must contain high, low and close columns")
    # In chronological data, dropping the newest three bars is equivalent
    # to the EA's minimum series shift of start_shift + SwingRight (3 + 2).
    swing_history = h1x.iloc[:-3]
    if len(swing_history) < cfg.swing_left + cfg.swing_right + 1:
        return False, np.nan
    swing_hi, swing_lo = confirmed_swings(
        swing_history, cfg.swing_left, cfg.swing_right
    )
    recent = h1x.tail(cfg.h1_recent_sweep_bars)
    if direction > 0:
        levels = swing_lo.dropna()
        if levels.empty:
            return False, np.nan
        level = float(levels.iloc[-1])
        swept_and_reclaimed = (
            (recent["low"] < level) & (recent["close"] > level)
        ).any()
    else:
        levels = swing_hi.dropna()
        if levels.empty:
            return False, np.nan
        level = float(levels.iloc[-1])
        swept_and_reclaimed = (
            (recent["high"] > level) & (recent["close"] < level)
        ).any()
    return bool(swept_and_reclaimed), level if swept_and_reclaimed else np.nan

def _find_cisd_displacement_fvg(
    sequence: pd.DataFrame,
    direction: int,
    entry_price: float,
    atr_value: float,
    max_adjacent_atr_multiplier: float = 0.5,
    min_fvg_atr_ratio: float = 0.0,
) -> dict[str, float] | None:
    """Find the nearest unmitigated three-candle FVG in a sweep-to-CISD leg."""
    if direction not in (-1, 1):
        raise ValueError("direction must be 1 (bullish) or -1 (bearish)")
    values = (entry_price, atr_value, max_adjacent_atr_multiplier, min_fvg_atr_ratio)
    if not all(np.isfinite(value) for value in values):
        raise ValueError("FVG inputs must be finite")
    if atr_value <= 0 or max_adjacent_atr_multiplier < 0 or min_fvg_atr_ratio < 0:
        raise ValueError("ATR must be positive and FVG multipliers non-negative")
    if not {"high", "low"}.issubset(sequence.columns):
        raise ValueError("sequence must contain high and low columns")
    if len(sequence) < 3:
        return None

    candidates: list[dict[str, float | int]] = []
    max_distance = max_adjacent_atr_multiplier * atr_value
    for start in range(len(sequence) - 2):
        first, third = sequence.iloc[start], sequence.iloc[start + 2]
        if direction > 0:
            if float(third.low) <= float(first.high):
                continue
            fvg_low, fvg_high = float(first.high), float(third.low)
        else:
            if float(third.high) >= float(first.low):
                continue
            fvg_low, fvg_high = float(third.high), float(first.low)

        later = sequence.iloc[start + 3:]
        if not later.empty:
            mitigated = ((later["low"] <= fvg_high) & (later["high"] >= fvg_low)).any()
            if bool(mitigated):
                continue
        size = fvg_high - fvg_low
        ratio = size / atr_value
        if ratio < min_fvg_atr_ratio:
            continue
        if entry_price < fvg_low:
            distance = fvg_low - entry_price
        elif entry_price > fvg_high:
            distance = entry_price - fvg_high
        else:
            distance = 0.0
        if distance > max_distance + 1e-12 * max(1.0, abs(entry_price), atr_value):
            continue
        candidates.append({
            "fvg_low": fvg_low, "fvg_high": fvg_high, "fvg_size": size,
            "fvg_atr_ratio": ratio, "fvg_entry_distance": distance,
            "fvg_formation_index": start,
        })
    if not candidates:
        return None
    return min(candidates, key=lambda item: (
        item["fvg_entry_distance"], -item["fvg_formation_index"]
    ))


def detect_setups(symbol: str, m5: pd.DataFrame, h1: pd.DataFrame, h4: pd.DataFrame,
                  d1: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    """
    Detect chronological setup candidates on closed execution bars.
    M5 is the default. M15 can be supplied as `m5` with execution_timeframe=M15.
    """
    x = m5.copy()
    x["ATR14"] = atr(x, 14)
    x["SwingHigh"], x["SwingLow"] = confirmed_swings(x, cfg.swing_left, cfg.swing_right)
    records: list[dict[str, Any]] = []
    for i in range(max(10, cfg.execution_scan_bars), len(x) - 1):
        ts = x.index[i]
        bar_close_ts = ts + pd.Timedelta(
            minutes=TF_MINUTES.get(cfg.execution_timeframe, 5)
        )
        if not _session_allowed(bar_close_ts, cfg):
            continue
        # Last row i is a fully closed candle. No data after i is read for signal.
        hist = x.iloc[max(0, i - cfg.execution_scan_bars):i+1]
        bar = x.iloc[i]
        if not np.isfinite(bar.ATR14) or bar.ATR14 <= 0:
            continue
        # Match the EA's ATR / mean closed-candle range regime calculation.
        avg_range = float((hist["high"] - hist["low"]).tail(20).mean())
        if not np.isfinite(avg_range) or avg_range <= 0:
            continue
        atr_regime = float(bar.ATR14 / avg_range)
        if atr_regime > cfg.max_atr_multiplier:
            continue
        for direction in (1, -1):
            # Find the configured number of consecutive manipulation candles immediately before CISD.
            nmanip = 0
            for n in range(1, cfg.manipulation_max_bars + 1):
                k = i - n
                if k < 2:
                    break
                if not _is_consecutive_execution_bar(x.index[k], x.index[k + 1], cfg):
                    break
                candle = x.iloc[k]
                is_manip = candle.close < candle.open if direction > 0 else candle.close > candle.open
                if not is_manip:
                    break
                nmanip += 1
            if nmanip < cfg.manipulation_min_bars:
                continue
            first_manip_idx = i - nmanip
            first_manip = x.iloc[first_manip_idx]
            sweep_segment = x.iloc[first_manip_idx:i]
            if direction > 0:
                sweep_extreme = float(sweep_segment.low.min())
                prior = x.iloc[max(0, first_manip_idx - 8):first_manip_idx]
                prior_swing = prior["SwingLow"].dropna()
                swept = not prior_swing.empty and sweep_extreme < float(prior_swing.iloc[-1])
                cisd = float(bar.close) > float(first_manip.open)
                sl = sweep_extreme - _buffer_points(symbol, cfg) * _point(symbol, cfg)
            else:
                sweep_extreme = float(sweep_segment.high.max())
                prior = x.iloc[max(0, first_manip_idx - 8):first_manip_idx]
                prior_swing = prior["SwingHigh"].dropna()
                swept = not prior_swing.empty and sweep_extreme > float(prior_swing.iloc[-1])
                cisd = float(bar.close) < float(first_manip.open)
                sl = sweep_extreme + _buffer_points(symbol, cfg) * _point(symbol, cfg)

            entry_mode = _entry_mode(symbol, cfg)
            entry = (
                float(first_manip.open)
                if entry_mode == "MODE_CISD_OPEN"
                else (float(first_manip.open) + sweep_extreme) / 2.0
            )
            if not (swept and cisd):
                continue
            fvg = _find_cisd_displacement_fvg(
                x.iloc[first_manip_idx:i + 1], direction, entry,
                float(bar.ATR14), cfg.max_adjacent_atr_multiplier,
                cfg.min_fvg_atr_ratio,
            )
            if fvg is None:
                continue
            fvg_low, fvg_high = fvg["fvg_low"], fvg["fvg_high"]
            fvg_size, ratio = fvg["fvg_size"], fvg["fvg_atr_ratio"]
            valid, target, poi_lo, poi_hi, breaker = _htf_context(ts, h1, h4, d1, direction, cfg)
            if not valid or not np.isfinite(target):
                continue
            spread_points = float(bar.get("spread", np.nan))
            if not np.isfinite(spread_points) or spread_points < 0:
                # Missing spread metadata is unknown, not zero-cost execution.
                continue
            spread_price = spread_points * _point(symbol, cfg)
            rr, net_rr = _spread_adjusted_reward_risk(
                entry, sl, target, spread_price
            )
            if net_rr < cfg.min_rr:
                continue
            # Price must be on the correct side for a limit order; actual stops level is broker-specific.
            if direction > 0 and entry >= float(bar.close):
                continue
            if direction < 0 and entry <= float(bar.close):
                continue
            wick = (float(first_manip.open) - sweep_extreme) if direction > 0 else (sweep_extreme - float(first_manip.open))
            body = abs(float(first_manip.close) - float(first_manip.open))
            wick_body = wick / max(body, _point(symbol, cfg))
            if cfg.enable_wat_session_filter:
                cutoff = pd.Timestamp(bar_close_ts.date(), tz=WAT) + pd.Timedelta(hours=21)
                minutes_left = max(0.0, (cutoff - bar_close_ts).total_seconds() / 60.0)
                session_code = _bar_session(bar_close_ts)
            else:
                # Match the EA's neutral 24/7-mode scoring input; 0 means no WAT bucket.
                minutes_left = 240.0
                session_code = 0
            records.append({
                "time": ts, "symbol": symbol, "direction": direction,
                "manipulation_bars": nmanip, "manipulation_open": float(first_manip.open),
                "sweep_extreme": sweep_extreme, "entry": entry, "sl": sl, "tp": target,
                "rr": rr, "gross_rr": rr, "net_rr": net_rr,
                "spread_points": spread_points, "spread_price": spread_price,
                "fvg_low": fvg_low, "fvg_high": fvg_high,
                "fvg_size": fvg_size, "atr": float(bar.ATR14), "FVG_ATR_Ratio": ratio,
                "fvg_entry_distance": fvg["fvg_entry_distance"],
                "fvg_formation_index": fvg["fvg_formation_index"],
                "SweepWickBodyRatio": wick_body,
                "TargetDistanceATR": abs(target - float(bar.close)) / float(bar.ATR14),
                "MinutesToCutoff": minutes_left,
                "ATR_Regime": atr_regime,
                "SessionCode": session_code, "BreakerOverlap": int(breaker),
                "FillDelayBars": np.nan, "poi_low": poi_lo, "poi_high": poi_hi,
                "signal_index": i, "entry_mode": entry_mode,
            })
    return pd.DataFrame.from_records(records)

def _session_expiry(ts: pd.Timestamp) -> pd.Timestamp:
    return pd.Timestamp(ts.date(), tz=WAT) + pd.Timedelta(hours=21)

def simulate_setups(symbol: str, setups: pd.DataFrame, bars: pd.DataFrame,
                    equity: float, cfg: Config) -> pd.DataFrame:
    """Simulate limit fills and exits; pending orders are GTC by default and expire at WAT cutoff only when configured."""
    if setups.empty:
        return setups.copy()
    out = []
    point = _point(symbol, cfg)
    current_equity = float(equity)
    busy_until = None
    for _, s in setups.sort_values("time").iterrows():
        if busy_until is not None and s.time < busy_until:
            out.append({**s.to_dict(), "filled": False, "outcome": "SKIP_EXISTING_EXPOSURE",
                        "fill_time": pd.NaT, "exit_time": pd.NaT, "lots": 0.0,
                        "dollar_risk": 0.0, "R": np.nan, "FillDelayBars": np.nan})
            continue
        signal_spread_price = float(s.get("spread_price", 0.0))
        lots, dollar_risk, allowed = size_position(
            symbol, float(s.entry), float(s.sl), current_equity, cfg,
            spread_price=signal_spread_price,
        )
        if not allowed:
            out.append({**s.to_dict(), "filled": False, "outcome": "SKIP_MIN_LOT_RISK",
                        "lots": 0.0, "dollar_risk": dollar_risk, "R": np.nan})
            continue

        all_future = bars.loc[bars.index > s.time]
        expiry = _session_expiry(s.time) if cfg.enable_wat_session_filter else None
        pending_future = (
            all_future.loc[all_future.index <= expiry]
            if expiry is not None else all_future
        )
        if pending_future.empty:
            if cfg.enable_wat_session_filter:
                outcome = "EXPIRED_NO_DATA"
                busy_until = expiry
            else:
                outcome = "PENDING_AT_DATA_END"
                busy_until = bars.index[-1] if len(bars) else s.time
            out.append({**s.to_dict(), "filled": False, "outcome": outcome,
                        "fill_time": pd.NaT, "exit_time": pd.NaT, "lots": lots,
                        "dollar_risk": dollar_risk, "R": np.nan, "FillDelayBars": np.nan})
            continue

        filled_at = None
        exit_at = None
        outcome = "EXPIRED" if cfg.enable_wat_session_filter else "PENDING_AT_DATA_END"
        for ts, bar in pending_future.iterrows():
            high, low = float(bar.high), float(bar.low)
            # If TP is touched before or in the same ambiguous bar as the limit
            # entry, cancel rather than assume a favorable intrabar sequence.
            target_touched = high >= float(s.tp) if int(s.direction) > 0 else low <= float(s.tp)
            entry_touched = low <= float(s.entry) <= high
            if target_touched and not entry_touched:
                outcome, exit_at = "CANCEL_TP_BEFORE_FILL", ts
                break
            if target_touched and entry_touched:
                # Intrabar order is unknowable. If the stop was also touched,
                # assume entry then stop (worst case); otherwise cancel rather
                # than assume entry preceded the target.
                stop_touched = (
                    low <= float(s.sl) if int(s.direction) > 0
                    else high >= float(s.sl)
                )
                if stop_touched:
                    filled_at = ts
                    outcome, exit_at = "LOSS", ts
                else:
                    outcome, exit_at = "CANCEL_TP_BEFORE_FILL", ts
                break
            if not entry_touched:
                continue

            filled_at = ts
            # Resolve the fill candle conservatively. If neither exit is reached,
            # continue checking every later candle, including after session close.
            if int(s.direction) > 0:
                sl_hit, tp_hit = low <= float(s.sl), high >= float(s.tp)
            else:
                sl_hit, tp_hit = high >= float(s.sl), low <= float(s.tp)
            if sl_hit:
                outcome, exit_at = "LOSS", ts
            elif tp_hit:
                outcome, exit_at = "WIN", ts
            else:
                for exit_ts, exit_bar in all_future.loc[all_future.index > ts].iterrows():
                    exit_high, exit_low = float(exit_bar.high), float(exit_bar.low)
                    if int(s.direction) > 0:
                        sl_hit = exit_low <= float(s.sl)
                        tp_hit = exit_high >= float(s.tp)
                    else:
                        sl_hit = exit_high >= float(s.sl)
                        tp_hit = exit_low <= float(s.tp)
                    if sl_hit:
                        outcome, exit_at = "LOSS", exit_ts
                        break
                    if tp_hit:
                        outcome, exit_at = "WIN", exit_ts
                        break
                if outcome in ("EXPIRED", "PENDING_AT_DATA_END"):
                    outcome = "OPEN_AT_DATA_END"
            break

        if filled_at is None:
            busy_until = (
                exit_at if outcome == "CANCEL_TP_BEFORE_FILL"
                else expiry if cfg.enable_wat_session_filter
                else (pending_future.index[-1] if len(pending_future) else s.time)
            )
            out.append({**s.to_dict(), "filled": False, "outcome": outcome,
                        "fill_time": pd.NaT, "exit_time": exit_at, "lots": lots,
                        "dollar_risk": dollar_risk, "R": np.nan, "FillDelayBars": np.nan})
            continue

        R = float(s.rr) if outcome == "WIN" else (-1.0 if outcome == "LOSS" else np.nan)
        busy_until = exit_at if exit_at is not None else (bars.index[-1] if len(bars) else s.time)
        spread = bars.loc[filled_at, "spread"] if "spread" in bars.columns else np.nan
        penalty_price = cfg.slippage_points * point
        if pd.notna(spread) and np.isfinite(float(spread)):
            penalty_price += max(0.0, float(spread)) * point
        risk_distance = abs(float(s.entry) - float(s.sl))
        effective_risk_distance = risk_distance + signal_spread_price
        if np.isfinite(R):
            R = (
                (R * risk_distance - penalty_price) / effective_risk_distance
                if effective_risk_distance > 0 else np.nan
            )
            current_equity = max(0.0, current_equity + dollar_risk * R)

        bar_times_utc = bars.index.tz_convert("UTC").tz_localize(None).to_numpy(
            dtype="datetime64[ns]"
        )
        delay = int(np.searchsorted(
            bar_times_utc,
            np.datetime64(filled_at.tz_convert("UTC").tz_localize(None))
        ) - np.searchsorted(
            bar_times_utc,
            np.datetime64(s.time.tz_convert("UTC").tz_localize(None))
        ))
        out.append({**s.to_dict(), "filled": True, "outcome": outcome,
                    "fill_time": filled_at, "exit_time": exit_at, "lots": lots,
                    "dollar_risk": dollar_risk, "R": R,
                    "equity_after_trade": current_equity,
                    "FillDelayBars": max(0, delay)})
    return pd.DataFrame(out)

def expectancy(r_multiples: Iterable[float]) -> dict[str, float]:
    x = np.asarray(list(r_multiples), dtype=float)
    x = x[np.isfinite(x)]
    if not len(x):
        return {"n": 0, "win_rate": np.nan, "avg_win": np.nan, "avg_loss": np.nan,
                "expectancy_R": np.nan, "std_R": np.nan, "variance_R": np.nan}
    wins, losses = x[x > 0], x[x < 0]
    w = len(wins) / len(x)
    aw = float(wins.mean()) if len(wins) else 0.0
    al = float(abs(losses.mean())) if len(losses) else 0.0
    return {"n": int(len(x)), "win_rate": float(w), "avg_win": aw, "avg_loss": al,
            "expectancy_R": float(w * aw - (1 - w) * al),
            "std_R": float(np.std(x, ddof=1)) if len(x) > 1 else 0.0,
            "variance_R": float(np.var(x, ddof=1)) if len(x) > 1 else 0.0}

def risk_of_ruin(win_rate: float, payoff_R: float, risk_fraction: float,
                 n_trades: int = 100, runs: int = 200_000, seed: int = 42) -> dict[str, float]:
    """Estimate finite-horizon 50% capital-loss risk and loss-streak probabilities.

    With fractional-risk sizing and risk_fraction < 1, equity cannot mathematically
    reach zero after a sequence of ordinary -1R losses. A 50% loss of starting
    capital is therefore used as an explicit practical ruin threshold.
    """
    if not (0 <= win_rate <= 1 and payoff_R >= 0 and 0 < risk_fraction < 1):
        raise ValueError("invalid RoR inputs")
    rng = np.random.default_rng(seed)
    wins = rng.random((runs, n_trades)) < win_rate
    returns = np.where(wins, payoff_R, -1.0)
    equity = np.ones(runs)
    max_streak = np.zeros(runs, dtype=int)
    streak = np.zeros(runs, dtype=int)
    below_half = np.zeros(runs, dtype=bool)
    for j in range(n_trades):
        equity *= (1.0 + risk_fraction * returns[:, j])
        streak = np.where(wins[:, j], 0, streak + 1)
        max_streak = np.maximum(max_streak, streak)
        below_half |= equity <= 0.5
    return {
        "probability_of_50pct_capital_loss": float(below_half.mean()),
        "ruin_threshold_equity_multiple": 0.5,
        "p_at_least_5_losses": float((max_streak >= 5).mean()),
        "p_at_least_8_losses": float((max_streak >= 8).mean()),
        "p_at_least_10_losses": float((max_streak >= 10).mean()),
        "median_ending_equity_multiple": float(np.median(equity)),
        "p05_ending_equity_multiple": float(np.quantile(equity, 0.05)),
    }

def correlation_matrix(returns: dict[str, pd.Series]) -> pd.DataFrame:
    """Correlate timestamp-indexed return series using exact time alignment."""
    if not returns:
        return pd.DataFrame()
    normalized = {}
    for symbol, series in returns.items():
        if not isinstance(series.index, pd.DatetimeIndex):
            raise ValueError(f"{symbol} returns must have a DatetimeIndex")
        values = pd.to_numeric(series, errors="coerce").dropna()
        if values.index.tz is None:
            raise ValueError(f"{symbol} return index must be timezone-aware")
        normalized[symbol] = values.sort_index()
    frame = pd.concat(normalized, axis=1).dropna(how="all")
    return frame.corr(min_periods=30)

def rr_sensitivity(entry: float, sl: float, tp: float,
                   d_entry: float = 0.0, d_sl: float = 0.0) -> dict[str, float]:
    """Analytic local derivatives for directional-neutral absolute-distance R:R."""
    e, s, t = entry, sl, tp
    risk, reward = abs(e - s), abs(t - e)
    if risk <= 0:
        raise ValueError("Entry and SL must differ")
    rr = reward / risk
    sign_re = math.copysign(1.0, e - s)
    sign_rw = math.copysign(1.0, t - e)
    drr_de = (-sign_rw * risk - reward * sign_re) / (risk * risk)
    drr_ds = reward * sign_re / (risk * risk)
    drr_dt = sign_rw / risk
    new_rr = abs(t - (e + d_entry)) / abs((e + d_entry) - (s + d_sl))
    return {"RR": rr, "dRR_dEntry": drr_de, "dRR_dSL": drr_ds,
            "dRR_dTP": drr_dt, "RR_after_perturbation": new_rr}

def runs_test(values: Iterable[float]) -> dict[str, float]:
    """Wald-Wolfowitz runs test on positive/negative outcomes."""
    x = np.asarray(list(values), dtype=float)
    x = x[np.isfinite(x) & (x != 0)]
    if len(x) < 10:
        return {"runs": np.nan, "z": np.nan, "p_value": np.nan}
    signs = x > 0
    n1, n2 = int(signs.sum()), int((~signs).sum())
    runs = 1 + int(np.sum(signs[1:] != signs[:-1]))
    n = n1 + n2
    mean = 1 + 2 * n1 * n2 / n
    var = (2 * n1 * n2 * (2 * n1 * n2 - n)) / (n * n * (n - 1))
    z = (runs - mean) / math.sqrt(var) if var > 0 else np.nan
    return {"runs": float(runs), "z": float(z), "p_value": float(2 * stats.norm.sf(abs(z))) if np.isfinite(z) else np.nan}

def one_tailed_tests(r: Iterable[float]) -> dict[str, Any]:
    x = np.asarray(list(r), dtype=float)
    x = x[np.isfinite(x)]
    if len(x) < 2:
        return {"n": len(x), "t_stat": np.nan, "t_p_one_sided": np.nan,
                "wilcoxon_stat": np.nan, "wilcoxon_p_one_sided": np.nan}
    t = stats.ttest_1samp(x, popmean=0.0, alternative="greater")
    try:
        w = stats.wilcoxon(x, alternative="greater", zero_method="wilcox", method="auto")
        ws, wp = float(w.statistic), float(w.pvalue)
    except ValueError:
        ws, wp = np.nan, np.nan
    return {"n": len(x), "mean_R": float(x.mean()), "t_stat": float(t.statistic),
            "t_p_one_sided": float(t.pvalue), "wilcoxon_stat": ws,
            "wilcoxon_p_one_sided": wp}

def approximate_sample_size(mean_effect: float, std_effect: float,
                            alpha: float = 0.05, power: float = 0.80) -> int:
    """Normal-approximation one-sample one-sided sample size; effect must be specified."""
    if mean_effect <= 0 or std_effect <= 0:
        return 2**31 - 1
    z_alpha = stats.norm.ppf(1 - alpha)
    z_power = stats.norm.ppf(power)
    return int(math.ceil(((z_alpha + z_power) * std_effect / mean_effect) ** 2))

def monte_carlo(r: Iterable[float], cfg: Config) -> dict[str, float]:
    x = np.asarray(list(r), dtype=float)
    x = x[np.isfinite(x)]
    if not len(x):
        return {}
    rng = np.random.default_rng(cfg.random_state)
    sims = rng.choice(x, size=(cfg.monte_carlo_runs, cfg.monte_carlo_trades), replace=True)
    eq = np.full(cfg.monte_carlo_runs, cfg.starting_equity, dtype=float)
    peak = eq.copy()
    max_dd = np.zeros_like(eq)
    for j in range(cfg.monte_carlo_trades):
        eq *= np.maximum(0.0, 1.0 + cfg.risk_percent / 100.0 * sims[:, j])
        peak = np.maximum(peak, eq)
        dd = np.divide(peak - eq, peak, out=np.zeros_like(eq), where=peak > 0)
        max_dd = np.maximum(max_dd, dd)
    return {"runs": cfg.monte_carlo_runs, "trades_per_run": cfg.monte_carlo_trades,
            "median_ending_balance": float(np.median(eq)),
            "p05_ending_balance": float(np.quantile(eq, 0.05)),
            "p95_ending_balance": float(np.quantile(eq, 0.95)),
            "median_max_drawdown_pct": float(np.median(max_dd) * 100),
            "p95_max_drawdown_pct": float(np.quantile(max_dd, 0.95) * 100)}

def _purged_splits(
    data: pd.DataFrame, n_splits: int, embargo: int, bar_minutes: int
):
    """Expanding walk-forward folds purged by each training trade's actual exit time."""
    if not {"time", "exit_time"}.issubset(data.columns):
        raise ValueError("Purged validation requires signal time and realized exit_time")
    indices = np.arange(len(data))
    blocks = np.array_split(indices, n_splits + 1)
    signal_times = pd.to_datetime(data["time"], utc=True)
    exit_times = pd.to_datetime(data["exit_time"], utc=True)
    for k in range(1, len(blocks)):
        val = blocks[k]
        if len(val) == 0:
            continue
        val_start = signal_times.iloc[int(val[0])]
        purge_cutoff = val_start - pd.Timedelta(minutes=embargo * bar_minutes)
        candidates = indices[:int(val[0])]
        train = candidates[
            exit_times.iloc[candidates].notna().to_numpy()
            & (exit_times.iloc[candidates] < purge_cutoff).to_numpy()
        ]
        if len(train) < 20:
            continue
        yield train, val


def train_meta_labeler(setups: pd.DataFrame, cfg: Config) -> tuple[dict[str, Any], Optional[Any]]:
    if setups.empty or "R" not in setups:
        return {"status": "not_trained", "reason": "No simulated trade outcomes"}, None
    data = setups.copy()
    data = data.loc[data["filled"].eq(True) & data["R"].notna()].sort_values("time")
    if len(data) < 40:
        return {"status": "not_trained", "reason": f"Need >=40 labeled fills; found {len(data)}"}, None
    feature_cols = [c for c in FEATURES if c in data.columns]
    X = data[feature_cols].replace([np.inf, -np.inf], np.nan)
    y = (data["R"].astype(float) > 0).astype(int)
    if y.nunique() < 2:
        return {"status": "not_trained", "reason": "Labels contain only one class"}, None
    model = Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("scale", StandardScaler()),
        ("classifier", RandomForestClassifier(
            n_estimators=400, max_depth=4, min_samples_leaf=8,
            class_weight="balanced_subsample", random_state=cfg.random_state,
            n_jobs=-1,
        )),
    ])
    oof_prob = np.full(len(data), np.nan)
    aucs, precisions, briers = [], [], []
    for tr, va in _purged_splits(data, cfg.n_splits, cfg.embargo_bars, TF_MINUTES[cfg.execution_timeframe]):
        if y.iloc[tr].nunique() < 2 or y.iloc[va].nunique() < 2:
            continue
        fold_model = Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("scale", StandardScaler()),
            ("classifier", RandomForestClassifier(
                n_estimators=300, max_depth=4, min_samples_leaf=8,
                class_weight="balanced_subsample", random_state=cfg.random_state, n_jobs=-1,
            )),
        ])
        fold_model.fit(X.iloc[tr], y.iloc[tr])
        p = fold_model.predict_proba(X.iloc[va])[:, 1]
        oof_prob[va] = p
        aucs.append(roc_auc_score(y.iloc[va], p))
        pred = p >= cfg.min_probability_threshold
        precisions.append(precision_score(y.iloc[va], pred, zero_division=0))
        briers.append(brier_score_loss(y.iloc[va], p))
    valid = np.isfinite(oof_prob)
    if valid.sum() < 10:
        return {"status": "not_trained", "reason": "Insufficient valid purged walk-forward folds"}, None
    # Threshold selection is based only on OOF predictions, requiring at least 20 accepted trades.
    thresholds = np.round(np.arange(0.50, 0.81, 0.01), 2)
    threshold_rows = []
    for th in thresholds:
        mask = valid & (oof_prob >= th)
        if mask.sum() < 20:
            continue
        threshold_rows.append((float(th), int(mask.sum()), float(y.iloc[mask].mean())))
    if threshold_rows:
        # Maximize accepted-trade win rate, then prefer greater coverage, deterministic tie-break.
        best = sorted(threshold_rows, key=lambda z: (z[2], z[1], -z[0]), reverse=True)[0]
        optimal_threshold = best[0]
    else:
        optimal_threshold = cfg.min_probability_threshold
    model.fit(X, y)
    result = {
        "status": "trained",
        "rows": int(len(data)),
        "features": feature_cols,
        "walk_forward_auc_mean": float(np.mean(aucs)) if aucs else None,
        "walk_forward_precision_mean": float(np.mean(precisions)) if precisions else None,
        "walk_forward_brier_mean": float(np.mean(briers)) if briers else None,
        "MinProbabilityThreshold": optimal_threshold,
        "MinFVG_ATR_Ratio": float(max(0.0, data["FVG_ATR_Ratio"].quantile(0.25))),
        "MaxATR_Multiplier": float(data["ATR_Regime"].quantile(0.95)),
        "threshold_candidates": [
            {"threshold": th, "accepted": n, "win_rate": wr}
            for th, n, wr in threshold_rows
        ],
        "warning": "Calibration is research-only; require untouched out-of-sample validation and broker demo evidence.",
    }
    return result, model

def graduation_decision(trades: pd.DataFrame, cfg: Config) -> dict[str, Any]:
    filled = trades.loc[trades.get("filled", pd.Series(False, index=trades.index)).eq(True)].copy()
    r = filled["R"].dropna().to_numpy() if "R" in filled else np.array([])
    tests = one_tailed_tests(r)
    enough = len(r) >= cfg.graduation_min_trades
    passed = enough and tests["t_p_one_sided"] < cfg.alpha and tests["wilcoxon_p_one_sided"] < cfg.alpha and tests["mean_R"] > 0
    return {"filled_trades": int(len(r)), "minimum_filled_trades": cfg.graduation_min_trades,
            "tests": tests, "graduation_pass": bool(passed),
            "rule": "PASS only if N>=minimum, mean R>0, one-sided t-test p<alpha, and one-sided Wilcoxon p<alpha."}

def save_json(path: Path, obj: Any) -> None:
    def clean(v):
        if isinstance(v, dict): return {str(k): clean(val) for k, val in v.items()}
        if isinstance(v, (list, tuple)): return [clean(z) for z in v]
        if isinstance(v, (np.integer,)): return int(v)
        if isinstance(v, (np.floating,)): return None if not np.isfinite(v) else float(v)
        if isinstance(v, (np.bool_,)): return bool(v)
        if isinstance(v, pd.Timestamp): return v.isoformat()
        if isinstance(v, float) and not np.isfinite(v): return None
        return v
    path.write_text(json.dumps(clean(obj), indent=2, default=str), encoding="utf-8")

def discover_data(data_dir: Path, explicit: list[str], broker_offset: int) -> dict[str, dict[str, pd.DataFrame]]:
    result: dict[str, dict[str, pd.DataFrame]] = {}
    for item in explicit:
        try:
            key, path = item.split("=", 1)
            symbol, tf = key.split(":", 1)
        except ValueError as exc:
            raise ValueError(f"Invalid --ohlcv {item!r}; expected SYMBOL:TIMEFRAME=PATH") from exc
        symbol, tf = symbol.upper(), tf.upper()
        if symbol not in SYMBOLS or tf not in TIMEFRAMES:
            raise ValueError(f"Unsupported symbol/timeframe: {symbol}:{tf}")
        result.setdefault(symbol, {})[tf] = load_ohlcv(Path(path), broker_offset)
    if data_dir.exists():
        for p in data_dir.glob("*.csv"):
            m = re.match(r"^(EURUSD|XAUUSD|BTCUSD)[_-](M5|M15|H1|H4|D1|W1)", p.stem.upper())
            if m:
                sym, tf = m.group(1), m.group(2)
                result.setdefault(sym, {}).setdefault(tf, load_ohlcv(p, broker_offset))
    return result

def _attach_open_price_diagnostics(
    symbol: str, setups: pd.DataFrame, timeframes: dict[str, pd.DataFrame], cfg: Config,
) -> pd.DataFrame:
    """Attach observational multiple-open context to detected setups.

    Context is evaluated at the setup candle close. It is deliberately not used
    to accept/reject setups or alter entry, stop, target, sizing, or simulation.
    """
    if not cfg.enable_open_price_diagnostics or setups.empty:
        return setups
    empty_w1 = pd.DataFrame(
        columns=["open", "high", "low", "close"],
        index=pd.DatetimeIndex([], tz="UTC"),
    )
    open_cfg = OpenPriceConfig(
        neutral_atr=cfg.open_price_neutral_atr,
        min_directional_score=cfg.open_price_min_directional_score,
        reclaim_lookback_bars=cfg.open_price_reclaim_lookback_bars,
        session_max_delay_minutes=cfg.open_price_session_max_delay_minutes,
    )
    cache: dict[pd.Timestamp, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    execution_minutes = TF_MINUTES.get(cfg.execution_timeframe, 5)
    for _, setup in setups.iterrows():
        setup_time = pd.Timestamp(setup["time"])
        if setup_time.tzinfo is None:
            raise ValueError("setup timestamps must be timezone-aware for open-price audit")
        asof = setup_time + pd.Timedelta(minutes=execution_minutes)
        if asof not in cache:
            context = build_open_price_context(
                symbol=symbol,
                m5=timeframes["M5"],
                d1=timeframes["D1"],
                w1=timeframes.get("W1", empty_w1),
                asof=asof,
                config=open_cfg,
            )
            item: dict[str, Any] = {
                "open_price_score": context.bullish_score,
                "open_price_coverage": context.coverage,
                "open_price_state": context.state.value,
                "open_price_data_quality": "|".join(context.data_quality),
                "open_price_crossed_levels": "|".join(context.crossed_levels),
                "open_price_bullish_reclaims": "|".join(context.bullish_reclaims),
                "open_price_bearish_reclaims": "|".join(context.bearish_reclaims),
            }
            direction = int(setup["direction"])
            if direction not in (-1, 1):
                raise ValueError("setup direction must be -1 (short) or 1 (long)")
            directional_score = (
                direction * context.bullish_score
                if context.bullish_score is not None else None
            )
            if context.state.value == "TRANSITIONING":
                alignment = "TRANSITIONING"
            elif context.state.value == "INSUFFICIENT_DATA":
                alignment = "INSUFFICIENT"
            elif directional_score is None:
                alignment = "INSUFFICIENT"
            elif directional_score >= open_cfg.min_directional_score:
                alignment = "ALIGNED"
            elif directional_score <= -open_cfg.min_directional_score:
                alignment = "OPPOSED"
            else:
                alignment = "NON_DIRECTIONAL"
            item["open_price_signal_directional_score"] = directional_score
            item["open_price_signal_alignment"] = alignment
            for level_name, level in context.levels.items():
                item[f"open_price_{level_name}"] = level.price
                item[f"open_price_{level_name}_position"] = level.position
                item[f"open_price_{level_name}_distance_atr"] = level.distance_atr
                item[f"open_price_{level_name}_source"] = level.source
                item[f"open_price_{level_name}_status"] = level.status
            cache[asof] = item
        rows.append(cache[asof])
    diagnostics = pd.DataFrame(rows, index=setups.index)
    return pd.concat([setups.copy(), diagnostics], axis=1)


def run_research(data: dict[str, dict[str, pd.DataFrame]], cfg: Config, outdir: Path,
                 trade_export: Optional[Path] = None) -> dict[str, Any]:
    """Run research detection, then execute all detected setups in one portfolio."""
    # Local import avoids a module cycle: portfolio_simulator uses Config and
    # strategy helpers from this module.
    from portfolio_simulator import simulate_portfolio

    outdir.mkdir(parents=True, exist_ok=True)
    setups_by_symbol: dict[str, pd.DataFrame] = {}
    bars_by_symbol: dict[str, pd.DataFrame] = {}
    setup_counts: dict[str, int] = {}
    returns_by_symbol: dict[str, pd.Series] = {}

    if trade_export:
        imported = load_trade_export(trade_export, cfg.broker_gmt_offset)
        imported.to_csv(outdir / "imported_mt5_trades.csv", index=False)
        risk_col = _first_existing(imported.columns, ("initial_risk", "risk", "risk_amount"))
        if risk_col:
            imported["R"] = imported["profit"] / pd.to_numeric(
                imported[risk_col], errors="coerce"
            ).replace(0, np.nan)
        else:
            imported["R"] = np.nan
        imported.to_csv(outdir / "trade_export_audit.csv", index=False)

    for symbol, tfs in data.items():
        required = {"M5", "H1", "H4", "D1"}
        if cfg.execution_timeframe == "M15":
            required.add("M15")
        missing = required - set(tfs)
        if missing:
            warnings.warn(f"{symbol}: missing {sorted(missing)}; symbol skipped")
            continue
        execution = tfs[cfg.execution_timeframe]
        setups = detect_setups(
            symbol, execution, tfs["H1"], tfs["H4"], tfs["D1"], cfg
        )
        setups = _attach_open_price_diagnostics(symbol, setups, tfs, cfg)
        setups_by_symbol[symbol] = setups
        bars_by_symbol[symbol] = execution
        setup_counts[symbol] = int(len(setups))

    if cfg.enable_open_price_diagnostics:
        context_frames = []
        for symbol, frame in sorted(setups_by_symbol.items()):
            context_columns = [
                column for column in frame.columns
                if column.startswith("open_price_")
            ]
            if context_columns:
                selected = frame[["time", "symbol", "direction"] + context_columns].copy()
                context_frames.append(selected)
        if context_frames:
            pd.concat(context_frames, ignore_index=True).to_csv(
                outdir / "open_price_contexts.csv", index=False
            )

    if setups_by_symbol:
        combined = simulate_portfolio(
            setups_by_symbol, bars_by_symbol, cfg.starting_equity, cfg
        )
        equity_curve = combined.attrs.get("equity_curve", pd.DataFrame())
        if not equity_curve.empty:
            equity_curve.to_csv(outdir / "portfolio_equity_curve.csv", index=False)
        for symbol in sorted(setups_by_symbol):
            symbol_trades = combined.loc[combined["symbol"] == symbol].copy()
            if not symbol_trades.empty:
                symbol_trades.to_csv(
                    outdir / f"{symbol}_setups_and_fills.csv", index=False
                )
                valid = symbol_trades.loc[
                    symbol_trades["R"].notna() & symbol_trades["exit_time"].notna(),
                    ["exit_time", "R"],
                ].copy()
                if not valid.empty:
                    exit_times = pd.to_datetime(valid["exit_time"], utc=True).dt.tz_convert(WAT)
                    valid["session_date"] = exit_times.dt.normalize()
                    returns_by_symbol[symbol] = valid.groupby("session_date")["R"].sum()
        combined.sort_values(["time", "symbol"], kind="stable").to_csv(
            outdir / "all_setups_and_fills.csv", index=False
        )
    else:
        combined = pd.DataFrame()
        equity_curve = pd.DataFrame()
        combined.attrs["ending_balance"] = cfg.starting_equity
        combined.attrs["marked_equity_at_data_end"] = cfg.starting_equity

    completed = (
        combined.loc[combined["R"].notna()].copy()
        if "R" in combined else pd.DataFrame()
    )
    if not completed.empty and "exit_time" in completed:
        completed = completed.sort_values(["exit_time", "symbol"], kind="stable")
    r = completed["R"].to_numpy(dtype=float) if "R" in completed else np.array([])

    summary = expectancy(r)
    summary["total_setups"] = int(len(combined))
    summary["filled_trades"] = int(combined["filled"].sum()) if "filled" in combined else 0
    summary["fill_rate_pct"] = (
        100 * summary["filled_trades"] / summary["total_setups"]
        if summary["total_setups"] else np.nan
    )
    ending_balance = float(combined.attrs.get("ending_balance", cfg.starting_equity))
    marked_equity = float(combined.attrs.get("marked_equity_at_data_end", ending_balance))
    summary["ending_balance_fixed_risk"] = ending_balance
    summary["marked_equity_at_data_end"] = marked_equity
    if not equity_curve.empty and "equity" in equity_curve:
        curve_values = equity_curve["equity"].astype(float).to_numpy()
        peaks = np.maximum.accumulate(curve_values)
        drawdowns = np.divide(
            peaks - curve_values, peaks,
            out=np.zeros_like(curve_values), where=peaks > 0,
        )
        summary["max_drawdown_pct"] = float(np.max(drawdowns) * 100.0)
        summary["portfolio_equity_curve_status"] = "COMPUTED_SHARED_CHRONOLOGICAL_SIMULATION"
    else:
        summary["max_drawdown_pct"] = 0.0
        summary["portfolio_equity_curve_status"] = (
            "NO_EVENTS: no valid symbol data or no portfolio timeline events."
        )
    summary["portfolio_risk_rejections"] = (
        int(combined["outcome"].isin(["SKIP_PORTFOLIO_RISK", "SKIP_MIN_LOT_RISK"]).sum())
        if "outcome" in combined else 0
    )
    summary["portfolio_censored_exposures"] = (
        int(combined["risk_reserved_at_end"].sum())
        if "risk_reserved_at_end" in combined else 0
    )
    summary["per_symbol_setups"] = setup_counts

    audit = {
        "summary": summary,
        "tests": one_tailed_tests(r),
        "runs_test": runs_test(r),
        "monte_carlo": monte_carlo(r, cfg),
        "risk_of_ruin": {
            "risk_1_5pct": risk_of_ruin(0.5, 2.0, 0.015, cfg.monte_carlo_trades, seed=cfg.random_state),
            "risk_2_5pct": risk_of_ruin(0.5, 2.0, 0.025, cfg.monte_carlo_trades, seed=cfg.random_state + 1),
        },
        "graduation": graduation_decision(combined, cfg) if not combined.empty else {
            "graduation_pass": False, "reason": "No simulated trades"
        },
        "rr_sensitivity_example": rr_sensitivity(
            1.1000, 1.0980, 1.1040, d_entry=0.0001, d_sl=-0.0001
        ),
        "portfolio_risk_snapshot": combined.attrs.get("portfolio_snapshot", {}),
        "config": asdict(cfg),
        "EA_input_mapping": {
            "MinFVG_ATR_Ratio": "min_fvg_atr_ratio",
            "MaxAdjacentATRMultiplier": "max_adjacent_atr_multiplier",
            "ManipulationMinBars": "manipulation_min_bars",
            "ManipulationMaxBars": "manipulation_max_bars",
            "H4SweepLookbackBars": "h4_sweep_lookback_bars",
            "H4TargetLookbackBars": "h4_target_lookback_bars",
            "MaxATR_Multiplier": "max_atr_multiplier",
            "EntryMode": "entry mode enum per symbol",
            "RiskPercent": "risk_percent",
            "MaxSingleTradeRiskPercent": "max_single_trade_risk_percent",
            "MaxCorrelatedUSDRiskPercent": "max_correlated_usd_risk_percent",
            "DailyMaxLossPercent": "daily_max_loss_percent",
            "BrokerGMTOffset": "broker_gmt_offset",
            "MinProbabilityThreshold": "min_probability_threshold",
        },
    }
    corr = correlation_matrix(returns_by_symbol) if len(returns_by_symbol) >= 2 else pd.DataFrame()
    if not corr.empty:
        corr.to_csv(outdir / "usd_asset_return_correlation.csv")
        audit["return_correlation_matrix"] = corr.to_dict()
    ml_result, _ = train_meta_labeler(combined, cfg) if not combined.empty else (
        {"status": "not_trained"}, None
    )
    audit["meta_labeler"] = ml_result
    save_json(outdir / "research_audit.json", audit)
    save_json(outdir / "calibrated_ea_inputs.json", {
        "MinFVG_ATR_Ratio": ml_result.get("MinFVG_ATR_Ratio", cfg.min_fvg_atr_ratio),
        "MaxAdjacentATRMultiplier": cfg.max_adjacent_atr_multiplier,
        "ManipulationMinBars": cfg.manipulation_min_bars,
        "ManipulationMaxBars": cfg.manipulation_max_bars,
        "H4SweepLookbackBars": cfg.h4_sweep_lookback_bars,
        "H4TargetLookbackBars": cfg.h4_target_lookback_bars,
        "MaxATR_Multiplier": ml_result.get("MaxATR_Multiplier", cfg.max_atr_multiplier),
        "MinProbabilityThreshold": ml_result.get("MinProbabilityThreshold", cfg.min_probability_threshold),
        "EntryMode": {
            "EURUSD": cfg.eurusd_entry_mode,
            "XAUUSD": cfg.xauusd_entry_mode,
            "BTCUSD": cfg.btcusd_entry_mode,
        },
        "RiskPercent": cfg.risk_percent,
        "MaxSingleTradeRiskPercent": cfg.max_single_trade_risk_percent,
        "MaxCorrelatedUSDRiskPercent": cfg.max_correlated_usd_risk_percent,
        "DailyMaxLossPercent": cfg.daily_max_loss_percent,
        "BrokerGMTOffset": cfg.broker_gmt_offset,
    })
    return audit

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="CISD offline quantitative research and validation engine")
    p.add_argument("--data-dir", type=Path, default=Path("."))
    p.add_argument("--ohlcv", action="append", default=[], help="SYMBOL:TIMEFRAME=PATH; repeatable")
    p.add_argument("--trades-csv", type=Path)
    p.add_argument("--output-dir", type=Path, default=Path("cisd_research_output"))
    p.add_argument("--broker-gmt-offset", type=int, default=0)
    p.add_argument(
        "--enable-wat-session-filter", action="store_true",
        help="Restrict setup detection and pending-order lifetime to weekdays 08:00-21:00 WAT (default: broker-permitted 24/7)",
    )
    p.add_argument("--execution-timeframe", choices=("M5", "M15"), default="M5")
    p.add_argument("--starting-equity", type=float, default=100.0)
    p.add_argument("--risk-percent", type=float, default=1.5)
    p.add_argument("--max-single-trade-risk-percent", type=float, default=2.5)
    p.add_argument("--max-correlated-usd-risk-percent", type=float, default=3.0)
    p.add_argument("--daily-max-loss-percent", type=float, default=4.0)
    p.add_argument("--weekly-max-loss-percent", type=float, default=10.0)
    p.add_argument("--min-rr", type=float, default=2.0)
    p.add_argument("--min-fvg-atr-ratio", type=float, default=0.0)
    p.add_argument("--max-adjacent-atr-multiplier", type=float, default=0.5)
    p.add_argument("--manipulation-min-bars", type=int, default=1)
    p.add_argument("--manipulation-max-bars", type=int, default=3)
    p.add_argument("--h4-sweep-lookback-bars", type=int, default=1)
    p.add_argument("--h4-target-lookback-bars", type=int, default=30)
    p.add_argument("--max-atr-multiplier", type=float, default=3.0)
    p.add_argument("--min-probability-threshold", type=float, default=0.58)
    p.add_argument("--monte-carlo-runs", type=int, default=1000)
    p.add_argument("--monte-carlo-trades", type=int, default=100)
    p.add_argument("--graduation-min-trades", type=int, default=100)
    p.add_argument(
        "--disable-open-price-diagnostics", action="store_false",
        dest="enable_open_price_diagnostics", default=True,
        help="Disable observational multiple-open context columns in research outputs",
    )
    p.add_argument("--open-price-neutral-atr", type=float, default=0.05)
    p.add_argument("--open-price-min-directional-score", type=float, default=0.50)
    p.add_argument("--open-price-reclaim-lookback-bars", type=int, default=3)
    p.add_argument("--open-price-session-max-delay-minutes", type=int, default=15)
    return p

def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = Config(
        broker_gmt_offset=args.broker_gmt_offset,
        enable_wat_session_filter=args.enable_wat_session_filter,
        execution_timeframe=args.execution_timeframe,
        starting_equity=args.starting_equity,
        risk_percent=args.risk_percent,
        max_single_trade_risk_percent=args.max_single_trade_risk_percent,
        max_correlated_usd_risk_percent=args.max_correlated_usd_risk_percent,
        daily_max_loss_percent=args.daily_max_loss_percent,
        weekly_max_loss_percent=args.weekly_max_loss_percent,
        min_rr=args.min_rr,
        min_fvg_atr_ratio=args.min_fvg_atr_ratio,
        max_adjacent_atr_multiplier=args.max_adjacent_atr_multiplier,
        manipulation_min_bars=args.manipulation_min_bars,
        manipulation_max_bars=args.manipulation_max_bars,
        h4_sweep_lookback_bars=args.h4_sweep_lookback_bars,
        h4_target_lookback_bars=args.h4_target_lookback_bars,
        max_atr_multiplier=args.max_atr_multiplier,
        min_probability_threshold=args.min_probability_threshold,
        monte_carlo_runs=args.monte_carlo_runs,
        monte_carlo_trades=args.monte_carlo_trades,
        graduation_min_trades=args.graduation_min_trades,
        enable_open_price_diagnostics=args.enable_open_price_diagnostics,
        open_price_neutral_atr=args.open_price_neutral_atr,
        open_price_min_directional_score=args.open_price_min_directional_score,
        open_price_reclaim_lookback_bars=args.open_price_reclaim_lookback_bars,
        open_price_session_max_delay_minutes=args.open_price_session_max_delay_minutes,
    )
    data = discover_data(args.data_dir, args.ohlcv, cfg.broker_gmt_offset)
    if not data and not args.trades_csv:
        print("No OHLCV or trade CSV inputs found. Supply --data-dir, --ohlcv, or --trades-csv.", file=sys.stderr)
        return 2
    audit = run_research(data, cfg, args.output_dir, args.trades_csv)
    print(json.dumps(audit, indent=2, default=str))
    print(f"\nResearch outputs written to: {args.output_dir.resolve()}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
