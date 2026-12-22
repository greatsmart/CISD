"""Research-pipeline integration tests for shared portfolio reporting."""

import json

import pandas as pd
import pytest

import quant_research
from quant_research import Config, run_research


TZ = "Africa/Lagos"


def _bars():
    index = pd.DatetimeIndex([
        pd.Timestamp("2026-01-05 09:05", tz=TZ),
        pd.Timestamp("2026-01-05 09:10", tz=TZ),
    ])
    return pd.DataFrame(
        {
            "open": [1.1000, 1.1010],
            "high": [1.1002, 1.1021],
            "low": [1.0999, 1.1010],
            "close": [1.1001, 1.1018],
            "volume": [100, 100],
            "spread": [0.0, 0.0],
        },
        index=index,
    )


def test_run_research_uses_shared_portfolio_and_writes_equity_curve(tmp_path, monkeypatch):
    signal = pd.Timestamp("2026-01-05 09:00", tz=TZ)
    setup = pd.DataFrame([{
        "time": signal,
        "symbol": "EURUSD",
        "direction": 1,
        "entry": 1.1000,
        "sl": 1.0990,
        "tp": 1.1020,
        "rr": 2.0,
        # This monkeypatched setup bypasses detect_setups; declare fixture costs.
        "spread_price": 0.0,
    }])

    monkeypatch.setattr(
        quant_research,
        "detect_setups",
        lambda symbol, execution, h1, h4, d1, cfg: setup.copy(),
    )
    execution = _bars()
    empty_context = pd.DataFrame()
    data = {
        "EURUSD": {
            "M5": execution,
            "H1": empty_context,
            "H4": empty_context,
            "D1": empty_context,
        }
    }

    audit = run_research(data, Config(starting_equity=100_000.0), tmp_path)

    summary = audit["summary"]
    assert summary["portfolio_equity_curve_status"] == "COMPUTED_SHARED_CHRONOLOGICAL_SIMULATION"
    assert summary["filled_trades"] == 1
    assert summary["ending_balance_fixed_risk"] == pytest.approx(103_000.0)
    assert summary["max_drawdown_pct"] == pytest.approx(0.0)
    assert (tmp_path / "portfolio_equity_curve.csv").exists()
    assert (tmp_path / "EURUSD_setups_and_fills.csv").exists()
    assert (tmp_path / "all_setups_and_fills.csv").exists()

    curve = pd.read_csv(tmp_path / "portfolio_equity_curve.csv")
    assert curve["equity"].iloc[-1] == pytest.approx(103_000.0)
    saved_audit = json.loads((tmp_path / "research_audit.json").read_text(encoding="utf-8"))
    assert saved_audit["summary"]["ending_balance_fixed_risk"] == pytest.approx(103_000.0)
