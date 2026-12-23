# Open Price Engine — Phase 6 out-of-sample preregistration

**Status:** frozen protocol; prospective evaluation not yet run  
**Development sample:** 2026-12-01 through 2026-12-19 UTC  
**Untouched evaluation window:** 2026-12-20 00:00:00 through 2027-03-19 23:59:59 UTC (inclusive)  
**Evaluation data tail:** retain broker M5 bars through at least 2027-03-20 02:00 UTC so the final eligible event can complete the longest 24-bar forward horizon.  
**Protocol version:** 1.0  
**Machine-readable companion:** `docs/OPEN_PRICE_OOS_PREREGISTRATION.json`

This document freezes the evaluation before the designated evaluation period is analysed. The December development sample is exploratory and must not be pooled with the evaluation sample when calculating the primary result.

## 1. Research question and hypothesis

Does the direction-aware Open Price alignment label at a pre-FVG CISD confirmation distinguish subsequent directional price movement?

The confirmatory contrast is **ALIGNED versus OPPOSED**. The hypothesis is that the ALIGNED cohort has a higher direction-adjusted return than the OPPOSED cohort at the fixed 12-bar (60-minute) horizon.

This is a relative event-study hypothesis. It does not assert that either cohort is profitable after costs, that events are tradable, or that Open Price alignment improves the existing CISD strategy.

## 2. Frozen event population and labels

- Include every eligible direction-specific pre-FVG CISD shadow event emitted by the existing EA diagnostic path for EURUSD, XAUUSD and BTCUSD.
- Keep the existing event definition, timestamp alignment, Open Price references, ATR(14), weights, score calculation, coverage rules and label thresholds unchanged.
- Use the event's closed M5 confirmation-candle close as the reference price and event timestamp. Forward returns begin on the next M5 candle.
- Keep the existing labels: `ALIGNED`, `OPPOSED`, `NON_DIRECTIONAL`, `TRANSITIONING`, `INSUFFICIENT`. Do not relabel or discard events based on later price movement.
- Events with incomplete 12-bar forward windows are excluded from the primary endpoint and counted in the exclusion report. Do not shorten their horizon.
- The primary comparison includes only ALIGNED and OPPOSED events. Other labels remain in secondary descriptive tables.

## 3. Primary endpoint and estimator

**Horizon:** exactly 12 completed M5 bars after the event candle (60 minutes).

**Outcome:** direction-adjusted terminal return divided by the event's audited ATR(14), using the existing Phase 4 event-study calculation.

**Dependence control:** use the existing horizon-specific greedy non-overlapping selection separately for each symbol. Events are sorted chronologically; a same-symbol event is retained only when its event timestamp is at or after the previous retained event's 12-bar forward-window endpoint. This is a statistical sensitivity sample, not a proposed strategy rule.

**Primary effect:** for each symbol, calculate mean ALIGNED return minus mean OPPOSED return. The overall primary estimate is the equally weighted mean of the three symbol-level contrasts. This prevents the symbol with the largest event count from dominating the pooled estimate.

**Uncertainty:** two-sided 95% percentile confidence interval from 5,000 UTC-day cluster-bootstrap resamples. A sampled UTC day contributes all eligible primary events from that day across all three symbols and both labels. Recalculate the three symbol-level contrasts and their equal-weight mean in every replicate. Resampling days globally preserves same-day cross-symbol clustering. The seed is fixed at `20261223`. Do not substitute event-level IID resampling or select a different seed after seeing results.

## 4. Minimum evidence requirements

The primary result is labelled **INSUFFICIENT DATA**, not pass or fail, unless all of these are met:

- At least 30 distinct UTC event days in the evaluation window.
- At least 30 non-overlapping eligible events in each primary label overall.
- At least 10 non-overlapping events in each primary label for each of the three symbols.
- Both primary labels are represented for every symbol in the observed sample and in at least 95% of bootstrap replicates.

Report event counts and days by symbol and label. Do not relax these minima after inspecting the evaluation results.

## 5. Predefined interpretation rule

The primary association is considered **supported in this evaluation window** only if:

1. The equally weighted ALIGNED-minus-OPPOSED effect is at least **+0.10 ATR**; and
2. The lower bound of its two-sided 95% UTC-day cluster-bootstrap interval is greater than zero; and
3. The effect is positive for at least two of the three symbols.

Otherwise report **NOT SUPPORTED** (or **INSUFFICIENT DATA** where Section 4 applies). This classification is a research result only. It does not authorize a trading filter, weight change, threshold change, EA integration, deployment or live trading.

A supported result in this single evaluation window is still not sufficient for strategy promotion. It requires an independently collected second untouched period and a separate strategy-level test using final signals and actual completed trades.

## 6. Secondary and sensitivity analyses

Report, without confirmatory claims:

- Horizons 1, 3, 6 and 24 M5 bars.
- All five alignment labels.
- Per-symbol and per-direction breakdowns.
- All-events results alongside the non-overlapping sample.
- MFE and MAE alongside terminal return.
- Event coverage, incomplete-window exclusions, UTC-day counts and missing-data diagnostics.

Do not select the best horizon, symbol, direction, label or threshold and present it as confirmatory. Do not use secondary findings to modify the primary hypothesis.

## 7. Data integrity and reproducibility

- Use the same broker/server feed and symbol specifications as the development run. Record broker, account environment (demo only), symbol set, timeframe, CSV filenames, file hashes, tester build, EA commit, Python commit and raw log hashes.
- Verify complete MQL5 audit record sets and raw/derived parity against the same exported OHLC history before event outcomes are calculated.
- Freeze the EA source, Open Price Engine source, score weights, thresholds, label logic, ATR implementation, horizons, bootstrap method and seed before running the evaluation.
- Preserve raw tester logs and original OHLC exports. Never overwrite raw evidence with filtered or corrected reports; write new versioned outputs.
- Do not inspect evaluation outcome summaries, tune parameters, or change the protocol while the evaluation is in progress. If a data-quality defect requires a code change, invalidate the affected evaluation run, document the change, and restart with a newly designated untouched period.

## 8. Explicit limitations

This remains a **pre-FVG event study**, not a trade backtest. The events have not passed FVG, H1/H4, net-RR, probability, exposure, risk, order-placement or fill checks. The outcome calculation does not model spread, commission, swap, slippage, entry placement, stops, targets, partial exits or order lifecycle. A positive association therefore cannot be interpreted as executable expectancy.

The development sample contained 446 pre-FVG events over 18 UTC days. Phase 5 results showed wide cohort uncertainty and sensitivity to horizon and symbol. No Open Price filter is justified by those results.

## 9. Gate after this phase

1. Freeze this protocol and machine-readable companion in version control.
2. Confirm the designated evaluation window has not been used for outcome inspection or parameter selection.
3. Collect the complete 2026-12-20 through 2027-03-19 demo/tester period under the frozen build.
4. Run raw and derived parity checks first; then run the event study and this preregistered primary analysis exactly once.
5. Review the result without changing the protocol. A later independent replication and actual completed-trade evidence remain mandatory before any strategy-level decision.

**Safety:** diagnostics only. PR #5 remains draft/unmerged. No live deployment or live trading is authorized.
