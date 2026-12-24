# CISD Demo Operational Validation, Emergency Stop & Incident Procedure

- **Account:** Deriv-Demo (`Deriv.com Limited`) — Demo-only verified
- **Permitted Symbols:** `EURUSD`, `XAUUSD`, `BTCUSD`
- **EA Binary:** `CISD_Master_EA.ex5` (SHA-256: `53c305589ecea25c5aa29aec04ffa67dbddfd2ecc1f04ececb7a492095ca38ba`)
- **MagicNumber:** `20261220`

## Emergency Stop Procedure (Section 8.6)
1. **Authorized Operator:** Repository owner / designated test operator.
2. **Immediate Halt:** Toggle **Algo Trading** OFF (Red) in the MT5 main toolbar to block all new EA order submissions immediately.
3. **Detach EA:** Right-click active chart -> **Expert List** -> select `CISD_Master_EA` -> click **Remove** (`OnDeinit` logs `CISD_DIAG_DEINIT` and kills the event timer).
4. **Pending Orders & Open Positions:** Disabling Algo Trading does **not** automatically cancel existing pending orders or close open positions. The operator must manually delete any `MagicNumber=20261220` pending orders in the **Trade** tab and close or manage open positions per the test protocol.
5. **Safe Restart:** Verify flat/known account state, confirm `GlobalVariable` circuit-breaker baselines, re-attach `CISD_Master_EA` with frozen `.set` inputs, and re-enable Algo Trading only after root cause is documented.

## Incident Response Procedure (Section 8.7)
If any anomaly occurs (unexpected/duplicate order, wrong volume, missing SL, repeated broker rejection, breaker failure, disconnect, stale data, or crash loop):
1. Execute the **Emergency Stop Procedure** above immediately.
2. Preserve `MQL5\Logs\YYYYMMDD.log`, `Logs\YYYYMMDD.log`, terminal screenshots, and account Trade/History tabs without overwriting.
3. Log the incident timestamp (UTC), retcode/error, and account state before investigating or restarting.
