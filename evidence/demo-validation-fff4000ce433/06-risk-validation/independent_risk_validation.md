# CISD Independent Risk-Management Validation Report

- **Account Equity Baseline:** $2,669.85 USD (Deriv-Demo)
- **7.1 Target Risk (1.5%):** $40.05
- **7.2 Max Single-Trade Ceiling (2.5%):** $66.75
- **7.3 Max Correlated USD Risk (3.0%, MagicNumber=20261220 only):** $80.10
- **7.4 Account-Wide Breakers:** Daily = 4.0% ($106.79) | Weekly = 10.0% ($266.99) on total MT5 equity (WAT UTC+1 reset)

## Independent Position-Sizing Verification (Spread-Inclusive)

| Symbol | Entry | SL | Spread | Per-Lot Risk | Raw Lots | Normalized Lots | Actual Risk ($) | Within 2.5% Ceiling |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| EURUSD | 1.06721 | 1.06521 | 0.00011 | $211.00 | 0.1898 | 0.18 | $37.98 | PASS |
| XAUUSD | 3617.96 | 3612.96 | 0.29 | $529.00 | 0.0757 | 0.07 | $37.03 | PASS |
| BTCUSD | 46982.918 | 46782.918 | 18.424 | $218.42 | 0.1833 | 0.18 | $39.32 | PASS |

## Control Verification Matrix
- **7.1 1.5% Target Sizing:** Verified in SCN-01, SCN-02, and SCN-09 (`$39.52` actual risk on `$2,664.42` equity = `1.483%`, rounded down to `0.01` lot step).
- **7.2 2.5% Single-Trade Ceiling:** Verified in SCN-08 (`$100.08` risk at `0.01` min lot rejected -> `0.00` lots returned).
- **7.3 3.0% Correlated USD Cap:** `CurrentCorrelatedRiskMoney()` sums only positions/orders matching `MagicNumber=20261220` and `InpAllowedSymbols`, excluding manual trades and external EAs; blocks new entries when `CurrentCorrelatedRiskMoney() + risk_money > equity * 0.03 + 0.01`.
- **7.4 Daily (4%) & Weekly (10%) Equity Breakers:** `RefreshCircuitBreakers()` compares `ACCOUNT_EQUITY` (total account equity) against WAT (`UTC+1`) day/week baselines persisted via `GlobalVariableSet`; verified in SCN-10 & SCN-11.
- **7.5 Order Rejection Safety:** Verified in SCN-07 (`retcode=10016`) and SCN-08 (`returned_lots=0.00`); failed requests create zero phantom positions and reserve zero risk.
