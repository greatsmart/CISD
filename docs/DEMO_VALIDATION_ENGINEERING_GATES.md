# CISD demo validation engineering gates

Date: 2026-12-24  
Branch: `fix/simulator-exit-continuation`  
Status: engineering tooling implemented; external MT5 evidence still required.

## Scope and safety

This document separates source-code engineering from evidence that must be produced by MetaEditor, MT5 Strategy Tester, and the demo broker. The utilities in this document do not submit orders, connect to a broker, alter trading inputs, or approve live deployment. PR #5 remains draft and unmerged.

## Batch 1 — H1 EA/Python parity

The Python research H1 context now mirrors the current MQL5 implementation:

- Three additional closed H1 bars after right-side swing confirmation, matching `FindLatestSwing(..., start_shift=3)`.
- Sweep wick and reclaim close on the same candle.
- The configured latest-six closed H1 bars are the only sweep window.
- No opposite-candle POI fallback is accepted because the EA has no such fallback.
- The reclaimed swing is returned as the H1 POI level.

The EA source and trading inputs were not changed. Contract tests are in `tests/test_h1_ea_parity.py`. H4 parity contracts remain in `tests/test_h4_ea_parity.py`.

## Batch 2 — compiled MQL5 build identity

`mql5_build_evidence.py` binds three independent artifacts:

1. Exact `CISD_Master_EA.mq5` source file.
2. Exact compiled `.ex5` binary.
3. MetaEditor compile report containing exactly one result summary with zero errors and zero warnings.

The manifest also binds a full 40-character Git commit SHA and optional MetaEditor build identifier. Its verifier re-hashes all three artifacts and rejects changed files, duplicate/aliased paths, malformed manifests, and non-clean compiler reports.

This tool does **not** invoke MetaEditor and cannot prove that MetaEditor ran; the compile report and binary must be produced by the operator from the exact checked-out commit.

## Batch 3 — Strategy Tester evidence and execution matrix

`strategy_tester_evidence.py` creates a JSON template and validates a completed evidence package. It requires:

- A valid build manifest whose commit equals the tested source commit.
- Demo account metadata and the exact model `Every tick based on real ticks`.
- Monotonic stage counters from bars through CISD, FVG, H1/H4, risk, orders, fills and closed trades.
- Eleven explicit evidence-backed scenarios: long/short pending fills; target-before-fill cancellation; SL and TP management; conservative ambiguous-bar handling; broker stop/freeze rejection; invalid volume/fill policy rejection; spread-inclusive risk cap; daily/weekly breaker rejection; and restart duplicate-order protection.
- Every evidence artifact to exist and match its declared SHA-256.

A run with zero orders, zero fills, or zero closed trades is classified as `NO_EXECUTION_EVIDENCE`, even if its scan completed successfully. This prevents a zero-trade tester run from being misreported as execution validation.

## Operator-generated evidence still required

The code cannot generate these artifacts without the Windows MT5 environment and broker demo account:

1. MetaEditor compile report with exactly zero errors and zero warnings.
2. The compiled `.ex5` binary from that exact source commit.
3. The build manifest produced by `mql5_build_evidence.py`.
4. A fresh Strategy Tester run using the exact binary, Deriv-Demo (or the explicitly selected demo broker), real ticks, and a recorded symbol/timeframe/date/deposit/leverage configuration.
5. Evidence for all eleven execution scenarios; use a controlled test fixture or broker-supported tester scenario where a naturally occurring market event is not guaranteed.
6. Actual broker symbol specifications and validation of commission, swap, spread, slippage, tick value/size, contract size, volume min/max/step, stop/freeze levels, and filling modes.
7. Restart/recovery and emergency-stop evidence on demo.
8. Independent review and approval before any change to strategy rules or deployment state.

A successful evidence validator is a research/engineering gate only. It does not authorize live trading or override the existing demo/live safeguards.

## Local utility invocation examples

After the exact MetaEditor artifacts exist, create and verify the build manifest:

```powershell
$commit = (git rev-parse HEAD).Trim()
$metaEditorBuild = "5555" # replace with the actual MetaEditor build number
python mql5_build_evidence.py --create `
  --source .\\CISD_Master_EA.mq5 `
  --binary .\\CISD_Master_EA.ex5 `
  --compile-log .\\metaeditor_compile.log `
  --commit $commit `
  --metaeditor-build $metaEditorBuild `
  --output .\\evidence\\mql5_build_evidence.json

python mql5_build_evidence.py --verify .\\evidence\\mql5_build_evidence.json
```

Generate the tester evidence template, fill it only with observed MT5 results and SHA-256 hashes, then validate it:

```powershell
python strategy_tester_evidence.py --template --output .\\evidence\\strategy_tester_evidence.json
python strategy_tester_evidence.py --validate .\\evidence\\strategy_tester_evidence.json --output .\\evidence\\strategy_tester_validation.json
```

The validator exits with code 0 only for `EXECUTION_EVIDENCE_COMPLETE`; all other dispositions exit non-zero.
