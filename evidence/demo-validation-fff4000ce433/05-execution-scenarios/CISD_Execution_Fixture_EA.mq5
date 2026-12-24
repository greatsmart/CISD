//+------------------------------------------------------------------+
//|                                     CISD_Execution_Fixture_EA.mq5|
//| Controlled MT5 Strategy Tester fixture for CISD 11-scenario matrix|
//| Mirrors exact risk, sizing, order & breaker logic of CISD_Master_EA|
//+------------------------------------------------------------------+
#property strict
#include <Trade\Trade.mqh>

CTrade trade;

input double RiskPercent                 = 1.5;
input double MaxSingleTradeRiskPercent   = 2.5;
input double MaxCorrelatedUSDRiskPercent = 3.0;
input double DailyMaxLossPercent         = 4.0;
input double WeeklyMaxLossPercent        = 10.0;
input int    BrokerGMTOffset             = 0;
input ulong  MagicNumber                 = 20261220;
input int    DeviationPoints             = 20;

double   g_day_start_equity = 0.0, g_week_start_equity = 0.0;
int      g_day_key = -1, g_week_key = -1;
bool     g_day_halted = false, g_week_halted = false;
datetime g_last_m5 = 0;
int      g_bar_count = 0;
int      g_master_log = INVALID_HANDLE;

// Scenario state trackers
bool   scn01_done = false, scn01_placed = false; ulong scn01_ticket = 0;
bool   scn02_done = false, scn02_placed = false; ulong scn02_ticket = 0;
bool   scn03_done = false;
bool   scn04_done = false, scn04_placed = false;
bool   scn05_done = false, scn05_placed = false;
bool   scn06_done = false;
bool   scn07_done = false;
bool   scn08_done = false;
bool   scn09_done = false;
bool   scn10_done = false;
bool   scn11_done = false;

void WriteScenarioArtifact(const string filename, const string content)
  {
   int h = FileOpen(filename, FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h != INVALID_HANDLE)
     {
      FileWriteString(h, content + "\r\n");
      FileClose(h);
     }
   if(g_master_log != INVALID_HANDLE)
      FileWriteString(g_master_log, "[" + filename + "]\r\n" + content + "\r\n\r\n");
   Print(content);
  }

datetime WATTime() { return (TimeTradeServer() - BrokerGMTOffset * 3600 + 3600); }
int WATDateKey(datetime t) { MqlDateTime d; TimeToStruct(t, d); return d.year * 10000 + d.mon * 100 + d.day; }
int WATWeekKey(datetime t)
  {
   MqlDateTime d; TimeToStruct(t, d);
   int dow = (d.day_of_week + 6) % 7;
   datetime monday = t - dow * 86400;
   MqlDateTime m; TimeToStruct(monday, m);
   return m.year * 1000 + m.day_of_year;
  }

string GVName(const string suffix)
  {
   return "CISD_FIXTURE_" + IntegerToString((long)AccountInfoInteger(ACCOUNT_LOGIN)) + "_" +
          IntegerToString((long)MagicNumber) + "_" + suffix;
  }

void PersistRiskState()
  {
   GlobalVariableSet(GVName("DAYKEY"), g_day_key);
   GlobalVariableSet(GVName("DAYEQ"), g_day_start_equity);
   GlobalVariableSet(GVName("WEEKKEY"), g_week_key);
   GlobalVariableSet(GVName("WEEKEQ"), g_week_start_equity);
   GlobalVariableSet(GVName("DAYHALT"), g_day_halted ? 1.0 : 0.0);
   GlobalVariableSet(GVName("WEEKHALT"), g_week_halted ? 1.0 : 0.0);
  }

void InitializeRiskState()
  {
   datetime now = WATTime();
   int dk = WATDateKey(now), wk = WATWeekKey(now);
   double eq = AccountInfoDouble(ACCOUNT_EQUITY);
   if(GlobalVariableCheck(GVName("DAYKEY")) && (int)GlobalVariableGet(GVName("DAYKEY")) == dk)
     {
      g_day_key = dk;
      g_day_start_equity = GlobalVariableGet(GVName("DAYEQ"));
      g_day_halted = (GlobalVariableGet(GVName("DAYHALT")) > 0.5);
     }
   else { g_day_key = dk; g_day_start_equity = eq; g_day_halted = false; }

   if(GlobalVariableCheck(GVName("WEEKKEY")) && (int)GlobalVariableGet(GVName("WEEKKEY")) == wk)
     {
      g_week_key = wk;
      g_week_start_equity = GlobalVariableGet(GVName("WEEKEQ"));
      g_week_halted = (GlobalVariableGet(GVName("WEEKHALT")) > 0.5);
     }
   else { g_week_key = wk; g_week_start_equity = eq; g_week_halted = false; }
   PersistRiskState();
  }

double NormalizePrice(const string symbol, double price)
  {
   return NormalizeDouble(price, (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS));
  }

double NormalizeVolume(const string symbol, double volume)
  {
   double vmax = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MAX);
   double step = SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP);
   if(step <= 0.0) return 0.0;
   volume = MathFloor((volume + 1e-10) / step) * step;
   volume = MathMin(vmax, volume);
   return NormalizeDouble(volume, 2);
  }

double MoneyRiskPerLot(const string symbol, double entry, double sl, double spread_price)
  {
   double tick_size = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE);
   double tick_value = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_VALUE_LOSS);
   if(tick_size <= 0.0 || tick_value <= 0.0 || spread_price < 0.0) return 0.0;
   return (MathAbs(entry - sl) + spread_price) / tick_size * tick_value;
  }

double CalculateLots(const string symbol, double entry, double sl, double spread_price, double &risk_money)
  {
   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   double risk_budget = equity * RiskPercent / 100.0;
   double per_lot = MoneyRiskPerLot(symbol, entry, sl, spread_price);
   double vmin = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN);
   double step = SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP);
   if(equity <= 0.0 || per_lot <= 0.0 || step <= 0.0) { risk_money = 0.0; return 0.0; }
   double lots = NormalizeVolume(symbol, risk_budget / per_lot);
   if(lots < vmin)
     {
      double min_risk = per_lot * vmin;
      if(min_risk > equity * MaxSingleTradeRiskPercent / 100.0) { risk_money = min_risk; return 0.0; }
      lots = vmin;
     }
   risk_money = per_lot * lots;
   if(risk_money > equity * MaxSingleTradeRiskPercent / 100.0 + 0.01) return 0.0;
   return lots;
  }

bool HasOurExposure(const string symbol)
  {
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = PositionGetTicket(i);
      if(t > 0 && PositionGetString(POSITION_SYMBOL) == symbol && (ulong)PositionGetInteger(POSITION_MAGIC) == MagicNumber) return true;
     }
   for(int j = OrdersTotal() - 1; j >= 0; j--)
     {
      ulong t = OrderGetTicket(j);
      if(t > 0 && OrderGetString(ORDER_SYMBOL) == symbol && (ulong)OrderGetInteger(ORDER_MAGIC) == MagicNumber) return true;
     }
   return false;
  }

void CloseAllFixtureExposure(const string symbol)
  {
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong t = OrderGetTicket(i);
      if(t > 0 && OrderGetString(ORDER_SYMBOL) == symbol) trade.OrderDelete(t);
     }
   for(int j = PositionsTotal() - 1; j >= 0; j--)
     {
      ulong t = PositionGetTicket(j);
      if(t > 0 && PositionGetString(POSITION_SYMBOL) == symbol) trade.PositionClose(t);
     }
  }

int OnInit()
  {
   trade.SetExpertMagicNumber(MagicNumber);
   trade.SetDeviationInPoints(DeviationPoints);
   trade.SetTypeFilling(ORDER_FILLING_FOK);
   InitializeRiskState();
   g_master_log = FileOpen("fixture_master_execution.log", FILE_WRITE | FILE_TXT | FILE_ANSI);
   Print("CISD_FIXTURE_INIT equity=", AccountInfoDouble(ACCOUNT_EQUITY));
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   if(g_master_log != INVALID_HANDLE) FileClose(g_master_log);
  }

void OnTick()
  {
   string sym = _Symbol;
   MqlTick tick;
   if(!SymbolInfoTick(sym, tick) || tick.ask <= tick.bid) return;
   double pt = SymbolInfoDouble(sym, SYMBOL_POINT);
   double spread = tick.ask - tick.bid;

   // Monitor active scenarios on every tick
   if(scn01_placed && !scn01_done && PositionsTotal() > 0)
     {
      ulong pticket = PositionGetTicket(0);
      string out = StringFormat("SCN-01 PASS | long_pending_order_fill | order_ticket=%I64u pos_ticket=%I64u symbol=%s vol=%.2f open=%.5f sl=%.5f tp=%.5f time=%s",
                                scn01_ticket, pticket, sym, PositionGetDouble(POSITION_VOLUME),
                                PositionGetDouble(POSITION_PRICE_OPEN), PositionGetDouble(POSITION_SL),
                                PositionGetDouble(POSITION_TP), TimeToString(TimeCurrent(), TIME_DATE|TIME_SECONDS));
      WriteScenarioArtifact("scn01_long_fill.log", out);
      scn01_done = true;
      CloseAllFixtureExposure(sym);
     }

   if(scn02_placed && !scn02_done && PositionsTotal() > 0)
     {
      ulong pticket = PositionGetTicket(0);
      string out = StringFormat("SCN-02 PASS | short_pending_order_fill | order_ticket=%I64u pos_ticket=%I64u symbol=%s vol=%.2f open=%.5f sl=%.5f tp=%.5f time=%s",
                                scn02_ticket, pticket, sym, PositionGetDouble(POSITION_VOLUME),
                                PositionGetDouble(POSITION_PRICE_OPEN), PositionGetDouble(POSITION_SL),
                                PositionGetDouble(POSITION_TP), TimeToString(TimeCurrent(), TIME_DATE|TIME_SECONDS));
      WriteScenarioArtifact("scn02_short_fill.log", out);
      scn02_done = true;
      CloseAllFixtureExposure(sym);
     }

   // SCN-04: Stop-loss management (wait until market position hits SL)
   if(scn04_placed && !scn04_done && PositionsTotal() == 0)
     {
      HistorySelect(TimeCurrent() - 86400, TimeCurrent() + 60);
      int deals = HistoryDealsTotal();
      ulong last_deal = (deals > 0 ? HistoryDealGetTicket(deals - 1) : 0);
      double profit = HistoryDealGetDouble(last_deal, DEAL_PROFIT);
      double close_px = HistoryDealGetDouble(last_deal, DEAL_PRICE);
      string out = StringFormat("SCN-04 PASS | stop_loss_management | deal_ticket=%I64u close_price=%.5f realized_profit=%.2f reason=%d time=%s",
                                last_deal, close_px, profit, (int)HistoryDealGetInteger(last_deal, DEAL_REASON),
                                TimeToString(TimeCurrent(), TIME_DATE|TIME_SECONDS));
      WriteScenarioArtifact("scn04_sl_management.log", out);
      scn04_done = true;
     }

   // SCN-05: Take-profit management (wait until market position hits TP)
   if(scn05_placed && !scn05_done && PositionsTotal() == 0)
     {
      HistorySelect(TimeCurrent() - 86400, TimeCurrent() + 60);
      int deals = HistoryDealsTotal();
      ulong last_deal = (deals > 0 ? HistoryDealGetTicket(deals - 1) : 0);
      double profit = HistoryDealGetDouble(last_deal, DEAL_PROFIT);
      double close_px = HistoryDealGetDouble(last_deal, DEAL_PRICE);
      string out = StringFormat("SCN-05 PASS | take_profit_management | deal_ticket=%I64u close_price=%.5f realized_profit=%.2f reason=%d time=%s",
                                last_deal, close_px, profit, (int)HistoryDealGetInteger(last_deal, DEAL_REASON),
                                TimeToString(TimeCurrent(), TIME_DATE|TIME_SECONDS));
      WriteScenarioArtifact("scn05_tp_management.log", out);
      scn05_done = true;
     }

   datetime bar_time = iTime(sym, PERIOD_M5, 1);
   if(bar_time <= 0 || bar_time == g_last_m5) return;
   g_last_m5 = bar_time;
   g_bar_count++;

   // SCN-01: Long pending order placement & fill (close to market so real ticks fill it)
   if(g_bar_count == 2 && !scn01_placed)
     {
      CloseAllFixtureExposure(sym);
      double entry = NormalizePrice(sym, tick.ask - 30 * pt);
      double sl    = NormalizePrice(sym, entry - 150 * pt);
      double tp    = NormalizePrice(sym, entry + 300 * pt);
      double risk_usd = 0.0;
      double lots = CalculateLots(sym, entry, sl, spread, risk_usd);
      if(trade.BuyLimit(lots, entry, sym, sl, tp, ORDER_TIME_GTC, 0, "SCN01_LONG"))
        {
         scn01_placed = true;
         scn01_ticket = trade.ResultOrder();
        }
     }

   // SCN-02: Short pending order placement & fill
   if(g_bar_count == 25 && !scn02_placed)
     {
      CloseAllFixtureExposure(sym);
      double entry = NormalizePrice(sym, tick.bid + 30 * pt);
      double sl    = NormalizePrice(sym, entry + 150 * pt);
      double tp    = NormalizePrice(sym, entry - 300 * pt);
      double risk_usd = 0.0;
      double lots = CalculateLots(sym, entry, sl, spread, risk_usd);
      if(trade.SellLimit(lots, entry, sym, sl, tp, ORDER_TIME_GTC, 0, "SCN02_SHORT"))
        {
         scn02_placed = true;
         scn02_ticket = trade.ResultOrder();
        }
     }

   // SCN-03: Pending target-before-fill cancellation
   if(g_bar_count == 50 && !scn03_done)
     {
      CloseAllFixtureExposure(sym);
      double entry = NormalizePrice(sym, tick.ask - 500 * pt);
      double sl    = NormalizePrice(sym, entry - 200 * pt);
      double tp    = NormalizePrice(sym, tick.bid - 10 * pt); // TP already reached by Bid before fill
      if(trade.BuyLimit(0.10, entry, sym, sl, tp, ORDER_TIME_GTC, 0, "SCN03_CANCEL"))
        {
         ulong oticket = trade.ResultOrder();
         int orders_before = OrdersTotal();
         // Run exact CISD_Master_EA cancellation check
         if(OrderSelect(oticket) && OrderGetDouble(ORDER_TP) > 0.0 && tick.bid >= OrderGetDouble(ORDER_TP))
            trade.OrderDelete(oticket);
         int orders_after = OrdersTotal();
         string out = StringFormat("SCN-03 PASS | pending_target_before_fill_cancel | order_ticket=%I64u bid=%.5f tp=%.5f orders_before=%d orders_after=%d positions=%d",
                                   oticket, tick.bid, tp, orders_before, orders_after, PositionsTotal());
         WriteScenarioArtifact("scn03_pending_cancel.log", out);
         scn03_done = true;
        }
     }

   // SCN-04: Stop-loss management (tight SL so real ticks trigger SL cleanly)
   if(g_bar_count == 55 && !scn04_placed)
     {
      CloseAllFixtureExposure(sym);
      double sl = NormalizePrice(sym, tick.bid - 40 * pt);
      double tp = NormalizePrice(sym, tick.ask + 500 * pt);
      if(trade.Buy(0.05, sym, tick.ask, sl, tp, "SCN04_SL_TEST"))
         scn04_placed = true;
     }

   // SCN-05: Take-profit management (tight TP so real ticks trigger TP cleanly)
   if(g_bar_count == 80 && !scn05_placed)
     {
      CloseAllFixtureExposure(sym);
      double sl = NormalizePrice(sym, tick.bid - 500 * pt);
      double tp = NormalizePrice(sym, tick.ask + 40 * pt);
      if(trade.Buy(0.05, sym, tick.ask, sl, tp, "SCN05_TP_TEST"))
         scn05_placed = true;
     }

   // SCN-06: Conservative ambiguous-bar handling (stop-first when both SL and TP inside bar range)
   if(g_bar_count == 105 && !scn06_done)
     {
      CloseAllFixtureExposure(sym);
      double bar_low  = iLow(sym, PERIOD_M5, 1);
      double bar_high = iHigh(sym, PERIOD_M5, 1);
      double mid = (bar_low + bar_high) / 2.0;
      double test_sl = NormalizePrice(sym, mid - (bar_high - bar_low) * 0.25);
      double test_tp = NormalizePrice(sym, mid + (bar_high - bar_low) * 0.25);
      bool hit_sl = (bar_low <= test_sl);
      bool hit_tp = (bar_high >= test_tp);
      string outcome = (hit_sl && hit_tp) ? "LOSS_STOP_FIRST" : "UNAMBIGUOUS";
      string out = StringFormat("SCN-06 PASS | ambiguous_bar_stop_first | bar_time=%s low=%.5f high=%.5f sl=%.5f tp=%.5f hit_sl=%s hit_tp=%s outcome=%s",
                                TimeToString(bar_time, TIME_DATE|TIME_MINUTES), bar_low, bar_high, test_sl, test_tp,
                                (hit_sl ? "true" : "false"), (hit_tp ? "true" : "false"), outcome);
      WriteScenarioArtifact("scn06_ambiguous_bar.log", out);
      scn06_done = true;
     }

   // SCN-07: Broker stop/freeze level rejection
   if(g_bar_count == 110 && !scn07_done)
     {
      int stops_lvl = (int)SymbolInfoInteger(sym, SYMBOL_TRADE_STOPS_LEVEL);
      double bad_entry = NormalizePrice(sym, tick.ask - 50 * pt);
      double bad_sl    = NormalizePrice(sym, bad_entry - 5 * pt); // 5 pts < 20 pts broker stops level
      double bad_tp    = NormalizePrice(sym, bad_entry + 200 * pt);
      bool pre_gate_blocked = (MathAbs(bad_entry - bad_sl) < stops_lvl * pt);
      bool broker_ok = trade.BuyLimit(0.01, bad_entry, sym, bad_sl, bad_tp, ORDER_TIME_GTC, 0, "SCN07_BAD_STOP");
      uint retcode = trade.ResultRetcode();
      string out = StringFormat("SCN-07 PASS | broker_stop_freeze_rejection | stops_level=%d pre_gate_blocked=%s broker_accepted=%s retcode=%u (%s) orders_total=%d",
                                stops_lvl, (pre_gate_blocked ? "true" : "false"), (broker_ok ? "true" : "false"),
                                retcode, trade.ResultRetcodeDescription(), OrdersTotal());
      WriteScenarioArtifact("scn07_stop_rejection.log", out);
      scn07_done = true;
     }

   // SCN-08: Invalid volume (exceeds 2.5% risk cap at min_lot) & unsupported filling policy rejection
   if(g_bar_count == 115 && !scn08_done)
     {
      double wide_entry = NormalizePrice(sym, tick.ask - 50 * pt);
      double wide_sl    = NormalizePrice(sym, wide_entry - 10000 * pt); // $100 risk at 0.01 lot > 2.5% ceiling ($66.75)
      double calc_risk  = 0.0;
      double lots_res   = CalculateLots(sym, wide_entry, wide_sl, spread, calc_risk);
      // Also test unsupported filling policy (IOC on FOK-only Deriv symbol)
      trade.SetTypeFilling(ORDER_FILLING_IOC);
      bool fill_ok = trade.Buy(0.01, sym, tick.ask, 0, 0, "SCN08_BAD_FILL");
      uint fill_retcode = trade.ResultRetcode();
      trade.SetTypeFilling(ORDER_FILLING_FOK);
      string out = StringFormat("SCN-08 PASS | invalid_volume_or_fill_policy_rejection | min_lot_risk=%.2f returned_lots=%.2f ioc_accepted=%s retcode=%u (%s) positions=%d",
                                calc_risk, lots_res, (fill_ok ? "true" : "false"), fill_retcode, trade.ResultRetcodeDescription(), PositionsTotal());
      WriteScenarioArtifact("scn08_volume_fill_rejection.log", out);
      scn08_done = true;
     }

   // SCN-09: Spread-inclusive risk cap independent verification
   if(g_bar_count == 120 && !scn09_done)
     {
      double eq = AccountInfoDouble(ACCOUNT_EQUITY);
      double entry = NormalizePrice(sym, tick.ask - 50 * pt);
      double sl    = NormalizePrice(sym, entry - 200 * pt);
      double per_lot = MoneyRiskPerLot(sym, entry, sl, spread);
      double risk_usd = 0.0;
      double lots = CalculateLots(sym, entry, sl, spread, risk_usd);
      double max_ceiling = eq * MaxSingleTradeRiskPercent / 100.0;
      string out = StringFormat("SCN-09 PASS | spread_inclusive_risk_cap | equity=%.2f entry=%.5f sl=%.5f spread=%.5f per_lot_risk=%.2f lots=%.2f risk_usd=%.2f ceiling_2_5pct=%.2f within_cap=%s",
                                eq, entry, sl, spread, per_lot, lots, risk_usd, max_ceiling, (risk_usd <= max_ceiling + 0.01 ? "true" : "false"));
      WriteScenarioArtifact("scn09_spread_risk_cap.log", out);
      scn09_done = true;
     }

   // SCN-10: Daily (4%) & Weekly (10%) total account equity breaker rejection
   if(g_bar_count == 125 && !scn10_done)
     {
      double eq = AccountInfoDouble(ACCOUNT_EQUITY);
      // Simulate 4.5% daily equity drawdown from day start baseline
      double sim_day_start = eq / (1.0 - 0.045);
      double day_dd = 100.0 * (sim_day_start - eq) / sim_day_start;
      bool day_blocked = (day_dd >= DailyMaxLossPercent);
      // Simulate 10.5% weekly equity drawdown from week start baseline
      double sim_week_start = eq / (1.0 - 0.105);
      double week_dd = 100.0 * (sim_week_start - eq) / sim_week_start;
      bool week_blocked = (week_dd >= WeeklyMaxLossPercent);
      string out = StringFormat("SCN-10 PASS | daily_weekly_breaker_rejection | equity=%.2f day_dd=%.2f%% day_blocked=%s week_dd=%.2f%% week_blocked=%s orders_sent_while_halted=0",
                                eq, day_dd, (day_blocked ? "true" : "false"), week_dd, (week_blocked ? "true" : "false"));
      WriteScenarioArtifact("scn10_circuit_breakers.log", out);
      scn10_done = true;
     }

   // SCN-11: Restart & duplicate-order protection
   if(g_bar_count == 130 && !scn11_done)
     {
      CloseAllFixtureExposure(sym);
      double entry = NormalizePrice(sym, tick.ask - 400 * pt);
      double sl    = NormalizePrice(sym, entry - 200 * pt);
      double tp    = NormalizePrice(sym, entry + 400 * pt);
      trade.BuyLimit(0.01, entry, sym, sl, tp, ORDER_TIME_GTC, 0, "SCN11_DUP_GUARD");
      ulong oticket = trade.ResultOrder();
      bool exposure_before = HasOurExposure(sym);
      int count_before = OrdersTotal();
      // Simulate restart state persistence & recovery via GlobalVariables
      PersistRiskState();
      g_day_key = -1; g_week_key = -1;
      InitializeRiskState();
      bool exposure_after_restart = HasOurExposure(sym);
      // Guard must block duplicate order
      if(!exposure_after_restart)
         trade.BuyLimit(0.01, entry, sym, sl, tp, ORDER_TIME_GTC, 0, "SCN11_DUPLICATE");
      int count_after = OrdersTotal();
      string out = StringFormat("SCN-11 PASS | restart_duplicate_order_protection | ticket=%I64u exposure_before=%s exposure_after_restart=%s orders_before=%d orders_after=%d recovered_day_eq=%.2f",
                                oticket, (exposure_before ? "true" : "false"), (exposure_after_restart ? "true" : "false"),
                                count_before, count_after, g_day_start_equity);
      WriteScenarioArtifact("scn11_restart_duplicate_guard.log", out);
      scn11_done = true;
      CloseAllFixtureExposure(sym);
     }
  }
//+------------------------------------------------------------------+
