# CISD Multiple Open Price Engine

## Status

Phase 1 Python implementation. The engine is observational only: it annotates
research setup rows and does not accept/reject signals or modify entry, stop,
target, sizing, portfolio risk, pending-order lifecycle, or execution.

## Reference levels

The engine tracks six independent references:

| Output key | Definition | Source |
|---|---|---|
| `weekly` | Current broker trading-week open | MT5 W1 candle open |
| `daily` | Current broker trading-day open | MT5 D1 candle open |
| `ny_midnight` | 00:00 America/New_York | First available M5 open at/after boundary |
| `asia` | 00:00 Asia/Tokyo | First available M5 open at/after boundary |
| `london` | 08:00 Europe/London | First available M5 open at/after boundary |
| `new_york` | 08:00 America/New_York | First available M5 open at/after boundary |

Session start times are research defaults, not universal definitions. They must
be frozen before comparative backtests. Python uses IANA timezone data, so
London and New York daylight-saving changes are handled by `zoneinfo`.

For exact broker parity, supply M5, D1 and W1 data from the same MT5 broker and
account feed. If W1 is absent, the engine reports the weekly reference missing;
it does not infer a broker W1 candle from M5. If the latest W1 candle reaches
its nominal seven-day expiry before the next broker W1 candle is published, the
engine retains that last known open for a bounded 24-hour rollover grace. The
level is explicitly marked `ROLLOVER_GRACE` and adds
`WEEKLY_ROLLOVER_GRACE` to data quality; at the end of that grace it becomes
`STALE` and is excluded from score and coverage. This is a bounded research
fallback, not proof that the prior weekly open is the broker's current-week
open. Validate the broker's W1 boundary and publication behavior before any
trading use.

## Timestamp and no-look-ahead contract

- All input indexes and evaluation timestamps must be timezone-aware.
- Inputs identify candle-open timestamps.
- The `asof` timestamp is the close time of the M5 signal candle.
- M5 bars are visible only when their close time is at or before `asof`.
- The currently forming D1/W1 candle's open is allowed because it is known at
  that candle's start; no D1/W1 high, low or close is used to form the open.
- A session open is the first available M5 bar at or after the configured local
  boundary, only if its open timestamp is no later than `asof` and no more than
  `session_max_delay_minutes` after the boundary.
- Missing or late session opens remain unavailable. Previous session values are
  never carried forward.
- The current M5 close and ATR use only completed M5 candles.

## Context calculations

For each available level, the engine records price position and ATR-normalized
distance. A level contributes +1 above, -1 below, and 0 inside the neutral ATR
band. The weighted score is normalized by available weight, while coverage
reports available weight divided by configured total weight.

Default research weights:

| Reference | Weight |
|---|---:|
| Weekly | 0.25 |
| Daily | 0.25 |
| New York midnight | 0.20 |
| Asia | 0.10 |
| London | 0.10 |
| New York session | 0.10 |

Default neutral band is 0.05 ATR. A score at or above +0.50 is
`BULLISH_ALIGNED`; at or below -0.50 is `BEARISH_ALIGNED`. Recent crosses or
reclaims classify the snapshot as `TRANSITIONING`. These are descriptive
research states, not trading permissions.

The event audit distinguishes close-to-close crosses from sweeps/reclaims.
Events are calculated only from the most recent configured number of completed
M5 bars. Bullish reclaim means a recent low traded below a level and a later
closed candle closed back above it; bearish reclaim is symmetric.

## Research integration

`quant_research.py` attaches the following observational fields to detected
setup rows:

- `open_price_score`, `open_price_coverage`, `open_price_state`
- `open_price_data_quality`
- crossed levels and bullish/bearish reclaim lists
- per-level price, position, ATR distance, source and availability status

It exports `open_price_contexts.csv` when at least one setup has a context
snapshot. These columns are not read by the portfolio simulator's risk or
execution decisions. Disable the output with
`--disable-open-price-diagnostics`.

An optional W1 CSV can be supplied as `SYMBOL:W1=path.csv` or named
`SYMBOL_W1.csv`.

## Validation and parity gates

The Python tests cover broker D1/W1 open selection, current forming D1/W1 open
availability, M5 close-time gating, session first-bar selection, missing/late
sessions, London and New York daylight-saving offsets, sweep/reclaim events,
timezone validation, OHLC validation, weighted score coverage, and the
research-pipeline observational integration.

The MQL5 implementation must match the same reference prices and states on
identical broker data before open context may influence any trading decision.
Broker server timezone and historical DST conversion must be explicitly
validated; fixed UTC offsets must not be assumed for London or New York.

## Non-goals in Phase 1

- No entry filter or signal scoring gate.
- No change to CISD, manipulation, sweep, FVG, H1/H4, RR or probability rules.
- No changes to stops, targets, partial exits, trailing logic or risk controls.
- No claim that the initial weights, session starts or thresholds are profitable.
