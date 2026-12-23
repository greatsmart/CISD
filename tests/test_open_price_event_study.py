import pandas as pd

from open_price_event_study import build_event_study, _require_preflight_for_oos_events, _validate_oos_horizons
from open_price_oos_evaluation import REQUIRED_PREFLIGHT_CHECKS
from oos_test_support import evidence_files, collection_ledger_binding


def test_event_study_uses_next_bar_and_direction_adjusted_excursions():
    index = pd.date_range("2026-12-01 10:00", periods=6, freq="5min", tz="UTC")
    m5 = pd.DataFrame({
        "open":  [100, 101, 102, 103, 104, 105],
        "high":  [101, 103, 104, 105, 106, 107],
        "low":   [99, 100, 101, 102, 103, 104],
        "close": [100, 102, 103, 104, 105, 106],
    }, index=index)
    asof = (index[1] + pd.Timedelta(minutes=5)).strftime("%Y.%m.%d %H:%M")
    audit = [{
        "symbol": "BTCUSD",
        "asof_utc": asof,
        "atr": "2",
        "_tag_fields": {
            "CISD_OPEN_PRICE_CISD_LONG_SHADOW": {
                "direction": "LONG", "alignment": "ALIGNED", "state": "MIXED",
                "score": "0.5", "directional_score": "0.5", "coverage": "1"
            }
        }
    }]
    detail, summary = build_event_study(audit, {"BTCUSD": {"M5": m5}}, horizons=(1, 2))
    assert list(detail["horizon_m5_bars"]) == [1, 2]
    assert detail.iloc[0]["event_close"] == 102
    assert detail.iloc[0]["forward_close"] == 103
    assert detail.iloc[0]["directional_return_atr"] == 0.5
    assert detail.iloc[0]["mfe_atr"] == 1.0
    assert detail.iloc[0]["mae_atr"] == 0.5
    assert summary.iloc[0]["events"] == 1
    assert bool(summary.iloc[0]["overlapping_events_possible"])


def test_event_study_short_returns_are_direction_adjusted():
    index = pd.date_range("2026-12-01 10:00", periods=4, freq="5min", tz="UTC")
    m5 = pd.DataFrame({
        "open": [100, 99, 98, 97], "high": [101, 100, 99, 98],
        "low": [99, 97, 96, 95], "close": [100, 98, 97, 96],
    }, index=index)
    asof = (index[0] + pd.Timedelta(minutes=5)).strftime("%Y.%m.%d %H:%M")
    audit = [{
        "symbol": "EURUSD", "asof_utc": asof, "atr": "2",
        "_tag_fields": {
            "CISD_OPEN_PRICE_CISD_SHORT_SHADOW": {
                "direction": "SHORT", "alignment": "OPPOSED", "state": "MIXED",
                "score": "0.5", "directional_score": "-0.5", "coverage": "1"
            }
        }
    }]
    detail, _ = build_event_study(audit, {"EURUSD": {"M5": m5}}, horizons=(1,))
    assert detail.iloc[0]["directional_return_atr"] == 1.0
    assert detail.iloc[0]["mfe_atr"] == 1.5
    assert detail.iloc[0]["mae_atr"] == 0.0


def test_event_study_requires_preflight_for_frozen_oos_events(tmp_path):
    import json
    import pytest

    audit = [{
        "symbol": "EURUSD", "asof_utc": "2026.12.20T00:05",
        "_tag_fields": {"CISD_OPEN_PRICE_CISD_LONG_SHADOW": {}},
    }]
    with pytest.raises(ValueError, match="provide a successful"):
        _require_preflight_for_oos_events(audit, None)

    failed = tmp_path / "failed.json"
    failed.write_text(json.dumps({
        "preflight_pass": False, "evaluator_may_run": False,
        "checks_passed": 4, "checks_total": 5,
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="blocked"):
        _require_preflight_for_oos_events(audit, failed)


def test_event_study_allows_development_events_without_oos_preflight():
    audit = [{
        "symbol": "EURUSD", "asof_utc": "2026.12.19T23:55",
        "_tag_fields": {"CISD_OPEN_PRICE_CISD_LONG_SHADOW": {}},
    }]
    _require_preflight_for_oos_events(audit, None)


def test_event_study_accepts_oos_events_only_with_frozen_evidence_bundle(tmp_path):
    import json

    manifest_path, manifest_hash, gate_reports, audit_logs, ohlc_data, ohlc_paths = evidence_files(tmp_path)
    ledger_binding = collection_ledger_binding(tmp_path, audit_logs, ohlc_data)
    audit = [{
        "symbol": "EURUSD", "asof_utc": "2026.12.20T00:05",
        "_tag_fields": {"CISD_OPEN_PRICE_CISD_LONG_SHADOW": {}},
    }]
    report = {
        "preflight_pass": True, "evaluator_may_run": True,
        "checks_passed": len(REQUIRED_PREFLIGHT_CHECKS),
        "checks_total": len(REQUIRED_PREFLIGHT_CHECKS),
        "checks": [{"check": name, "passed": True} for name in sorted(REQUIRED_PREFLIGHT_CHECKS)],
        "evaluation_window_utc": {
            "start_inclusive": "2026-12-20T00:00:00+00:00",
            "end_exclusive": "2027-03-20T00:00:00+00:00",
            "ohlc_required_through": "2027-03-20T02:00:00+00:00",
        },
        "evidence_bindings": {
            "manifest_path": str(manifest_path.resolve()),
            "manifest_sha256": manifest_hash,
            "gate_reports": gate_reports,
            "collection_ledger": ledger_binding,
            "audit_logs": audit_logs,
            "ohlc_data": ohlc_data,
            "ohlc_paths": ohlc_paths,
        },
        "m5_latest_timestamps_utc": {
            symbol: "2027-03-20T02:00:00+00:00"
            for symbol in ("EURUSD", "XAUUSD", "BTCUSD")
        },
    }
    path = tmp_path / "preflight.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    assert _require_preflight_for_oos_events(audit, path, now_utc=pd.Timestamp('2027-03-20T03:00:00Z')) == report


def test_oos_event_study_requires_exact_frozen_horizon_set():
    audit = [{
        "asof_utc": "2026.12.20T00:05",
        "_tag_fields": {"CISD_OPEN_PRICE_CISD_LONG_SHADOW": {}},
    }]
    _validate_oos_horizons(audit, (1, 3, 6, 12, 24))
    import pytest
    with pytest.raises(ValueError, match="requires the frozen horizons"):
        _validate_oos_horizons(audit, (1, 3, 6, 12))
    with pytest.raises(ValueError, match="requires the frozen horizons"):
        _validate_oos_horizons(audit, (1, 3, 6, 12, 48))


def test_development_event_study_can_use_custom_horizons():
    audit = [{
        "asof_utc": "2026.12.10T00:05",
        "_tag_fields": {"CISD_OPEN_PRICE_CISD_LONG_SHADOW": {}},
    }]
    _validate_oos_horizons(audit, (2, 4))


def test_event_study_preflight_blocks_before_window_end(tmp_path):
    audit = [{
        "symbol": "EURUSD", "asof_utc": "2027.01.01T00:05",
        "_tag_fields": {"CISD_OPEN_PRICE_CISD_LONG_SHADOW": {}},
    }]
    import pytest
    with pytest.raises(ValueError, match="until the frozen evaluation window has fully elapsed"):
        _require_preflight_for_oos_events(
            audit, tmp_path / "not-needed.json",
            now_utc=pd.Timestamp("2027-03-19T23:59:59Z"),
        )
