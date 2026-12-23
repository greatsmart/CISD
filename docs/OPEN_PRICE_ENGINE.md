# CISD Multiple Open Price Engine

## Status

The Open Price Engine remains observational. It does not accept or reject
signals and does not modify entry, stop, target, sizing, portfolio risk,
pending-order lifecycle, or execution.

The paired 2026-12-23 development-data parity run is now retained as
`open_price_parity_20261223.csv`,
`open_price_parity_summary_20261223.json`, and
`open_price_mismatches_20261223.csv`. Its summary reports 12,986/12,986
complete audit snapshots and 497,482/497,482 matching comparisons: 246,734
raw-reference and 250,748 derived-context comparisons, with zero mismatches
overall and per symbol. The mismatch-only CSV is header-only. The JSON binds
both output CSVs by SHA-256:
- Full parity CSV: `66d23cc4297ffbcb82e7e223b2e6cf0f0f0808c200bf36046bb926d6ba20c2a5`
- Mismatch CSV: `88333a8fceb6eb1bae0d5ad30919d112eb9ff813eb2d2290e06c3d91e2970a9e`

This closes the raw/derived parity comparison for this December development
dataset. It is not the frozen Phase 6 evaluation-period evidence: the OOS
window remains 2026-12-20 through 2027-03-19 UTC, and the OOS evidence manifest,
coverage and preflight must bind their own matching evaluation-period inputs
before outcome evaluation is allowed.

### Phase 6 engineering implementation

The frozen OOS evidence pipeline is implemented on
`fix/simulator-exit-continuation`:

- The manifest pins full EA/Python commits and hashes the EA source, exact
  compiled `.ex5` binary, a MetaEditor report with exactly one zero-error /
  zero-warning result, all eleven Python pipeline modules, the nine-file
  EURUSD/XAUUSD/BTCUSD × M5/D1/W1 OHLC matrix, broker symbol specifications,
  preregistration, split tester logs and the Python/pandas/NumPy/timezone
  runtime environment.
- The integrity verifier re-hashes every manifest file, checks the compiled
  binary and compile report, validates the frozen preregistration and rejects
  runtime drift. Preflight and downstream OOS tools repeat the verification.
- The parity summary reports raw and derived comparison totals per symbol and
  requires complete DERIVED and EVENTS records for every complete raw audit
  snapshot. Duplicate OHLC timestamps are rejected.
- The coverage CLI loads only M5 timestamp columns (no OHLC price values); a regression test runs it with timestamp-only CSVs to prevent accidental price-column dependencies. It reconciles every OOS audit
  snapshot to its confirmation candle and requires each pre-FVG shadow event
  to have 12-bar primary and 24-bar maximum-horizon windows using subsequent available broker M5 candles; session/rollover pauses are reported but do not consume a bar.
- The fail-closed preflight revalidates the actual coverage and parity report
  contents, source revisions, tester metadata, evidence hashes, all-symbol
  parity and the full M5 data tail through 2027-03-20 02:00 UTC. It also
  re-hashes both parity CSV outputs and reconciles every mismatch in the full
  parity CSV against the mismatch-only extract and its field/symbol counts.
  The dedicated `parity_artifacts_integrity` gate requires the exact two CSV
  hash bindings, rejects output-path collisions with raw evidence, and checks
  row totals and mismatch distributions against the JSON summary. The
  evaluator repeats these artifact checks immediately before outcome access,
  so post-preflight CSV changes invalidate the evidence authorization.
- Event-study generation, evaluation and result verification are blocked
  until the frozen evaluation window has elapsed. The event-study CLI checks
  the gate before loading forward OHLC outcome values.
- The evaluator validates the frozen symbol/label/horizon set, uses 5,000
  global UTC-day bootstrap samples with seed 20261223, and binds the result to
  its manifest, reports, logs, OHLC data, detail CSV and counts CSV.
- The independent result verifier rechecks the evidence bundle, reruns the
  frozen evaluation and compares both the published result and cohort-count
  CSV. Its verification report records the artifact hashes.

GitHub Actions passed **218 Python tests** on commit
`ceffd5ae6955a5bb3598d9597340b96e1dc2f5fa` (run
[51415033234](https://github.com/greatsmart/CISD/actions/runs/51415033234)).
This includes timestamp-only coverage CLI execution, broker-server UTC-offset
normalization, and regression coverage for timestamp-only M5 tail detection.
No MQL5 source or trading rules were changed in this engineering work, so no
new MetaEditor compile is claimed.

The untouched evaluation window is 2026-12-20 00:00 UTC through
2027-03-19 23:59:59 UTC. As of 2026-12-23 it is still in progress. No OOS
outcomes have been inspected. The evaluator remains blocked until the window,
data tail, parity and evidence checks all pass. This is a pre-FVG event study,
not executed-trade performance or strategy approval. PR #5 remains draft and
unmerged; no demo/live trading approval is implied.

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

## MQL5 Phase 0 reference audit

`CISD_Master_EA.mq5` now contains an observational reference audit.
Set `EnableOpenPriceDiagnostics=true` to emit three short records per
newly closed M5 bar and symbol: `CISD_OPEN_PRICE_CORE`,
`CISD_OPEN_PRICE_SESSIONS_A`, and `CISD_OPEN_PRICE_SESSIONS_B`. In the
current EA source the input default is `true`. The audit is called immediately
after the new closed-M5 event is detected and before `RiskPermission()`, so
risk/session halts do not suppress observational records. The core record
contains the closed-M5 reference price and broker D1/W1 opens, UTC timestamps,
and availability states. The two session records contain all four session
references, timestamps, and availability states. They are split deliberately
to stay below the MetaTrader log-line truncation limit.

The audit uses the configured `BrokerGMTOffset` to translate broker-server
timestamps to UTC. London and New York session boundaries use explicit current
IANA-style DST transition rules (UK last-Sunday March/October; US second-Sunday
March/first-Sunday November); Tokyo is fixed UTC+9. The session reference is
the first available M5 bar at/after the boundary, subject to
`OpenPriceSessionMaxDelayMinutes`. A UTC-calendar-day M5 fallback is labelled
`M5_UTC_DAY_FALLBACK`. Weekly prior-open carry is labelled
`ROLLOVER_GRACE` for at most 24 hours after nominal W1 expiry.

This is a Phase 0 data/reference audit, not yet full Python/MQL5 parity:
it does not yet calculate ATR-normalized positions, weighted scores, crosses,
or reclaim states. `BrokerGMTOffset` is a single configured offset and is
applied to historical broker timestamps; it does not model historical broker
server-offset changes. Broker offset history, W1 rollover publication, and
session bar timestamps must be checked against exported broker data. The audit is
strictly observational and is called before the trading permission gate; it
does not alter any decision or order parameter.

Suggested tester check: enable the input, run a period spanning both UK and US
DST transitions plus a Monday market reopen, and export all three
Open Price audit record types and join them by symbol and `asof_utc`. Compare the UTC-converted D1/W1 timestamps and
session prices with the Python engine fed the same broker M5/D1/W1 history.
Do not enable any future trading filter based on these fields until the
timestamp/reference parity audit is independently reviewed.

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

## Phase 1 raw-reference parity harness

`open_price_parity.py` compares the split MQL5 audit records with the Python
engine using exported history from the same broker/tester run. Supply one CSV
for each of M5, D1 and W1 for every audited symbol. Each CSV must contain a
`timestamp` (or `time`, `date`, `datetime`) column and `open`, `high`, `low`,
`close` columns. Naive timestamps are treated as UTC unless
`--broker-gmt-offset` is supplied; that option interprets naive timestamps as
broker-server time and converts them to UTC.

Example (repeat `--data` for each symbol/timeframe):

```powershell
python open_price_parity.py --audit-log .\tester_open_price.log `
  --data EURUSD:M5=.\EURUSD_M5.csv `
  --data EURUSD:D1=.\EURUSD_D1.csv `
  --data EURUSD:W1=.\EURUSD_W1.csv `
  --data XAUUSD:M5=.\XAUUSD_M5.csv `
  --data XAUUSD:D1=.\XAUUSD_D1.csv `
  --data XAUUSD:W1=.\XAUUSD_W1.csv `
  --broker-gmt-offset 0 `
  --price-tolerance 0.00000001 `
  --output .\open_price_parity.csv
```

Omit `--broker-gmt-offset` when CSV timestamps are already UTC. The report
contains one row per field and snapshot, with MQL5 value, Python value, match
flag and price delta. The command also writes a UTF-8 JSON summary (including
separate raw/derived counts and input SHA-256 hashes) through
`--summary-json-output`, plus a mismatch-only CSV through
`--mismatch-output` (default `open_price_mismatches.csv`). The summary
includes mismatch counts by field and symbol and hashes for both output CSVs.
A passing run produces a header-only mismatch CSV. Exit code 1 indicates at
least one mismatch. The parity CSV, JSON summary and mismatch CSV must be
retained from the same invocation; never pair a summary with a CSV from a
different run. Incomplete
three-record snapshots are counted but excluded from comparisons; duplicate
record types for the same symbol/time are treated as malformed input.

Run the focused tests with:

```powershell
pytest -q tests/test_open_price_parity.py tests/test_open_price_engine.py
```

The first gate is exact timestamp/status agreement and price agreement within
the symbol's verified tick precision. Do not widen tolerance to hide a
systematic offset. Review mismatches by category (timezone, session boundary,
broker bar availability, D1/W1 publication, or price precision) before
changing either implementation. This harness does not yet compare ATR,
distance/position, weighted score, crosses or reclaim states; those are the
next gate after raw reference parity passes.

## Phase 2 derived-context parity audit

The MQL5 audit now emits two additional observational records per closed M5
snapshot: `CISD_OPEN_PRICE_DERIVED` and `CISD_OPEN_PRICE_EVENTS`. The first
contains M5 ATR(14), normalized directional score, coverage, context state,
and each of the six reference levels' position and ATR distance. The second
contains bitmasks for close-to-close crosses, bullish reclaims, and bearish
reclaims. Bit positions follow this fixed order: weekly, daily, New York
midnight, Asia, London, New York session.

The parity harness joins these records with the three raw-reference records
and compares the derived values with the Python engine on the same broker M5,
D1 and W1 history. Derived comparisons are enabled by checking the parser's
record-tag index (not a flattened field dictionary), so the presence of a
shadow record cannot accidentally suppress or overwrite derived comparisons. ATR and normalized distances use a separate absolute
`--derived-tolerance` (default `1e-6`); raw prices continue to use
`--price-tolerance`. Position integers, event masks, state labels and coverage
are compared independently. Do not widen tolerances to suppress systematic
differences. In particular, review ATR implementation/initialization and
neutral-band boundary cases before accepting any mismatch.

This is still diagnostic-only. The derived fields are not connected to
`DetectSignal`, entry/exit logic, sizing, or risk permissions. The Python engine uses the simple moving average of the period's true ranges
to match the MT5 `iATR` buffer; both implementations are checked against the
same completed M5 candle. A clean source compile is not evidence of numerical
parity. A successful derived parity run is required before the
Open Price context can be considered for any future strategy integration.

## Phase 3 candidate-level shadow integration

The EA caches the already-audited Open Price context for the current closed M5
bar. When (and only when) the existing `DetectSignal` routine returns a valid
CISD candidate, it emits one `CISD_OPEN_PRICE_SIGNAL_SHADOW` record containing
candidate direction, the context score, direction-adjusted score, coverage,
state, alignment label, and event masks. The context timestamp is matched to
the signal candle close. A stale or differently timestamped context is not
attached.

The Python research pipeline now adds `open_price_signal_directional_score`
and `open_price_signal_alignment` to each setup row. Labels are descriptive:
`ALIGNED`, `OPPOSED`, `NON_DIRECTIONAL`, `TRANSITIONING`, or
`INSUFFICIENT`. The parity harness can parse the EA candidate record and
compare its fields with the same Python history and context calculation.

**This is not a filter.** The EA still calls the existing risk, exposure,
signal, sizing and order routines in their existing order. The shadow record
is emitted only after the existing signal detector returns true; it cannot
change signal validity, entry, stop, target, probability, risk, or order
placement. A missing Open Price context also does not block a signal.

The six-month tester run produced no final-signal shadow records because no
setup passed the full FVG/H1/H4 chain. To collect diagnostic context without
weakening those filters, the EA now also emits direction-specific
`CISD_OPEN_PRICE_CISD_LONG_SHADOW` and
`CISD_OPEN_PRICE_CISD_SHORT_SHADOW` records immediately after the existing
M5 structure, sweep and CISD confirmation checks pass, before FVG evaluation.
These records carry the same score, directional score, coverage, state,
alignment and event masks, and the parity harness compares them against the
same Python history. Direction-specific tags allow both directions to be
represented at one symbol/timestamp without duplicate-record ambiguity.

**Interpretation boundary:** a pre-FVG CISD shadow record is not a tradable
candidate. It has not passed FVG, H1, H4, RR, probability, spread, exposure or
risk checks. It exists only to measure Open Price context at the CISD
confirmation stage and diagnose whether later strategy filters are removing
all observations. Final-signal records remain separate and continue to mean
that the existing `DetectSignal` routine returned true.

The next evidence gate is a tester run with the updated EA and the Python
research pipeline run on the same broker CSVs. Review pre-FVG CISD shadow
counts and alignment distributions by symbol and direction separately from
final-signal counts. Evaluate trade outcomes by alignment cohort only after
enough completed trades exist. Do not turn any label into an execution gate
or tune weights/thresholds on the same sample used to evaluate performance.


## Shadow alignment cohort reporting

The parity CLI includes a `shadow_alignment_summary` array in its JSON
output. Rows are grouped by stage (`pre_fvg_cisd` versus `final_signal`),
symbol, direction and alignment label, with a count and percentage within that
stage/symbol/direction cohort. These percentages describe only the observed
CISD/shadow population. They do not measure fill probability, trade expectancy,
or predictive value; pre-FVG observations have not passed the downstream
strategy checks and must not be treated as trades.

## Phase 4 descriptive forward-outcome event study

`open_price_event_study.py` measures what happened after pre-FVG CISD
confirmation timestamps without changing the EA or treating those events as
trades. It joins the direction-specific CISD shadow records to the same
broker M5 OHLC history. The event reference is the close of the confirmed M5
candle; the forward window begins with the next M5 candle.

Default horizons are 1, 3, 6, 12 and 24 M5 bars (5 minutes through 2 hours).
For each event/horizon it reports direction-adjusted terminal return, maximum
favorable excursion (MFE), and maximum adverse excursion (MAE), all normalized
by the event's audited ATR(14). The summary groups results by symbol,
direction, and Open Price alignment. Incomplete forward windows are omitted;
no future bars are used to create the event context.

Example:

```powershell
python .\\open_price_event_study.py `
  --audit-log .\\new_audit_part1.log `
  --audit-log .\\new_audit_part2.log `
  --audit-log .\\new_audit_part3.log `
  --data "EURUSD:M5=.\\EURUSD_M5.csv" `
  --data "XAUUSD:M5=.\\XAUUSD_M5.csv" `
  --data "BTCUSD:M5=.\\BTCUSD_M5.csv" `
  --horizons 1,3,6,12,24 `
  --detail-output .\\open_price_event_study.csv `
  --summary-output .\\open_price_event_study_summary.csv `
  --provenance-output .\\open_price_event_study_provenance.json
```

When the audit contains events in the frozen OOS interval (2026-12-20 through
2027-03-19 UTC), the command also requires
`--preflight .\\open_price_oos_preflight.json`. Development-period event
studies remain available without this flag. The CLI blocks OOS outcome
generation unless the evidence preflight has passed.

This is deliberately an **event study, not strategy performance**. Pre-FVG
events have not passed FVG, H1/H4, RR, probability, spread, exposure, risk or
execution checks. Returns omit spread, commission, swap, slippage, entry
placement, stops, targets, and order lifecycle. Events may overlap, so the
summary flags that overlap is possible and does not claim independent
observations. Do not use these results to enable a filter or tune weights on
the same sample. The current 446-event sample is exploratory; validate any
apparent relationship on a separate, later, untouched period and only after
actual final-signal and completed-trade evidence becomes available.


## Phase 5 dependence-aware robustness checks

`open_price_robustness.py` reads the Phase 4 detail CSV and reports the
same symbol/direction/alignment/horizon cohorts in two samples:

- `all_events`: every event, retaining the original overlapping-window risk.
- `non_overlapping`: chronological greedy selection, retaining at most one
  event per symbol until the prior event's forward horizon has elapsed. This
  is a sensitivity sample, not a new strategy rule.

For each cohort it reports event count, UTC-day cluster count, mean/median
direction-adjusted return, positive-return percentage, mean MFE/MAE, and a
95% percentile interval for the mean from a UTC-calendar-day block bootstrap.
For each reported cohort, resampling is limited to that cohort's observed
UTC days; each sampled day contributes all of that cohort's events on that day.
This preserves within-cohort daily clustering without adding artificial empty
days. Because results are stratified by symbol, these intervals do not model
cross-symbol dependence; interpret them alongside the pooled descriptive results.
The bootstrap seed and repetition count are recorded in the output for
reproducibility. The default is 2,000 resamples and seed 20261223.

Example:

```powershell
python .\\open_price_robustness.py `
  --detail .\\open_price_event_study.csv `
  --output .\\open_price_robustness.csv `
  --bootstrap-samples 2000 `
  --seed 20261223
```

Interpretation constraints:

- A confidence interval spanning zero is not evidence of a directional edge.
- A confidence interval excluding zero is still exploratory when derived from
  this same short historical period and many tested cohorts; it is not a
  confirmation or permission to tune the score.
- Non-overlapping selection reduces overlap within each symbol/horizon but
  does not remove serial dependence, cross-symbol economic dependence, regime
  selection, or all forms of multiple testing.
- UTC-day block bootstrap intervals depend on the limited number of calendar
  days available. They are descriptive uncertainty estimates, not a guarantee
  of out-of-sample coverage.
- The next validation gate is a pre-registered, untouched later period with
  the same definitions, horizons, cohort labels, bootstrap settings and
  broker feed. Do not alter weights, thresholds or execution rules using the
  evaluation period.

## Phase 6 interim OOS collection progress monitor

Use `open_price_oos_progress.py` during the frozen collection period to check
audit-log completeness, pre-FVG event counts, M5 timestamp coverage and
forward-window availability without reading OHLC values or event outcomes.
It is intentionally separate from the final coverage gate: incomplete
12/24-bar windows are expected for recent events while collection is ongoing.
The report always sets `evaluator_authorized=false`.

The progress monitor checks `len(frame.index)`, not `DataFrame.empty`,
because timestamp-only frames have no columns and Pandas reports them as empty
even when their DatetimeIndex contains all required rows.

Example:

```powershell
python .\\open_price_oos_progress.py `
  --audit-log .\\new_audit_part1.log `
  --audit-log .\\new_audit_part2.log `
  --audit-log .\\new_audit_part3.log `
  --data EURUSD:M5=.\\EURUSD_M5.csv `
  --data XAUUSD:M5=.\\XAUUSD_M5.csv `
  --data BTCUSD:M5=.\\BTCUSD_M5.csv `
  --broker-gmt-offset 0 `
  --json-output .\\open_price_oos_progress.json
```

The report labels the collection as `COLLECTING` until the frozen window
expires. After expiry it can report `READY_FOR_FINAL_GATES` only when audit
snapshots, event confirmation bars, 12/24-bar windows and all three M5 data
tails are complete. This status is not evaluator authorization: generate the
full nine-file OHLC manifest, raw/derived parity report, final coverage report,
integrity report and fail-closed preflight separately. Preserve every
versioned report and input hash; do not use progress reports as substitutes
for final evidence.

## Phase 6 preregistered out-of-sample evaluation

The frozen protocol is in
[`OPEN_PRICE_OOS_PREREGISTRATION.md`](OPEN_PRICE_OOS_PREREGISTRATION.md),
with a machine-readable companion at
[`OPEN_PRICE_OOS_PREREGISTRATION.json`](OPEN_PRICE_OOS_PREREGISTRATION.json).
It fixes the evaluation window (2026-12-20 through 2027-03-19 UTC), primary
12-bar ALIGNED-versus-OPPOSED contrast, per-symbol non-overlapping selection,
equal symbol weighting, global UTC-day cluster bootstrap, minimum evidence
requirements and interpretation rule. The development sample is not pooled
into the evaluation. Do not run or inspect evaluation outcomes before the
frozen build and protocol are confirmed. A positive event-study result remains
non-trade evidence and requires independent replication plus completed-trade
validation.


### Phase 6 preregistered evaluator implementation

`open_price_oos_evaluation.py` implements the frozen primary endpoint from
the preregistration. It accepts the Phase 4 detail CSV, filters strictly to the
2026-12-20 through 2027-03-19 UTC window and 12-bar horizon, applies the
horizon-specific greedy non-overlap separately by symbol, and computes the
three symbol-level ALIGNED-minus-OPPOSED means with equal symbol weighting.
Its bootstrap resamples global UTC event days and retains all symbols and both
labels on each sampled day. The seed and 5,000-replicate default are frozen in
the protocol.

The evaluator requires both `--preflight` and `--provenance`. It verifies the detail CSV's SHA-256, checks that the event-study provenance uses the exact audit logs and M5 data bound by the successful preflight, and refuses to run unless every preflight check passed. It writes a JSON result and a per-symbol/label count CSV. The result embeds SHA-256 hashes for the manifest, preflight report, event-study provenance, detail CSV, counts CSV, audit logs and M5 inputs. It
classifies the result as `INSUFFICIENT DATA` when the preregistered minimum
counts or the 95% valid-bootstrap-replicate requirement are not met; otherwise
it applies the exact +0.10 ATR, positive lower confidence bound and two-of-three
positive-symbol rule. The evaluator does not infer incomplete-window events
that are absent from the Phase 4 detail file, so retain the original audit logs
and OHLC exports and reconcile event coverage before treating the exclusion
count as complete.

**Do not run this evaluator until the entire frozen window is complete, the
OHLC tail is available, and raw/derived parity has passed.** Implementation and
synthetic tests do not authorize early inspection of evaluation outcomes.

Example (execute only after the gate above):

```powershell
python .\\open_price_oos_evaluation.py `
  --preflight .\\open_price_oos_preflight.json `
  --provenance .\\open_price_event_study_provenance.json `
  --detail .\\open_price_event_study.csv `
  --json-output .\\open_price_oos_result.json `
  --counts-output .\\open_price_oos_counts.csv `
  --bootstrap-samples 5000 `
  --seed 20261223
```


### Post-evaluation result verification

After the evaluator has completed, independently verify the published result
and count CSV with `open_price_oos_result_verify.py`. This tool rechecks the
preflight and all manifest files, verifies every evidence-chain hash, reruns
the frozen 5,000-sample/seed-20261223 evaluation from the detail CSV, and
compares the recomputed result and cohort counts with the published artifacts.
It reads outcomes and therefore must only be run after the untouched evaluation
window has completed and the evaluator has been legitimately unblocked.

```powershell
python .\open_price_oos_result_verify.py `
  --result .\open_price_oos_result.json `
  --preflight .\open_price_oos_preflight.json `
  --provenance .\open_price_event_study_provenance.json `
  --detail .\open_price_event_study.csv `
  --counts .\open_price_oos_counts.csv `
  --json-output .\open_price_oos_result_verification.json
```

### Phase 6 evidence-custody manifest

Before the untouched evaluation run, create
`open_price_oos_evidence_manifest.json` with
`open_price_oos_manifest.py`. The utility records SHA-256 hashes and byte
sizes for the EA source and compiled `.ex5` binary, the MetaEditor compile
report proving zero errors and zero warnings, the eleven frozen Python
evidence-pipeline modules, and the preregistration JSON, broker symbol-specification export, all nine
EURUSD/XAUUSD/BTCUSD M5/D1/W1 OHLC files, and each split tester audit log.
It also records the EA/Python commit IDs, tester/broker metadata, and the
Python/pandas/numpy/timezone runtime environment.

Example PowerShell invocation (replace paths and metadata with the exact
artifacts from the frozen run):

```powershell
python .\open_price_oos_manifest.py `
  --ea-source ".\CISD_Master_EA.mq5" `
  --ea-binary ".\CISD_Master_EA.ex5" `
  --compile-report ".\MetaEditor_compile_report.txt" `
  --source "open_price_engine.py=.\open_price_engine.py" `
  --source "open_price_parity.py=.\open_price_parity.py" `
  --source "open_price_event_study.py=.\open_price_event_study.py" `
  --source "open_price_oos_evaluation.py=.\open_price_oos_evaluation.py" `
  --source "open_price_oos_coverage.py=.\open_price_oos_coverage.py" `
  --source "open_price_oos_manifest.py=.\open_price_oos_manifest.py" `
  --source "open_price_oos_verify.py=.\open_price_oos_verify.py" `
  --source "open_price_oos_preflight.py=.\open_price_oos_preflight.py" `
  --source "open_price_oos_result_verify.py=.\open_price_oos_result_verify.py" `
  --source "open_price_oos_ledger.py=.\open_price_oos_ledger.py" `
  --source "open_price_oos_collect.py=.\open_price_oos_collect.py" `
  --audit-log ".\new_audit_part1.log" `
  --audit-log ".\new_audit_part2.log" `
  --audit-log ".\new_audit_part3.log" `
  --data "EURUSD:M5=.\EURUSD_M5.csv" `
  --data "EURUSD:D1=.\EURUSD_D1.csv" `
  --data "EURUSD:W1=.\EURUSD_W1.csv" `
  --data "XAUUSD:M5=.\XAUUSD_M5.csv" `
  --data "XAUUSD:D1=.\XAUUSD_D1.csv" `
  --data "XAUUSD:W1=.\XAUUSD_W1.csv" `
  --data "BTCUSD:M5=.\BTCUSD_M5.csv" `
  --data "BTCUSD:D1=.\BTCUSD_D1.csv" `
  --data "BTCUSD:W1=.\BTCUSD_W1.csv" `
  --symbol-specs ".\broker_symbol_specs.json" `
  --ea-commit "<frozen-ea-commit>" `
  --python-commit "<frozen-python-commit>" `
  --tester-build "<exact-mt5-build>" `
  --broker "<broker-name>" `
  --account-server "<demo-server-name>" `
  --tester-period "2026-12-20T00:00:00Z/2027-03-19T23:59:59Z" `
  --test-model "Every tick based on real ticks" `
  --output ".\open_price_oos_evidence_manifest.json"
```

The manifest builder requires the complete 3-symbol × 3-timeframe data matrix,
at least three distinct split audit logs, and all eleven named Python pipeline modules (including the append-only collection ledger and independent result verifier),
the EA source, compiled `.ex5` binary, zero-warning MetaEditor compile report, symbol specifications and non-empty run metadata. It records the Python implementation, pandas/numpy versions and timezone search paths automatically. It hashes
raw file bytes and does not inspect OHLC values, parse shadow outcomes, run
parity, or invoke the OOS evaluator. Preserve the manifest alongside the
original evidence files; do not regenerate it after changing any input.
A changed hash means the evidence set is different and must be reconciled
before evaluation.

This is an integrity/custody record, not proof that the tester run is valid
or that parity has passed. Complete the frozen period, confirm data coverage
through 2027-03-20 02:00 UTC, verify complete audit records and raw/derived
parity, and only then consider running the preregistered evaluator.


### Phase 6 evidence-manifest verification

After creating the evidence manifest, verify it before the OOS gate:

```powershell
python .\\open_price_oos_verify.py `
  --manifest .\\open_price_oos_evidence_manifest.json `
  --json-output .\\open_price_oos_integrity.json
```

The verifier re-hashes every recorded file as raw bytes and checks file size,
SHA-256, the exact nine-file OHLC matrix, the eight required Python source
records and the presence of at least three split audit logs. It exits non-zero
if any file is missing, unreadable, changed, or if the manifest structure is
incomplete. Run it from the same machine and evidence paths used to create the
manifest; the manifest intentionally records resolved absolute paths.

A successful integrity check proves only that the files currently present
match the manifest. It does not prove the tester run's correctness, data
coverage, event completeness, raw/derived parity, or predictive value. Those
remain separate gates. If a file changes, do not silently regenerate the
manifest; investigate and reconcile the evidence set under the frozen
protocol.


### Phase 6 raw-event coverage reconciliation

Before generating Phase 4 detail rows or running the frozen primary evaluator,
run `open_price_oos_coverage.py` against the complete split audit logs and the
same three broker M5 exports. This structural check counts every direction-
specific pre-FVG shadow event in complete audit snapshots, verifies that its
confirmation candle exists in the M5 index, and records whether 12 subsequent
M5 bars are available. It explicitly counts complete and incomplete forward
windows and reports unresolved events separately.

Example:

```powershell
python .\\open_price_oos_coverage.py `
  --audit-log .\\new_audit_part1.log `
  --audit-log .\\new_audit_part2.log `
  --audit-log .\\new_audit_part3.log `
  --data "EURUSD:M5=.\\EURUSD_M5.csv" `
  --data "XAUUSD:M5=.\\XAUUSD_M5.csv" `
  --data "BTCUSD:M5=.\\BTCUSD_M5.csv" `
  --json-output .\\open_price_oos_coverage.json
```

The tool uses timestamps and row availability only; it does not read OHLC
prices, calculate forward returns, or inspect event outcomes. Its JSON report
includes SHA-256 hashes for every audit-log part and each M5 CSV so the final
preflight can bind coverage to the exact evidence bundle. A non-zero exit
code means at least one event could not be reconciled to its confirmation bar.
Resolve missing history or timestamp issues before proceeding. Preserve the
coverage report beside the manifest and parity reports. The Phase 6 evaluator
must not be run until raw/derived parity passes and the coverage report
accounts for all raw pre-FVG shadow events.


### Phase 6 fail-closed evaluation preflight

Run `open_price_oos_preflight.py` only after the evidence bundle exists. It
requires the evidence manifest, its successful integrity verification report, the raw-event coverage report, the raw/derived parity summary, and the append-only collection ledger JSONL. It verifies the frozen window and source labels, pinned EA/Python
revisions, tester metadata, integrity status, exact nine-file OHLC matrix,
parity counts with zero mismatches, complete audit snapshots, zero unresolved
events, and zero incomplete 12-bar primary and 24-bar maximum-horizon windows. Every OOS audit snapshot—not only snapshots containing a CISD shadow event—must map to its exact M5 confirmation candle. Reverse reconciliation distinguishes internal missing snapshots from M5 bars before the first or after the last tester snapshot. Out-of-span bars are reported separately (not as internal missing rows), but the final coverage gate still fails until the audit span covers the full exported M5 evaluation range.

The parity summary separates raw-reference and derived-context comparisons,
reports both categories for each of the three symbols, and includes SHA-256
hashes for all audit logs and nine OHLC files. The coverage
report includes hashes for all audit logs and three M5 files. The preflight
reads only manifest/report metadata and the timestamp column of the three M5
CSVs. It checks that the evaluation window has elapsed and each M5 export
reaches at least 2027-03-20 02:00 UTC. It does not read OHLC prices, event-study
outcomes, or invoke the evaluator. The successful report carries the manifest SHA-256, exact input-hash bindings, and the collection-ledger path/hash/entry count. The ledger must have a valid chain, no readiness blockers, a final `READY_FOR_FINAL_GATES` snapshot generated after the evaluation window, and exact matches to the final audit-log hashes, M5 hashes and M5 tails. The evaluator re-verifies the ledger and its binding before loading any outcome values. It exits non-zero unless every gate passes.

Example (the parity summary can be captured from the parity command's JSON
stdout):

```powershell
python .\\open_price_oos_preflight.py `
  --manifest .\\open_price_oos_evidence_manifest.json `
  --integrity .\\open_price_oos_integrity.json `
  --coverage .\\open_price_oos_coverage.json `
  --parity .\\open_price_parity_summary.json `
  --ledger .\\open_price_oos_collection_ledger.jsonl `
  --output .\\open_price_oos_preflight.json
```

Before running the preflight, produce the parity and coverage JSON reports
from the same three audit-log parts and the exact OHLC files in the manifest.
The parity invocation must include all nine symbol/timeframe CSVs:

```powershell
python .\\open_price_parity.py `
  --audit-log .\\new_audit_part1.log `
  --audit-log .\\new_audit_part2.log `
  --audit-log .\\new_audit_part3.log `
  --data "EURUSD:M5=.\\EURUSD_M5.csv" `
  --data "EURUSD:D1=.\\EURUSD_D1.csv" `
  --data "EURUSD:W1=.\\EURUSD_W1.csv" `
  --data "XAUUSD:M5=.\\XAUUSD_M5.csv" `
  --data "XAUUSD:D1=.\\XAUUSD_D1.csv" `
  --data "XAUUSD:W1=.\\XAUUSD_W1.csv" `
  --data "BTCUSD:M5=.\\BTCUSD_M5.csv" `
  --data "BTCUSD:D1=.\\BTCUSD_D1.csv" `
  --data "BTCUSD:W1=.\\BTCUSD_W1.csv" `
  --price-tolerance 1e-8 `
  --derived-tolerance 1e-6 `
  --output .\\open_price_parity.csv `
  --summary-json-output .\\open_price_parity_summary.json
```

Then run the M5-only coverage reconciliation for EURUSD, XAUUSD and BTCUSD.
Use the resulting JSON reports in the preflight command above; do not substitute
reports from another tester run or another OHLC export.

Only a `preflight_pass: true` result permits running the frozen evaluator.
A pass is a procedural evidence gate, not a strategy approval, trading filter,
deployment authorization, or live-trading authorization.


## Phase 6 — append-only collection ledger

Preserve each outcome-blind progress snapshot in an append-only JSONL hash
chain. Each entry records the report timestamp, input SHA-256 hashes, audit
range, per-symbol M5 tails, pre-FVG event counts, coverage counts and blockers.
The ledger rejects non-monotonic collection timestamps and M5-tail regressions,
and detects accidental edits, deletion, reordering or insertion in prior
entries. It does not read OHLC prices, forward returns or event-study results.

### One-command collection cycle

Use the collection runner to parse the three split audit records, load only
M5 timestamp columns, hash all raw inputs, write the progress report atomically,
and append/verify the ledger in one operation. This replaces the separate
manual progress-report and ledger-append commands during routine collection.

```powershell
python .\\open_price_oos_collect.py `
  --audit-log .\\oos_raw_part1.log `
  --audit-log .\\oos_raw_part2.log `
  --audit-log .\\oos_raw_part3.log `
  --data "EURUSD:M5=.\\oos_EURUSD_M5.csv" `
  --data "XAUUSD:M5=.\\oos_XAUUSD_M5.csv" `
  --data "BTCUSD:M5=.\\oos_BTCUSD_M5.csv" `
  --progress-report .\\open_price_oos_progress.json `
  --ledger .\\open_price_oos_collection_ledger.jsonl
```

The collection command accepts one combined tester log or multiple distinct log parts; repeat `--audit-log` for each part. The final evidence manifest remains stricter and requires at least three distinct split audit-log artifacts for the frozen evaluation bundle.

Run it after each new tester-log and M5 export snapshot. Re-running against
identical raw input hashes and unchanged collection state is a true no-op:
the existing progress report is preserved byte-for-byte and no duplicate
ledger entry is appended, even if the requested collection timestamp is
unchanged. A status/readiness transition is recorded as a new ledger entry
even when the raw files have not changed. Changed logs or M5 exports also
produce a new ledger entry, subject to monotonic timestamp and M5-tail checks.

The runner hashes inputs before and after parsing and rejects a cycle if any
source file changes mid-run. It atomically publishes the progress report, then
appends and verifies the ledger. If the append reports a failure, the runner
restores the last known-good report. If the process is interrupted between
publication and append, rerunning the same collection cycle safely completes
the ledger append; the final evidence preflight binds the latest ledger entry
to the exact audit-log and M5 hashes in the frozen evidence manifest. The
runner never parses OHLC prices or forward outcomes and always reports
`evaluator_authorized: false`. A collection status of
`READY_FOR_FINAL_GATES` is not a substitute for final manifest, parity,
coverage, integrity and preflight verification.

Manual alternative: if the progress report was generated separately, append it with:

```powershell
python .\\open_price_oos_ledger.py \\
  --progress-report .\\open_price_oos_progress.json \\
  --ledger .\\open_price_oos_collection_ledger.jsonl
```

Verify the chain without appending:

```powershell
python .\\open_price_oos_ledger.py --verify-only --ledger .\\open_price_oos_collection_ledger.jsonl
```

Every historical entry is checked against the frozen Phase 6 window,
the exact metadata-only schema, all three M5 hashes and tails, unique audit-log
hashes, monotonic collection time, and outcome-blind flags. Unknown fields are
rejected so forward-return or event-study outcome fields cannot be smuggled
into the ledger. This is a tamper-evident hash chain, not a digital signature.
Keep copies with the raw audit logs and OHLC exports. It never authorizes the evaluator.


## Final custody-chain hardening (2026-12-23)

The Phase 6 custody verifier now validates the manifest structure before opening
any referenced evidence file. It requires the exact frozen Python source set,
the complete 3-symbol × 3-timeframe OHLC matrix, full commit identifiers, the
frozen UTC window and tester model, the outcome-blind integrity policy, unique
absolute evidence paths, well-formed SHA-256/size records, and distinct audit
log content hashes. A self-consistent but structurally altered manifest is
rejected rather than treated as a valid bundle.

The outcome-blind collection ledger additionally enforces forward-only
collection progress: audit snapshot totals, complete snapshot totals, calendar
progress, per-symbol/direction event counts, M5 row counts and timestamps,
M5 tail-completeness state, and cumulative coverage counters cannot regress.
Missing, unresolved and incomplete counters are allowed to fall as collection
repairs gaps. The ledger remains hash-chained and explicitly records that no
outcomes were read and no evaluator was authorized.

These checks strengthen evidence custody only. They do not read market outcome
values, execute parity or evaluation, alter strategy logic, or authorize
deployment. The frozen OOS window and final preflight remain mandatory.


## Three-batch evidence-chain hardening (2026-12-23)

### Batch 1 — Collection ledger reconciliation
The outcome-blind ledger now validates arithmetic relationships when the
corresponding coverage counters are present: matched plus missing M5 audit
snapshots must equal expected snapshots; confirmed plus unresolved audit
snapshots must equal in-window audit snapshots; and complete plus incomplete
12-/24-bar windows must equal events with confirmation bars. It also rejects
12-bar complete-window totals greater than 24-bar totals. Minimal legacy
fixtures without the related totals remain parseable, while final preflight
requires the complete final snapshot fields.

### Batch 2 — Independent preflight cross-check
Final preflight now cross-checks the latest hash-chained ledger entry against
the independently supplied coverage report. Audit snapshot seen/complete/
incomplete totals and all four complete/incomplete 12-/24-bar window counters
must agree exactly. A valid ledger from a different collection snapshot is
therefore not accepted merely because its audit/M5 input hashes match.

### Batch 3 — Result verifier input isolation
The post-evaluation result verifier now rejects aliased input paths before
reading evidence, including aliases that resolve to the same canonical path.
Evidence hashing is streamed in bounded chunks rather than loading entire
artifacts into memory. This verifier remains strictly post-evaluation and
must only be used after the frozen window and all preflight gates have passed.

These are evidence-integrity controls only. They do not inspect outcomes during
collection, run the evaluator, alter strategy/risk rules, or authorize live
deployment.

### Evaluator regression repair and next three hardening batches (2026-12-23)

The evaluator now includes the frozen tester metadata predicate in its final
evidence decision. Previously, the metadata was parsed and evaluated but its
boolean result was not included in the final conjunction. The evaluator now
fails closed if tester period/model/build, broker/server, pinned commit IDs or
the frozen protocol timestamps do not match.

The evaluator regression fixture was reconciled with the independent coverage
fixture: its ledger snapshot now carries the same audit snapshot totals and
complete/incomplete 12-/24-bar window counts. This repairs the test contract;
it does not relax the production cross-check.

Three additional engineering batches were completed:

1. **Evaluator path isolation:** preflight, provenance and detail paths are
   canonicalized and required to be distinct before any of those inputs are
   opened.
2. **Provenance custody validation:** the evaluator requires at least three
   distinct audit-log content hashes, valid SHA-256 values for every supplied
   audit/OHLC input, all three frozen M5 hashes, and positive equal seen and
   complete audit-snapshot counts.
3. **Regression coverage:** tests now cover path aliasing, duplicate audit-log
   content hashes and malformed OHLC hashes in event-study provenance.

These changes remain evidence-boundary controls. They do not read OOS outcome
values during collection, invoke the evaluator, change trading/risk logic, or
authorize deployment.

### Final ledger snapshot binding hardening (2026-12-23)

The final preflight now requires the collection ledger to agree with the
independent coverage report on audit snapshots seen, complete and incomplete,
and on complete/incomplete 12- and 24-bar windows plus events with confirmation
bars. The evaluator repeats those cross-checks at its own boundary rather than
relying only on a previously generated preflight summary or a matching ledger
file hash. This catches a hash-valid but semantically different collection
snapshot. Regression fixtures use the same audit and coverage totals across
both independent evidence paths.
