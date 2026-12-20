# EA / Python H1-H4 parity audit

Date: 2026-12-20  
Branch: `fix/simulator-exit-continuation`  
Scope: source-level comparison of `CISD_Master_EA.mq5` and `quant_research.py`. No trading logic was changed by this audit.

## Executive result

H1/H4 setup qualification is not currently equivalent between the EA and Python research simulator. The differences are material and can change which setups are accepted and which target is selected. A tester run with zero FVG passes cannot validate these downstream stages.

## H1 differences

| Area | EA | Python research | Consequence |
|---|---|---|---|
| Swing recency | `FindLatestSwing(..., start_shift=3)` with `SwingRight=2`; the pivot must have three additional newer closed H1 bars after confirmation. | `confirmed_swings(...)` selects the most recent pivot once its configured right-side bars have closed; it does not impose the extra three-bar delay. | Python may use a more recently confirmed swing level than the EA. |
| Sweep/reclaim condition | One of the latest six closed H1 candles must itself have both the wick through the swing and the close back across it. | Python tests whether any of the latest six lows/highs crossed the level and, separately, whether any of those closes reclaimed it. The wick and reclaim may occur on different candles. | Python can accept a multi-candle sequence that the EA rejects. |
| POI fallback | Requires the H1 sweep; no order-block fallback is implemented in `DetectH1Sweep`. | Accepts either the H1 sweep or a recent unmitigated opposite-colour H1 candle range (POI fallback). | Python can qualify setups that the EA cannot qualify. |

The Python POI fallback scans recent opposite-colour H1 candles and rejects a candidate if any later H1 candle overlaps its range. The EA currently exposes the reclaimed swing level as `h1poi`; it does not reproduce this POI search.

## H4 differences

| Area | EA | Python research | Consequence |
|---|---|---|---|
| Liquidity sweep window | Requires the latest closed H4 candle to sweep the previous closed D1 low (long) or high (short). | Checks the latest `bias_recent_h4_bars` closed H4 candles (default 12) for a sweep of the previous D1 low/high; if absent, it checks for a sweep of the latest confirmed H4 swing low/high. | Python accepts older recent H4 draws and swing-liquidity alternatives that the EA rejects. |
| Swing availability | Long target needs a confirmed H4 swing high; short target needs a confirmed H4 swing low. | Requires both at least one confirmed H4 swing high and one confirmed H4 swing low before either direction can proceed. | Python can reject a direction when the EA has the required directional swing. |
| Target selection | Selects the D1 extreme when it lies between the latest H4 close and the directional swing; otherwise uses the swing, with a directional fallback to the farther of the two levels if needed. | Selects whichever of the D1 extreme and directional swing is closest in absolute distance to the latest H4 close, without first filtering candidates to the correct side of that close. | Python can select a target on the wrong side of the latest H4 close; absolute-distance RR can then conceal the directional error. |

## H4 parity correction implemented on the feature branch

The H4 sweep and target-history inputs are now explicitly separated in both engines:

| Input | Default | Purpose |
|---|---:|---|
| `H4SweepLookbackBars` / `h4_sweep_lookback_bars` | 1 | Number of newest closed H4 candles checked for a sweep of the previous closed D1 low/high. |
| `H4TargetLookbackBars` / `h4_target_lookback_bars` | 30 | Closed H4 history loaded for the directional swing used in target selection. |

The Python H4 qualification now mirrors the EA's current rule: it requires a D1 liquidity sweep within the configured sweep window; an H4 swing sweep is not a substitute. It requires only the directionally relevant H4 swing (high for long, low for short), applies the EA's D1-extreme-versus-swing target-selection formula rather than selecting by absolute distance, and reproduces the EA's additional two-closed-bar swing eligibility delay (`FindLatestSwing` starts at series shift 2).

The Python CLI exposes `--h4-sweep-lookback-bars` and `--h4-target-lookback-bars`; the calibrated EA input export includes both values. The EA exposes matching inputs and defaults. The strict parity baseline is therefore 1 sweep bar / 30 target-history bars. The sweep window can later be varied independently without changing target history.

Synthetic tests are added in `tests/test_h4_ea_parity.py` for defaults, the one-bar boundary, configurable sweep windows, rejection of the H4-swing fallback, directional swing requirements, and EA target-selection precedence. These tests still need to be run locally together with the full suite.

## Shared timing and swing notes

- EA `CopySeries` reads closed bars only using MT5 shift 1.
- Python `_closed_bars_asof` includes only source bars whose close time is no later than the execution bar close.
- At an aligned timeframe boundary these approaches are intended to select the same last closed H1/H4/D1 candle, but timestamp-boundary fixtures should be added to prove this.
- Both swing implementations use the configured left/right confirmation widths and require a unique extreme. The H1 extra recency offset described above is an additional EA-only rule.
- Python's H4 `bias_recent_h4_bars` defaults to 12. The source comment in the EA describes an H4 draw within 30 bars, while the actual EA implementation currently checks only the latest closed H4 bar.

## Recommended correction plan

1. Treat the documented strategy hierarchy (D1 context -> H4 liquidity draw/target -> H1 sweep or valid POI -> M5 manipulation/CISD/FVG) as the intended strategy contract.
2. Before changing the EA, decide the exact H4 liquidity-draw window and whether a confirmed H4 swing sweep is an allowed alternative to a D1 PDH/PDL sweep. The Python default currently implies 12 bars; the EA comment says 30 but the code checks only one.
3. Make H1 sweep/reclaim same-candle by default in Python, matching the stricter and clearer meaning of a sweep-and-reclaim candle. Preserve the POI fallback only if it is explicitly part of the intended H1 strategy, then implement the same mitigation rule in the EA.
4. Make target selection directional in Python: long targets must be above the executable entry/current price and short targets below it. Match the EA's D1-versus-H4 target selection exactly, or update both implementations together under an explicitly approved rule.
5. Add synthetic parity tests for H1 swing recency, same-candle sweep/reclaim, POI mitigation, H4 lookback boundaries, H4 swing fallback, target-side validity, and closed-bar alignment.
6. Only after the strategy contract is settled, update EA and Python together and run the existing two-week Strategy Tester window (2026-12-01 through 2026-12-19) on a confirmed newly compiled EA build.

## Current disposition

- No production strategy logic changed in this audit.
- Do not interpret the current research simulator as EA-equivalent.
- Do not relax the FVG geometry or adjacency threshold based on the latest log.
- PR #5 must remain draft and unmerged. No demo/live-trading approval is implied.
