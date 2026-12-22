//+------------------------------------------------------------------+
//| CISD_Master_EA.mq5                                               |
//| Closed-bar MTF liquidity sweep + CISD + FVG execution engine      |
//| Research companion: quant_research.py                             |
//+------------------------------------------------------------------+
#property strict
#property version   "1.00"
#property description "CISD multi-timeframe liquidity sweep, CISD and FVG EA"

#include <Trade\Trade.mqh>

CTrade trade;

enum ENUM_CISD_ENTRY_MODE
  {
   MODE_CISD_OPEN=0,
   MODE_50_MIDPOINT=1
  };

input string             InpAllowedSymbols="EURUSD,XAUUSD,BTCUSD";
input ENUM_CISD_ENTRY_MODE EntryMode=MODE_CISD_OPEN; // common fallback
input ENUM_CISD_ENTRY_MODE EntryModeEURUSD=MODE_CISD_OPEN;
input ENUM_CISD_ENTRY_MODE EntryModeXAUUSD=MODE_50_MIDPOINT;
input ENUM_CISD_ENTRY_MODE EntryModeBTCUSD=MODE_50_MIDPOINT;
input double             RiskPercent=1.5;
input double             MaxSingleTradeRiskPercent=2.5;
input double             MaxCorrelatedUSDRiskPercent=3.0;
input double             DailyMaxLossPercent=4.0;
input double             WeeklyMaxLossPercent=10.0;
input double             MinRR=2.0;
input double             MinFVG_ATR_Ratio=0.0;
input double             MaxAdjacentATRMultiplier=0.5; // max FVG-to-entry distance in ATR(14)
input int                H4SweepLookbackBars=1; // closed H4 bars checked for D1 liquidity sweep
input int                H4TargetLookbackBars=30; // closed H4 bars searched for directional swing target
input double             MaxATR_Multiplier=3.0;
input double             MinProbabilityThreshold=0.58;
input int                BrokerGMTOffset=0;
input int                SessionStartHourWAT=8;
input int                SessionEndHourWAT=21;
input bool               EnableWATSessionFilter=false; // false = scan/trade whenever broker permits (24/7 mode)
input int                MaxLookbackTradingDays=5;
input int                ExecutionScanBars=24;
input int                SwingLeft=2;
input int                SwingRight=2;
input int                ManipulationMinBars=1;
input int                ManipulationMaxBars=3;
input int                EurUsdSLBufferPoints=40;
input int                XauUsdSLBufferPoints=200;
input int                BtcUsdSLBufferPoints=20000;
input ulong              MagicNumber=20261220;
input int                DeviationPoints=20;
input int                TimerSeconds=1;
input bool               EnableDashboard=true;
input bool               EnableChartObjects=true;
input bool               EnableOpenPriceDiagnostics=false; // observational only; never gates trading
input int                OpenPriceSessionMaxDelayMinutes=15;

#define RATES_H1 120
#define RATES_M5 32
#define OBJ_PREFIX "CISD_"

#define MAX_TRACKED_SYMBOLS 16
datetime g_last_d1[MAX_TRACKED_SYMBOLS], g_last_h4[MAX_TRACKED_SYMBOLS];
datetime g_last_h1[MAX_TRACKED_SYMBOLS], g_last_m5[MAX_TRACKED_SYMBOLS];
double   g_day_start_equity=0.0, g_week_start_equity=0.0;
int      g_day_key=-1, g_week_key=-1;
bool     g_day_halted=false, g_week_halted=false;
string   g_status="INITIALIZING";
double   g_last_lots=0.0, g_last_risk_money=0.0, g_last_risk_pct=0.0;
double   g_pdh=0.0, g_pdl=0.0, g_h1_sweep=0.0, g_cisd_level=0.0;
double   g_fvg_low=0.0, g_fvg_high=0.0;
datetime g_visual_time=0;
long g_timer_calls=0;
struct ScanDiagnostics
  {
   long bars_scanned,market_data_rejects,range_rejects;
   long long_attempts,short_attempts,long_manip_rejects,short_manip_rejects;
   long spread_samples;
   double spread_ratio_sum,spread_ratio_max;
   long manipulation_rejects,structure_rejects,sweep_rejects,cisd_rejects,fvg_rejects;
   long manipulation_passes,structure_passes,sweep_passes,cisd_passes;
   long manipulation_cap_hits,manipulation_extra_bars,manipulation_max_observed_run;
   long fvg_pattern_passes,fvg_size_passes,fvg_pattern_rejects,fvg_size_rejects,fvg_debug_samples;
   long fvg_insufficient_sequence,fvg_triplets_scanned,fvg_raw_gap_candidates;
   long fvg_bullish_gap_candidates,fvg_bearish_gap_candidates,fvg_opposite_direction_candidates;
   long fvg_triplet_debug_samples,fvg_opposite_debug_samples;
   bool fvg_has_active_shortfall;
   double fvg_closest_gap_shortfall,fvg_closest_gap_shortfall_atr;
   long fvg_mitigated_rejects,fvg_adjacency_rejects,fvg_eligible_candidates;
   long full_run_extended_setups,full_run_structure_rejects,full_run_sweep_rejects,full_run_cisd_rejects;
   long full_run_triplets,full_run_active_gaps,full_run_mitigated,full_run_size_rejects;
   long full_run_adjacency_rejects,full_run_eligible;
   long full_run_beyond_cap_triplets,full_run_beyond_cap_active_gaps,full_run_beyond_cap_eligible;
   long extended_structure_passes,extended_structure_rejects;
   long extended_sweep_passes,extended_sweep_rejects;
   long extended_cisd_passes,extended_cisd_rejects,extended_valid_sequences;
   long extended_triplets,extended_active_gaps,extended_mitigated;
   long extended_size_rejects,extended_adjacency_rejects,extended_eligible,extended_cisd_audit_samples;
   long extended_anchor_candidates,extended_newest_open_passes,extended_newest_close_passes;
   double extended_oldest_margin_sum,extended_newest_open_margin_sum,extended_newest_close_margin_sum;
   long extended_geometry_triplets,extended_geometry_bullish_gaps,extended_geometry_bearish_gaps;
   long extended_geometry_active_gaps,extended_geometry_opposite_gaps;
   bool extended_geometry_has_shortfall;
   int extended_geometry_direction;
   double extended_geometry_closest_shortfall,extended_geometry_closest_shortfall_atr;
   double extended_geometry_signed_delta,extended_geometry_atr;
   datetime extended_geometry_oldest_time,extended_geometry_middle_time,extended_geometry_newest_time;
   double extended_geometry_oldest_open,extended_geometry_oldest_high,extended_geometry_oldest_low,extended_geometry_oldest_close;
   double extended_geometry_middle_open,extended_geometry_middle_high,extended_geometry_middle_low,extended_geometry_middle_close;
   double extended_geometry_newest_open,extended_geometry_newest_high,extended_geometry_newest_low,extended_geometry_newest_close;
   long oldest_anchor_fvg_candidates,oldest_anchor_fvg_triplets,oldest_anchor_fvg_gaps;
   long oldest_anchor_fvg_mitigated,oldest_anchor_fvg_size_rejects,oldest_anchor_fvg_adjacency_rejects,oldest_anchor_fvg_eligible;
   long newest_open_anchor_fvg_candidates,newest_open_anchor_fvg_triplets,newest_open_anchor_fvg_gaps;
   long newest_open_anchor_fvg_mitigated,newest_open_anchor_fvg_size_rejects,newest_open_anchor_fvg_adjacency_rejects,newest_open_anchor_fvg_eligible;
   long newest_close_anchor_fvg_candidates,newest_close_anchor_fvg_triplets,newest_close_anchor_fvg_gaps;
   long newest_close_anchor_fvg_mitigated,newest_close_anchor_fvg_size_rejects,newest_close_anchor_fvg_adjacency_rejects,newest_close_anchor_fvg_eligible;
   long h1_passes,h4_passes,h1_rejects,h4_rejects,rr_rejects,entry_rejects,probability_rejects;
   long valid_signals,risk_permission_rejects,existing_exposure_skips;
   long risk_volume_rejects,broker_stop_rejects,order_send_rejects,orders_placed;
  };
ScanDiagnostics g_diag[MAX_TRACKED_SYMBOLS];

struct SignalData
  {
   bool valid;
   int direction;
   double entry;
   double sl;
   double tp;
   double fvg_low;
   double fvg_high;
   double sweep_extreme;
   double probability;
   datetime signal_time;
  };

//+------------------------------------------------------------------+
//| Time and symbol helpers                                           |
//+------------------------------------------------------------------+
datetime WATTime()
  {
   // BrokerGMTOffset is broker/server UTC offset; WAT is UTC+1.
   return (TimeTradeServer() - BrokerGMTOffset*3600 + 3600);
  }

int WATDateKey(datetime t)
  {
   MqlDateTime d;
   TimeToStruct(t,d);
   return d.year*10000+d.mon*100+d.day;
  }

int WATWeekKey(datetime t)
  {
   MqlDateTime d;
   TimeToStruct(t,d);
   // Monday-based week key; day-of-year adjusted to Monday.
   int dow=(d.day_of_week+6)%7;
   datetime monday=t-dow*86400;
   MqlDateTime m;
   TimeToStruct(monday,m);
   return m.year*1000+m.day_of_year;
  }

bool InSession()
  {
   if(!EnableWATSessionFilter) return true;
   datetime now=WATTime();
   MqlDateTime d;
   TimeToStruct(now,d);
   if(d.day_of_week==0 || d.day_of_week==6) return false;
   return (d.hour>=SessionStartHourWAT && d.hour<SessionEndHourWAT);
  }

bool SymbolAllowed(const string symbol)
  {
   string list=","+InpAllowedSymbols+",";
   StringReplace(list," ","");
   return (StringFind(list,","+symbol+",")>=0);
  }

bool IsNewClosedBar(const string symbol,ENUM_TIMEFRAMES tf,datetime &last_time)
  {
   datetime t=iTime(symbol,tf,1);
   if(t<=0 || t==last_time) return false;
   last_time=t;
   return true;
  }

int SLBufferPoints(const string symbol)
  {
   if(StringFind(symbol,"EURUSD")==0) return EurUsdSLBufferPoints;
   if(StringFind(symbol,"XAUUSD")==0) return XauUsdSLBufferPoints;
   if(StringFind(symbol,"BTCUSD")==0) return BtcUsdSLBufferPoints;
   return 0;
  }

double NormalizePrice(const string symbol,double price)
  {
   int digits=(int)SymbolInfoInteger(symbol,SYMBOL_DIGITS);
   return NormalizeDouble(price,digits);
  }

double NormalizeVolume(const string symbol,double volume)
  {
   double vmin=SymbolInfoDouble(symbol,SYMBOL_VOLUME_MIN);
   double vmax=SymbolInfoDouble(symbol,SYMBOL_VOLUME_MAX);
   double step=SymbolInfoDouble(symbol,SYMBOL_VOLUME_STEP);
   if(step<=0.0) return 0.0;
   volume=MathFloor((volume+1e-10)/step)*step;
   volume=MathMin(vmax,volume);
   int vd=2;
   if(step<0.01) vd=3;
   if(step<0.001) vd=4;
   return NormalizeDouble(volume,vd);
  }

//+------------------------------------------------------------------+
//| Risk and circuit breakers                                         |
//+------------------------------------------------------------------+
string GVName(const string suffix)
  {
   return "CISD_"+IntegerToString((long)AccountInfoInteger(ACCOUNT_LOGIN))+"_"+
          IntegerToString((long)MagicNumber)+"_"+suffix;
  }

void PersistRiskState()
  {
   GlobalVariableSet(GVName("DAYKEY"),g_day_key);
   GlobalVariableSet(GVName("DAYEQ"),g_day_start_equity);
   GlobalVariableSet(GVName("WEEKKEY"),g_week_key);
   GlobalVariableSet(GVName("WEEKEQ"),g_week_start_equity);
   GlobalVariableSet(GVName("DAYHALT"),g_day_halted ? 1.0 : 0.0);
   GlobalVariableSet(GVName("WEEKHALT"),g_week_halted ? 1.0 : 0.0);
  }

void InitializeRiskState()
  {
   datetime now=WATTime();
   int dk=WATDateKey(now), wk=WATWeekKey(now);
   double eq=AccountInfoDouble(ACCOUNT_EQUITY);
   if(GlobalVariableCheck(GVName("DAYKEY")) &&
      (int)GlobalVariableGet(GVName("DAYKEY"))==dk)
     {
      g_day_key=dk;
      g_day_start_equity=GlobalVariableGet(GVName("DAYEQ"));
      g_day_halted=(GlobalVariableGet(GVName("DAYHALT"))>0.5);
     }
   else
     {
      g_day_key=dk; g_day_start_equity=eq; g_day_halted=false;
     }
   if(GlobalVariableCheck(GVName("WEEKKEY")) &&
      (int)GlobalVariableGet(GVName("WEEKKEY"))==wk)
     {
      g_week_key=wk;
      g_week_start_equity=GlobalVariableGet(GVName("WEEKEQ"));
      g_week_halted=(GlobalVariableGet(GVName("WEEKHALT"))>0.5);
     }
   else
     {
      g_week_key=wk; g_week_start_equity=eq; g_week_halted=false;
     }
   PersistRiskState();
  }

void RefreshCircuitBreakers()
  {
   datetime now=WATTime();
   int dk=WATDateKey(now), wk=WATWeekKey(now);
   double eq=AccountInfoDouble(ACCOUNT_EQUITY);
   if(dk!=g_day_key)
     {
      g_day_key=dk; g_day_start_equity=eq; g_day_halted=false;
     }
   if(wk!=g_week_key)
     {
      g_week_key=wk; g_week_start_equity=eq; g_week_halted=false;
     }
   if(g_day_start_equity<=0.0 || g_week_start_equity<=0.0)
     {
      g_day_halted=true; g_week_halted=true;
      g_status="HALTED: invalid equity baseline";
      PersistRiskState();
      return;
     }
   double day_dd=100.0*(g_day_start_equity-eq)/g_day_start_equity;
   double week_dd=100.0*(g_week_start_equity-eq)/g_week_start_equity;
   if(day_dd>=DailyMaxLossPercent) g_day_halted=true;
   if(week_dd>=WeeklyMaxLossPercent) g_week_halted=true;
   PersistRiskState();
  }

double MoneyRiskPerLot(const string symbol,double entry,double sl,double spread_price=0.0)
  {
   double tick_size=SymbolInfoDouble(symbol,SYMBOL_TRADE_TICK_SIZE);
   double tick_value=SymbolInfoDouble(symbol,SYMBOL_TRADE_TICK_VALUE_LOSS);
   if(tick_size<=0.0 || tick_value<=0.0 || spread_price<0.0) return 0.0;
   return (MathAbs(entry-sl)+spread_price)/tick_size*tick_value;
  }

double OrderRiskMoney(const string symbol,double volume,double entry,double sl,double spread_price=0.0)
  {
   // Unknown stop or broker tick metadata means exposure cannot be bounded.
   if(sl<=0.0 || volume<=0.0) return 1.0e100;
   double per_lot=MoneyRiskPerLot(symbol,entry,sl,spread_price);
   if(per_lot<=0.0) return 1.0e100;
   return per_lot*volume;
  }

double CurrentCorrelatedRiskMoney()
  {
   double total=0.0;
   for(int i=PositionsTotal()-1;i>=0;i--)
     {
      ulong ticket=PositionGetTicket(i);
      if(ticket==0) continue;
      string sym=PositionGetString(POSITION_SYMBOL);
      // Correlated-risk budget is reserved for this CISD EA instance only.
      if((ulong)PositionGetInteger(POSITION_MAGIC)!=MagicNumber) continue;
      if(!SymbolAllowed(sym)) continue;
      double vol=PositionGetDouble(POSITION_VOLUME);
      double open=PositionGetDouble(POSITION_PRICE_OPEN);
      double sl=PositionGetDouble(POSITION_SL);
      total+=OrderRiskMoney(sym,vol,open,sl);
     }
   for(int j=OrdersTotal()-1;j>=0;j--)
     {
      ulong ticket=OrderGetTicket(j);
      if(ticket==0) continue;
      string sym=OrderGetString(ORDER_SYMBOL);
      // Ignore manual orders and orders submitted by other EAs.
      if((ulong)OrderGetInteger(ORDER_MAGIC)!=MagicNumber) continue;
      if(!SymbolAllowed(sym)) continue;
      double vol=OrderGetDouble(ORDER_VOLUME_CURRENT);
      double entry=OrderGetDouble(ORDER_PRICE_OPEN);
      double sl=OrderGetDouble(ORDER_SL);
      MqlTick pending_tick;
      double pending_spread=-1.0;
      if(SymbolInfoTick(sym,pending_tick) && pending_tick.ask>pending_tick.bid)
         pending_spread=pending_tick.ask-pending_tick.bid;
      // Missing quote metadata makes pending exposure unbounded; fail closed.
      total+=OrderRiskMoney(sym,vol,entry,sl,pending_spread);
     }
   return total;
  }

double CalculateLots(const string symbol,double entry,double sl,double spread_price,double &risk_money)
  {
   double equity=AccountInfoDouble(ACCOUNT_EQUITY);
   double risk_budget=equity*RiskPercent/100.0;
   double per_lot=MoneyRiskPerLot(symbol,entry,sl,spread_price);
   double vmin=SymbolInfoDouble(symbol,SYMBOL_VOLUME_MIN);
   double step=SymbolInfoDouble(symbol,SYMBOL_VOLUME_STEP);
   if(equity<=0.0 || per_lot<=0.0 || step<=0.0)
     { risk_money=0.0; return 0.0; }
   double lots=NormalizeVolume(symbol,risk_budget/per_lot);
   if(lots<vmin)
     {
      double min_risk=per_lot*vmin;
      if(min_risk>equity*MaxSingleTradeRiskPercent/100.0)
        { risk_money=min_risk; return 0.0; }
      lots=vmin;
     }
   risk_money=per_lot*lots;
   if(risk_money>equity*MaxSingleTradeRiskPercent/100.0+0.01)
      return 0.0;
   double portfolio_limit=equity*MaxCorrelatedUSDRiskPercent/100.0;
   if(CurrentCorrelatedRiskMoney()+risk_money>portfolio_limit+0.01)
      return 0.0;
   return lots;
  }

bool RiskPermission()
  {
   RefreshCircuitBreakers();
   if(g_day_halted) { g_status="HALTED: daily loss limit"; return false; }
   if(g_week_halted) { g_status="HALTED: weekly loss limit"; return false; }
   if(!InSession()) { g_status="WAIT: outside configured WAT session"; return false; }
   return true;
  }

//+------------------------------------------------------------------+
//| Market data, structure and signal detection                       |
//+------------------------------------------------------------------+
bool CopySeries(const string symbol,ENUM_TIMEFRAMES tf,int count,MqlRates &rates[])
  {
   ArraySetAsSeries(rates,true);
   int copied=CopyRates(symbol,tf,1,count,rates); // closed bars only
   return (copied>=count);
  }

bool FindLatestSwing(const MqlRates &r[],int count,bool high_side,double &level,int start_shift=2)
  {
   for(int i=start_shift+SwingRight;i<count-SwingLeft;i++)
     {
      bool ok=true;
      double p=high_side ? r[i].high : r[i].low;
      for(int k=1;k<=SwingLeft;k++)
        {
         if(high_side && r[i].high<=r[i+k].high) ok=false;
         if(!high_side && r[i].low>=r[i+k].low) ok=false;
        }
      for(int k=1;k<=SwingRight;k++)
        {
         if(high_side && r[i].high<=r[i-k].high) ok=false;
         if(!high_side && r[i].low>=r[i-k].low) ok=false;
        }
      if(ok) { level=p; return true; }
     }
   return false;
  }

ENUM_CISD_ENTRY_MODE EntryModeForSymbol(const string symbol)
  {
   if(StringFind(symbol,"EURUSD")==0) return EntryModeEURUSD;
   if(StringFind(symbol,"XAUUSD")==0) return EntryModeXAUUSD;
   if(StringFind(symbol,"BTCUSD")==0) return EntryModeBTCUSD;
   return EntryMode;
  }

double ATRValue(const string symbol,ENUM_TIMEFRAMES tf,int period=14)
  {
   int h=iATR(symbol,tf,period);
   if(h==INVALID_HANDLE) return 0.0;
   double b[];
   ArraySetAsSeries(b,true);
   int n=CopyBuffer(h,0,1,2,b);
   IndicatorRelease(h);
   if(n<1) return 0.0;
   return b[0];
  }

bool GetH4Target(const string symbol,int direction,double &target,datetime signal_time)
  {
   MqlRates h4[],d1[];
   string side=(direction>0 ? "LONG" : "SHORT");
   if(H4SweepLookbackBars<1 || H4TargetLookbackBars<1)
     {
      PrintFormat("CISD_H4_AUDIT symbol=%s signal=%s dir=%s reason=INVALID_LOOKBACK sweep_bars=%d target_bars=%d",
                  symbol,TimeToString(signal_time,TIME_DATE|TIME_MINUTES),side,
                  H4SweepLookbackBars,H4TargetLookbackBars);
      return false;
     }
   if(!CopySeries(symbol,PERIOD_H4,H4TargetLookbackBars,h4))
     {
      PrintFormat("CISD_H4_AUDIT symbol=%s signal=%s dir=%s reason=INSUFFICIENT_H4 requested=%d available=%d",
                  symbol,TimeToString(signal_time,TIME_DATE|TIME_MINUTES),side,
                  H4TargetLookbackBars,Bars(symbol,PERIOD_H4)-1);
      return false;
     }
   if(!CopySeries(symbol,PERIOD_D1,2,d1))
     {
      PrintFormat("CISD_H4_AUDIT symbol=%s signal=%s dir=%s reason=INSUFFICIENT_D1 requested=2 available=%d",
                  symbol,TimeToString(signal_time,TIME_DATE|TIME_MINUTES),side,
                  Bars(symbol,PERIOD_D1)-1);
      return false;
     }
   bool d1_sweep=false;
   int sweep_count=(int)MathMin(H4SweepLookbackBars,ArraySize(h4));
   for(int i=0;i<sweep_count;i++)
     {
      bool swept=(direction>0 ? h4[i].low<d1[0].low : h4[i].high>d1[0].high);
      if(swept) d1_sweep=true;
      PrintFormat("CISD_H4_BAR_AUDIT symbol=%s signal=%s dir=%s shift=%d time=%s open=%.8f high=%.8f low=%.8f close=%.8f d1_sweep=%s",
                  symbol,TimeToString(signal_time,TIME_DATE|TIME_MINUTES),side,i,
                  TimeToString(h4[i].time,TIME_DATE|TIME_MINUTES),
                  h4[i].open,h4[i].high,h4[i].low,h4[i].close,
                  (swept ? "true" : "false"));
     }
   PrintFormat("CISD_H4_CONTEXT symbol=%s signal=%s dir=%s d1_time=%s pdh=%.8f pdl=%.8f pdc=%.8f h4_close=%.8f sweep_lookback=%d sweep_found=%s",
               symbol,TimeToString(signal_time,TIME_DATE|TIME_MINUTES),side,
               TimeToString(d1[0].time,TIME_DATE|TIME_MINUTES),
               d1[0].high,d1[0].low,d1[0].close,h4[0].close,sweep_count,
               (d1_sweep ? "true" : "false"));
   if(!d1_sweep)
     {
      PrintFormat("CISD_H4_AUDIT symbol=%s signal=%s dir=%s reason=NO_PREVIOUS_D1_EXTREME_SWEEP",
                  symbol,TimeToString(signal_time,TIME_DATE|TIME_MINUTES),side);
      return false;
     }
   double swing=0.0;
   bool swing_found=FindLatestSwing(h4,H4TargetLookbackBars,(direction>0),swing);
   if(!swing_found)
     {
      PrintFormat("CISD_H4_AUDIT symbol=%s signal=%s dir=%s reason=NO_DIRECTIONAL_H4_SWING",
                  symbol,TimeToString(signal_time,TIME_DATE|TIME_MINUTES),side);
      return false;
     }
   if(direction>0)
     {
      target=(d1[0].high>h4[0].close && d1[0].high<swing) ? d1[0].high : swing;
      if(target<=h4[0].close) target=MathMax(d1[0].high,swing);
     }
   else
     {
      target=(d1[0].low<h4[0].close && d1[0].low>swing) ? d1[0].low : swing;
      if(target>=h4[0].close) target=MathMin(d1[0].low,swing);
     }
   bool valid=(target>0.0);
   PrintFormat("CISD_H4_TARGET_AUDIT symbol=%s signal=%s dir=%s swing=%.8f selected_target=%.8f valid=%s",
               symbol,TimeToString(signal_time,TIME_DATE|TIME_MINUTES),side,
               swing,target,(valid ? "true" : "false"));
   if(!valid)
      PrintFormat("CISD_H4_AUDIT symbol=%s signal=%s dir=%s reason=NONPOSITIVE_TARGET",
                  symbol,TimeToString(signal_time,TIME_DATE|TIME_MINUTES),side);
   return valid;
  }

bool DetectH1Sweep(const string symbol,int direction,double &poi_level)
  {
   MqlRates h1[];
   if(!CopySeries(symbol,PERIOD_H1,RATES_H1,h1)) return false;
   double swing=0.0;
   if(direction>0)
     {
      if(!FindLatestSwing(h1,RATES_H1,false,swing,3)) return false;
      for(int i=0;i<6;i++)
         if(h1[i].low<swing && h1[i].close>swing)
           { poi_level=swing; return true; }
     }
   else
     {
      if(!FindLatestSwing(h1,RATES_H1,true,swing,3)) return false;
      for(int i=0;i<6;i++)
         if(h1[i].high>swing && h1[i].close<swing)
           { poi_level=swing; return true; }
     }
   return false;
  }

double AverageClosedRange(const MqlRates &rates[],int count)
  {
   if(count<=0) return 0.0;
   double sum=0.0;
   for(int i=0;i<count;i++) sum+=rates[i].high-rates[i].low;
   return sum/count;
  }

double EstimateProbability(double fvg_atr,double wick_body,double target_atr,double minutes_left)
  {
   // Deterministic conservative scoring fallback. Offline ML threshold is the gate;
   // no claim is made that this is a fitted RandomForest probability.
   double score=0.50;
   score+=MathMin(0.12,MathMax(0.0,fvg_atr-0.05)*0.08);
   score+=MathMin(0.08,MathMax(0.0,wick_body-1.0)*0.02);
   score-=MathMin(0.10,MathMax(0.0,target_atr-2.0)*0.025);
   if(minutes_left<60.0) score-=0.05;
   if(minutes_left>180.0) score+=0.02;
   return MathMax(0.0,MathMin(0.95,score));
  }

bool DetectSignal(const string symbol,SignalData &s)
  {
   s.valid=false;
   int diag_slot=SymbolSlot(symbol);
   MqlRates m5[];
   if(!CopySeries(symbol,PERIOD_M5,RATES_M5,m5))
     { if(diag_slot>=0) g_diag[diag_slot].market_data_rejects++; return false; }
   double atr=ATRValue(symbol,PERIOD_M5,14);
   if(atr<=0.0)
     { if(diag_slot>=0) g_diag[diag_slot].market_data_rejects++; return false; }
   MqlTick spread_tick;
   if(diag_slot>=0 && SymbolInfoTick(symbol,spread_tick))
     {
      double spread_ratio=(spread_tick.ask-spread_tick.bid)/atr;
      g_diag[diag_slot].spread_samples++;
      g_diag[diag_slot].spread_ratio_sum+=spread_ratio;
      g_diag[diag_slot].spread_ratio_max=MathMax(g_diag[diag_slot].spread_ratio_max,spread_ratio);
     }
   double avg_range=AverageClosedRange(m5,20);
   if(avg_range<=0.0 || atr/avg_range>MaxATR_Multiplier)
     { if(diag_slot>=0) g_diag[diag_slot].range_rejects++; return false; }

   // MqlRates arrays are series: [0] is most recently closed candle.
   // CISD displacement is [0], FVG first candle is [2], with [1] middle.
   for(int direction=1;direction>=-1;direction-=2)
     {
      if(diag_slot>=0)
        {
         if(direction>0) g_diag[diag_slot].long_attempts++;
         else g_diag[diag_slot].short_attempts++;
        }
      // Diagnostic only: measure the full contiguous opposing-candle run
      // beyond the configured cap without changing the active strategy window.
      int observed_manip_run=0;
      for(int n=1;n<ArraySize(m5);n++)
        {
         if((m5[n-1].time-m5[n].time)!=PeriodSeconds(PERIOD_M5)) break;
         bool opposing=(direction>0 ? m5[n].close<m5[n].open : m5[n].close>m5[n].open);
         if(!opposing) break;
         observed_manip_run++;
        }
      if(diag_slot>=0)
        {
         g_diag[diag_slot].manipulation_max_observed_run=
            (long)MathMax(g_diag[diag_slot].manipulation_max_observed_run,observed_manip_run);
         if(observed_manip_run>ManipulationMaxBars)
           {
            g_diag[diag_slot].manipulation_cap_hits++;
            g_diag[diag_slot].manipulation_extra_bars+=observed_manip_run-ManipulationMaxBars;
           }
        }

      int nmanip=0;
      for(int n=1;n<=ManipulationMaxBars;n++)
        {
         // Do not bridge missing market-data bars when defining the active M5 reversal leg.
         if((m5[n-1].time-m5[n].time)!=PeriodSeconds(PERIOD_M5)) break;
         bool opposing=(direction>0 ? m5[n].close<m5[n].open : m5[n].close>m5[n].open);
         if(!opposing) break;
         nmanip++;
        }
      if(nmanip<ManipulationMinBars)
        {
         if(diag_slot>=0)
           {
            g_diag[diag_slot].manipulation_rejects++;
            if(direction>0) g_diag[diag_slot].long_manip_rejects++;
            else g_diag[diag_slot].short_manip_rejects++;
           }
         continue;
        }
      if(diag_slot>=0) g_diag[diag_slot].manipulation_passes++;
      // Diagnostic-only counterfactual: scan the entire contiguous opposing run,
      // even when it exceeds ManipulationMaxBars. Trading logic remains capped.
      if(diag_slot>=0 && observed_manip_run>=2)
        {
         bool is_extended_run=(observed_manip_run>ManipulationMaxBars);
         if(is_extended_run) g_diag[diag_slot].full_run_extended_setups++;
         double full_sweep=(direction>0 ? m5[1].low : m5[1].high);
         for(int k=1;k<=observed_manip_run;k++)
           {
            if(direction>0) full_sweep=MathMin(full_sweep,m5[k].low);
            else full_sweep=MathMax(full_sweep,m5[k].high);
           }
         double full_entry=m5[observed_manip_run].open;
         if(EntryModeForSymbol(symbol)==MODE_50_MIDPOINT)
            full_entry=(full_entry+full_sweep)/2.0;
         bool full_run_valid=true;
         double full_prior_swing=0.0;
         if(!FindLatestSwing(m5,RATES_M5,direction<0,full_prior_swing,observed_manip_run+2))
           {
            g_diag[diag_slot].full_run_structure_rejects++;
            if(is_extended_run) g_diag[diag_slot].extended_structure_rejects++;
            full_run_valid=false;
           }
         else if(is_extended_run) g_diag[diag_slot].extended_structure_passes++;
         bool full_swept=(direction>0 ? full_sweep<full_prior_swing : full_sweep>full_prior_swing);
         if(full_run_valid && !full_swept)
           {
            g_diag[diag_slot].full_run_sweep_rejects++;
            if(is_extended_run) g_diag[diag_slot].extended_sweep_rejects++;
            full_run_valid=false;
           }
         else if(full_run_valid && is_extended_run) g_diag[diag_slot].extended_sweep_passes++;
         double full_cisd_margin=(direction>0
                                   ? m5[0].close-m5[observed_manip_run].open
                                   : m5[observed_manip_run].open-m5[0].close);
         double newest_open_margin=(direction>0
                                    ? m5[0].close-m5[1].open
                                    : m5[1].open-m5[0].close);
         double newest_close_margin=(direction>0
                                     ? m5[0].close-m5[1].close
                                     : m5[1].close-m5[0].close);
         bool full_cisd=(full_cisd_margin>0.0);
         // Audit directional three-candle gap geometry independently of CISD anchor.
         // MQL series indices are reversed relative to chronological Python rows:
         // oldest= start+2, middle=start+1, newest=start.
         if(is_extended_run && full_run_valid)
           {
            for(int geometry_start=0;geometry_start<=observed_manip_run-2;geometry_start++)
              {
               int geometry_newest=geometry_start;
               int geometry_middle=geometry_start+1;
               int geometry_oldest=geometry_start+2;
               g_diag[diag_slot].extended_geometry_triplets++;
               double bullish_delta=m5[geometry_newest].low-m5[geometry_oldest].high;
               double bearish_delta=m5[geometry_oldest].low-m5[geometry_newest].high;
               if(bullish_delta>0.0) g_diag[diag_slot].extended_geometry_bullish_gaps++;
               if(bearish_delta>0.0) g_diag[diag_slot].extended_geometry_bearish_gaps++;
               double active_delta=(direction>0 ? bullish_delta : bearish_delta);
               bool active_gap=(active_delta>0.0);
               if(active_gap) g_diag[diag_slot].extended_geometry_active_gaps++;
               else
                 {
                  double shortfall=-active_delta;
                  if(!g_diag[diag_slot].extended_geometry_has_shortfall ||
                     shortfall<g_diag[diag_slot].extended_geometry_closest_shortfall)
                    {
                     g_diag[diag_slot].extended_geometry_has_shortfall=true;
                     g_diag[diag_slot].extended_geometry_direction=direction;
                     g_diag[diag_slot].extended_geometry_closest_shortfall=shortfall;
                     g_diag[diag_slot].extended_geometry_closest_shortfall_atr=shortfall/atr;
                     g_diag[diag_slot].extended_geometry_signed_delta=active_delta;
                     g_diag[diag_slot].extended_geometry_atr=atr;
                     g_diag[diag_slot].extended_geometry_oldest_time=m5[geometry_oldest].time;
                     g_diag[diag_slot].extended_geometry_middle_time=m5[geometry_middle].time;
                     g_diag[diag_slot].extended_geometry_newest_time=m5[geometry_newest].time;
                     g_diag[diag_slot].extended_geometry_oldest_open=m5[geometry_oldest].open;
                     g_diag[diag_slot].extended_geometry_oldest_high=m5[geometry_oldest].high;
                     g_diag[diag_slot].extended_geometry_oldest_low=m5[geometry_oldest].low;
                     g_diag[diag_slot].extended_geometry_oldest_close=m5[geometry_oldest].close;
                     g_diag[diag_slot].extended_geometry_middle_open=m5[geometry_middle].open;
                     g_diag[diag_slot].extended_geometry_middle_high=m5[geometry_middle].high;
                     g_diag[diag_slot].extended_geometry_middle_low=m5[geometry_middle].low;
                     g_diag[diag_slot].extended_geometry_middle_close=m5[geometry_middle].close;
                     g_diag[diag_slot].extended_geometry_newest_open=m5[geometry_newest].open;
                     g_diag[diag_slot].extended_geometry_newest_high=m5[geometry_newest].high;
                     g_diag[diag_slot].extended_geometry_newest_low=m5[geometry_newest].low;
                     g_diag[diag_slot].extended_geometry_newest_close=m5[geometry_newest].close;
                    }
                 }
               if((direction>0 && bearish_delta>0.0) ||
                  (direction<0 && bullish_delta>0.0))
                  g_diag[diag_slot].extended_geometry_opposite_gaps++;
              }
           }
         // Compare three candidate anchors over every extended sequence passing structure and sweep.
         // These are counterfactual diagnostics only; the active CISD gate remains oldest-open.
         if(is_extended_run && full_run_valid)
           {
            g_diag[diag_slot].extended_anchor_candidates++;
            g_diag[diag_slot].extended_oldest_margin_sum+=full_cisd_margin;
            g_diag[diag_slot].extended_newest_open_margin_sum+=newest_open_margin;
            g_diag[diag_slot].extended_newest_close_margin_sum+=newest_close_margin;
            if(newest_open_margin>0.0) g_diag[diag_slot].extended_newest_open_passes++;
            if(newest_close_margin>0.0) g_diag[diag_slot].extended_newest_close_passes++;
            if(g_diag[diag_slot].extended_cisd_audit_samples<8)
              {
               g_diag[diag_slot].extended_cisd_audit_samples++;
               PrintFormat("CISD_EXTENDED_ANCHOR_SAMPLE symbol=%s dir=%s run=%d oldest_open=%.8f newest_open=%.8f newest_close=%.8f cisd_close=%.8f oldest_margin=%.8f newest_open_margin=%.8f newest_close_margin=%.8f",
                           symbol,(direction>0 ? "LONG" : "SHORT"),observed_manip_run,
                           m5[observed_manip_run].open,m5[1].open,m5[1].close,m5[0].close,
                           full_cisd_margin,newest_open_margin,newest_close_margin);
              }
           }
         // Counterfactual FVG evaluation for each CISD anchor that passes.
         // Entry coordinate, FVG geometry, mitigation, size and adjacency rules are identical
         // across anchors; only the CISD confirmation anchor changes.
         if(is_extended_run && full_run_valid)
           {
            for(int anchor_idx=0;anchor_idx<3;anchor_idx++)
              {
               double anchor_margin=(anchor_idx==0 ? full_cisd_margin
                                      : (anchor_idx==1 ? newest_open_margin : newest_close_margin));
               if(anchor_margin<=0.0) continue;
               if(anchor_idx==0) g_diag[diag_slot].oldest_anchor_fvg_candidates++;
               else if(anchor_idx==1) g_diag[diag_slot].newest_open_anchor_fvg_candidates++;
               else g_diag[diag_slot].newest_close_anchor_fvg_candidates++;
               for(int anchor_start=0;anchor_start<=observed_manip_run-2;anchor_start++)
                 {
                  if(anchor_idx==0) g_diag[diag_slot].oldest_anchor_fvg_triplets++;
                  else if(anchor_idx==1) g_diag[diag_slot].newest_open_anchor_fvg_triplets++;
                  else g_diag[diag_slot].newest_close_anchor_fvg_triplets++;
                  int anchor_newest=anchor_start,anchor_oldest=anchor_start+2;
                  bool anchor_gap=(direction>0
                                   ? m5[anchor_newest].low>m5[anchor_oldest].high
                                   : m5[anchor_newest].high<m5[anchor_oldest].low);
                  if(!anchor_gap) continue;
                  if(anchor_idx==0) g_diag[diag_slot].oldest_anchor_fvg_gaps++;
                  else if(anchor_idx==1) g_diag[diag_slot].newest_open_anchor_fvg_gaps++;
                  else g_diag[diag_slot].newest_close_anchor_fvg_gaps++;
                  double anchor_low=(direction>0 ? m5[anchor_oldest].high : m5[anchor_newest].high);
                  double anchor_high=(direction>0 ? m5[anchor_newest].low : m5[anchor_oldest].low);
                  bool anchor_mitigated=false;
                  for(int anchor_later=anchor_start-1;anchor_later>=0;anchor_later--)
                    {
                     if(m5[anchor_later].low<=anchor_high && m5[anchor_later].high>=anchor_low)
                       { anchor_mitigated=true; break; }
                    }
                  if(anchor_mitigated)
                    {
                     if(anchor_idx==0) g_diag[diag_slot].oldest_anchor_fvg_mitigated++;
                     else if(anchor_idx==1) g_diag[diag_slot].newest_open_anchor_fvg_mitigated++;
                     else g_diag[diag_slot].newest_close_anchor_fvg_mitigated++;
                     continue;
                    }
                  double anchor_size_ratio=(anchor_high-anchor_low)/atr;
                  if(anchor_size_ratio<MinFVG_ATR_Ratio)
                    {
                     if(anchor_idx==0) g_diag[diag_slot].oldest_anchor_fvg_size_rejects++;
                     else if(anchor_idx==1) g_diag[diag_slot].newest_open_anchor_fvg_size_rejects++;
                     else g_diag[diag_slot].newest_close_anchor_fvg_size_rejects++;
                     continue;
                    }
                  double anchor_distance=0.0;
                  if(full_entry<anchor_low) anchor_distance=anchor_low-full_entry;
                  else if(full_entry>anchor_high) anchor_distance=full_entry-anchor_high;
                  double anchor_tolerance=1e-12*MathMax(1.0,MathMax(MathAbs(full_entry),atr));
                  if(anchor_distance>MaxAdjacentATRMultiplier*atr+anchor_tolerance)
                    {
                     if(anchor_idx==0) g_diag[diag_slot].oldest_anchor_fvg_adjacency_rejects++;
                     else if(anchor_idx==1) g_diag[diag_slot].newest_open_anchor_fvg_adjacency_rejects++;
                     else g_diag[diag_slot].newest_close_anchor_fvg_adjacency_rejects++;
                     continue;
                    }
                  if(anchor_idx==0) g_diag[diag_slot].oldest_anchor_fvg_eligible++;
                  else if(anchor_idx==1) g_diag[diag_slot].newest_open_anchor_fvg_eligible++;
                  else g_diag[diag_slot].newest_close_anchor_fvg_eligible++;
                 }
              }
           }
         if(full_run_valid && !full_cisd)
           {
            g_diag[diag_slot].full_run_cisd_rejects++;
            if(is_extended_run) g_diag[diag_slot].extended_cisd_rejects++;
            full_run_valid=false;
           }
         else if(full_run_valid && is_extended_run) g_diag[diag_slot].extended_cisd_passes++;
         if(full_run_valid)
           {
         if(is_extended_run) g_diag[diag_slot].extended_valid_sequences++;
         for(int full_start=0;full_start<=observed_manip_run-2;full_start++)
           {
            g_diag[diag_slot].full_run_triplets++;
            if(is_extended_run) g_diag[diag_slot].extended_triplets++;
            int full_newest=full_start,full_oldest=full_start+2;
            bool beyond_cap=(full_oldest>nmanip);
            if(beyond_cap) g_diag[diag_slot].full_run_beyond_cap_triplets++;
            double full_low=0.0,full_high=0.0;
            bool full_gap=(direction>0
                           ? m5[full_newest].low>m5[full_oldest].high
                           : m5[full_newest].high<m5[full_oldest].low);
            if(!full_gap) continue;
            g_diag[diag_slot].full_run_active_gaps++;
            if(is_extended_run) g_diag[diag_slot].extended_active_gaps++;
            if(beyond_cap) g_diag[diag_slot].full_run_beyond_cap_active_gaps++;
            if(direction>0)
              { full_low=m5[full_oldest].high; full_high=m5[full_newest].low; }
            else
              { full_low=m5[full_newest].high; full_high=m5[full_oldest].low; }
            bool full_mitigated=false;
            for(int full_later=full_start-1;full_later>=0;full_later--)
              {
               if(m5[full_later].low<=full_high && m5[full_later].high>=full_low)
                 { full_mitigated=true; break; }
              }
            if(full_mitigated)
              {
               g_diag[diag_slot].full_run_mitigated++;
               if(is_extended_run) g_diag[diag_slot].extended_mitigated++;
               continue;
              }
            double full_size_ratio=(full_high-full_low)/atr;
            if(full_size_ratio<MinFVG_ATR_Ratio)
              {
               g_diag[diag_slot].full_run_size_rejects++;
               if(is_extended_run) g_diag[diag_slot].extended_size_rejects++;
               continue;
              }
            double full_distance=0.0;
            if(full_entry<full_low) full_distance=full_low-full_entry;
            else if(full_entry>full_high) full_distance=full_entry-full_high;
            double full_tolerance=1e-12*MathMax(1.0,MathMax(MathAbs(full_entry),atr));
            if(full_distance>MaxAdjacentATRMultiplier*atr+full_tolerance)
              {
               g_diag[diag_slot].full_run_adjacency_rejects++;
               if(is_extended_run) g_diag[diag_slot].extended_adjacency_rejects++;
               continue;
              }
            g_diag[diag_slot].full_run_eligible++;
            if(is_extended_run) g_diag[diag_slot].extended_eligible++;
            if(beyond_cap) g_diag[diag_slot].full_run_beyond_cap_eligible++;
           }
           }
        }

      int first= nmanip;
      double sweep=direction>0 ? m5[1].low : m5[1].high;
      for(int k=1;k<=nmanip;k++)
        {
         if(direction>0) sweep=MathMin(sweep,m5[k].low);
         else sweep=MathMax(sweep,m5[k].high);
        }
      double prior_swing=0.0;
      if(!FindLatestSwing(m5,RATES_M5,direction<0,prior_swing,nmanip+2))
        { if(diag_slot>=0) g_diag[diag_slot].structure_rejects++; continue; }
      if(diag_slot>=0) g_diag[diag_slot].structure_passes++;
      bool swept=(direction>0 ? sweep<prior_swing : sweep>prior_swing);
      if(!swept)
        { if(diag_slot>=0) g_diag[diag_slot].sweep_rejects++; continue; }
      if(diag_slot>=0) g_diag[diag_slot].sweep_passes++;
      bool cisd=(direction>0 ? m5[0].close>m5[first].open : m5[0].close<m5[first].open);
      if(!cisd)
        { if(diag_slot>=0) g_diag[diag_slot].cisd_rejects++; continue; }
      if(diag_slot>=0) g_diag[diag_slot].cisd_passes++;

      // Preserve each candle separately; terminal log lines can truncate long sequences.
      if(diag_slot>=0)
        {
         PrintFormat("CISD_SEQUENCE_AUDIT symbol=%s dir=%s nmanip=%d first_manip_index=%d first_manip_time=%s cisd_time=%s entry_anchor=%.8f sweep=%.8f prior_swing=%.8f",
                     symbol,(direction>0 ? "LONG" : "SHORT"),nmanip,first,
                     TimeToString(m5[first].time,TIME_DATE|TIME_MINUTES),
                     TimeToString(m5[0].time,TIME_DATE|TIME_MINUTES),
                     m5[first].open,sweep,prior_swing);
         for(int seq=first;seq>=0;seq--)
           {
            PrintFormat("CISD_SEQUENCE_BAR symbol=%s dir=%s nmanip=%d series_index=%d time=%s open=%.8f high=%.8f low=%.8f close=%.8f",
                        symbol,(direction>0 ? "LONG" : "SHORT"),nmanip,seq,
                        TimeToString(m5[seq].time,TIME_DATE|TIME_MINUTES),
                        m5[seq].open,m5[seq].high,m5[seq].low,m5[seq].close);
           }
        }
      double manip_open=m5[first].open;
      double entry=manip_open;
      ENUM_CISD_ENTRY_MODE mode=EntryModeForSymbol(symbol);
      if(mode==MODE_50_MIDPOINT)
         entry=(manip_open+sweep)/2.0;

      // Scan every triplet in the manipulation-to-CISD sequence.
      // Series index 0 is the newest closed candle (CISD confirmation).
      if(nmanip<2) g_diag[diag_slot].fvg_insufficient_sequence++;
      else g_diag[diag_slot].fvg_triplets_scanned+=(nmanip-1);
      bool fvg_found=false;
      double fvg_low=0.0,fvg_high=0.0,fvg_ratio=0.0;
      double best_fvg_distance=DBL_MAX;
      for(int start=0;start<=nmanip-2;start++)
        {
         int newest=start,oldest=start+2;
         double candidate_low=0.0,candidate_high=0.0;
         bool candidate_gap=(direction>0
                             ? m5[newest].low>m5[oldest].high
                             : m5[newest].high<m5[oldest].low);
         // Evaluate both directional definitions independently on the same
         // chronological triplet, then select only the active signal direction.
         double bullish_gap_delta=m5[newest].low-m5[oldest].high;
         double bearish_gap_delta=m5[oldest].low-m5[newest].high;
         double gap_delta=(direction>0 ? bullish_gap_delta : bearish_gap_delta);
         if(diag_slot>=0)
           {
            if(bullish_gap_delta>0.0) g_diag[diag_slot].fvg_bullish_gap_candidates++;
            if(bearish_gap_delta>0.0) g_diag[diag_slot].fvg_bearish_gap_candidates++;
            bool opposite_gap=(!candidate_gap &&
                               (direction>0 ? bearish_gap_delta>0.0 : bullish_gap_delta>0.0));
            if(opposite_gap) g_diag[diag_slot].fvg_opposite_direction_candidates++;
            // Track the smallest active-direction geometry deficit among triplets
            // that do not form a gap. A true active gap has no geometry deficit.
            if(gap_delta<=0.0)
              {
               double active_shortfall=-gap_delta;
               if(!g_diag[diag_slot].fvg_has_active_shortfall ||
                  active_shortfall<g_diag[diag_slot].fvg_closest_gap_shortfall)
                 {
                  g_diag[diag_slot].fvg_has_active_shortfall=true;
                  g_diag[diag_slot].fvg_closest_gap_shortfall=active_shortfall;
                  g_diag[diag_slot].fvg_closest_gap_shortfall_atr=active_shortfall/atr;
                 }
              }
            g_diag[diag_slot].fvg_triplet_debug_samples++;
            PrintFormat("CISD_FVG_TRIPLET symbol=%s dir=%s nmanip=%d start=%d oldest=%s newest=%s bull_delta=%.8f bear_delta=%.8f active_delta=%.8f active_gap=%s",
                        symbol,(direction>0 ? "LONG" : "SHORT"),nmanip,start,
                        TimeToString(m5[oldest].time,TIME_DATE|TIME_MINUTES),
                        TimeToString(m5[newest].time,TIME_DATE|TIME_MINUTES),
                        bullish_gap_delta,bearish_gap_delta,gap_delta,
                        (candidate_gap ? "true" : "false"));
            // Preserve exact candle geometry for opposite-direction examples.
            if(opposite_gap && g_diag[diag_slot].fvg_opposite_debug_samples<12)
              {
               g_diag[diag_slot].fvg_opposite_debug_samples++;
               int middle=start+1;
               PrintFormat("CISD_FVG_OPPOSITE_AUDIT symbol=%s active_dir=%s nmanip=%d oldest_time=%s oldest_o=%.8f oldest_h=%.8f oldest_l=%.8f oldest_c=%.8f middle_time=%s middle_o=%.8f middle_h=%.8f middle_l=%.8f middle_c=%.8f newest_time=%s newest_o=%.8f newest_h=%.8f newest_l=%.8f newest_c=%.8f bull_delta=%.8f bear_delta=%.8f",
                           symbol,(direction>0 ? "LONG" : "SHORT"),nmanip,
                           TimeToString(m5[oldest].time,TIME_DATE|TIME_MINUTES),
                           m5[oldest].open,m5[oldest].high,m5[oldest].low,m5[oldest].close,
                           TimeToString(m5[middle].time,TIME_DATE|TIME_MINUTES),
                           m5[middle].open,m5[middle].high,m5[middle].low,m5[middle].close,
                           TimeToString(m5[newest].time,TIME_DATE|TIME_MINUTES),
                           m5[newest].open,m5[newest].high,m5[newest].low,m5[newest].close,
                           bullish_gap_delta,bearish_gap_delta);
              }
           }
         if(!candidate_gap) continue;
         g_diag[diag_slot].fvg_raw_gap_candidates++;
         if(direction>0)
           { candidate_low=m5[oldest].high; candidate_high=m5[newest].low; }
         else
           { candidate_low=m5[newest].high; candidate_high=m5[oldest].low; }
         // Reject gaps touched by any later candle before CISD confirmation.
         bool mitigated=false;
         for(int later=start-1;later>=0;later--)
           {
            if(m5[later].low<=candidate_high && m5[later].high>=candidate_low)
              { mitigated=true; break; }
           }
         if(mitigated)
           { g_diag[diag_slot].fvg_mitigated_rejects++; continue; }
         double candidate_size=candidate_high-candidate_low;
         double candidate_ratio=candidate_size/atr;
         if(candidate_ratio<MinFVG_ATR_Ratio)
           { g_diag[diag_slot].fvg_size_rejects++; continue; }
         double distance=0.0;
         if(entry<candidate_low) distance=candidate_low-entry;
         else if(entry>candidate_high) distance=entry-candidate_high;
         double distance_tolerance=1e-12*MathMax(1.0,MathMax(MathAbs(entry),atr));
         if(distance>MaxAdjacentATRMultiplier*atr+distance_tolerance)
           { g_diag[diag_slot].fvg_adjacency_rejects++; continue; }
         g_diag[diag_slot].fvg_eligible_candidates++;
         // Newest-first iteration preserves the latest gap when distances tie.
         if(!fvg_found || distance<best_fvg_distance)
           {
            fvg_found=true; best_fvg_distance=distance;
            fvg_low=candidate_low; fvg_high=candidate_high;
            fvg_ratio=candidate_ratio;
           }
        }
      if(!fvg_found)
        {
         if(diag_slot>=0)
           {
            g_diag[diag_slot].fvg_rejects++;
            g_diag[diag_slot].fvg_pattern_rejects++;
            if(g_diag[diag_slot].fvg_debug_samples<3)
              {
               g_diag[diag_slot].fvg_debug_samples++;
               PrintFormat("CISD_FVG_SEQUENCE_REJECT symbol=%s dir=%s nmanip=%d entry=%.8f atr=%.8f max_adjacent_atr=%.4f",
                           symbol,(direction>0 ? "LONG" : "SHORT"),nmanip,entry,atr,MaxAdjacentATRMultiplier);
              }
           }
         continue;
        }
      if(diag_slot>=0)
        { g_diag[diag_slot].fvg_pattern_passes++; g_diag[diag_slot].fvg_size_passes++; }

      double h1poi=0.0,target=0.0;
      if(!DetectH1Sweep(symbol,direction,h1poi))
        { if(diag_slot>=0) g_diag[diag_slot].h1_rejects++; continue; }
      if(diag_slot>=0) g_diag[diag_slot].h1_passes++;
      if(!GetH4Target(symbol,direction,target,m5[0].time))
        { if(diag_slot>=0) g_diag[diag_slot].h4_rejects++; continue; }
      if(diag_slot>=0) g_diag[diag_slot].h4_passes++;

      double point=SymbolInfoDouble(symbol,SYMBOL_POINT);
      double buffer=SLBufferPoints(symbol)*point;
      double sl=(direction>0 ? sweep-buffer : sweep+buffer);
      MqlTick tick;
      if(!SymbolInfoTick(symbol,tick) || tick.ask<=tick.bid)
        { if(diag_slot>=0) g_diag[diag_slot].market_data_rejects++; continue; }
      double spread_price=tick.ask-tick.bid;
      double structural_risk=MathAbs(entry-sl);
      double net_reward=MathAbs(target-entry)-spread_price;
      double net_risk=structural_risk+spread_price;
      double rr=(net_risk>0.0 ? net_reward/net_risk : 0.0);
      if(net_reward<=0.0 || rr<MinRR)
        { if(diag_slot>=0) g_diag[diag_slot].rr_rejects++; continue; }
      if((direction>0 && entry>=tick.ask) || (direction<0 && entry<=tick.bid))
        { if(diag_slot>=0) g_diag[diag_slot].entry_rejects++; continue; }

      double minutes_left=240.0;
      if(EnableWATSessionFilter)
        {
         datetime now=WATTime();
         MqlDateTime dt;
         TimeToStruct(now,dt);
         minutes_left=(SessionEndHourWAT-dt.hour)*60.0-dt.min;
        }
      double wick=MathAbs(manip_open-sweep);
      double body=MathMax(MathAbs(m5[first].close-m5[first].open),point);
      double probability=EstimateProbability(fvg_ratio,wick/body,
                                               MathAbs(target-m5[0].close)/atr,minutes_left);
      if(probability<MinProbabilityThreshold)
        { if(diag_slot>=0) g_diag[diag_slot].probability_rejects++; continue; }

      s.valid=true;
      if(diag_slot>=0) g_diag[diag_slot].valid_signals++;
      s.direction=direction;
      s.entry=NormalizePrice(symbol,entry);
      s.sl=NormalizePrice(symbol,sl);
      s.tp=NormalizePrice(symbol,target);
      s.fvg_low=fvg_low;
      s.fvg_high=fvg_high;
      s.sweep_extreme=sweep;
      s.probability=probability;
      s.signal_time=m5[0].time;
      g_h1_sweep=h1poi;
      g_cisd_level=manip_open;
      g_fvg_low=fvg_low; g_fvg_high=fvg_high;
      g_visual_time=s.signal_time;
      return true;
     }
   return false;
  }

//+------------------------------------------------------------------+
//| Pending-order lifecycle                                           |
//+------------------------------------------------------------------+
bool HasOurExposure(const string symbol)
  {
   for(int i=PositionsTotal()-1;i>=0;i--)
     {
      ulong t=PositionGetTicket(i);
      if(t>0 && PositionGetString(POSITION_SYMBOL)==symbol &&
         (ulong)PositionGetInteger(POSITION_MAGIC)==MagicNumber) return true;
     }
   for(int j=OrdersTotal()-1;j>=0;j--)
     {
      ulong t=OrderGetTicket(j);
      if(t>0 && OrderGetString(ORDER_SYMBOL)==symbol &&
         (ulong)OrderGetInteger(ORDER_MAGIC)==MagicNumber) return true;
     }
   return false;
  }

void CancelExpiredOrInvalidOrders()
  {
   datetime now=WATTime();
   MqlDateTime dt;
   TimeToStruct(now,dt);
   MqlTick tick;
   for(int i=OrdersTotal()-1;i>=0;i--)
     {
      ulong ticket=OrderGetTicket(i);
      if(ticket==0) continue;
      if((ulong)OrderGetInteger(ORDER_MAGIC)!=MagicNumber) continue;
      string symbol=OrderGetString(ORDER_SYMBOL);
      ENUM_ORDER_TYPE type=(ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
      double tp=OrderGetDouble(ORDER_TP);
      if(!SymbolInfoTick(symbol,tick)) continue;
      bool tp_pre_hit=false;
      if(type==ORDER_TYPE_BUY_LIMIT && tp>0.0 && tick.bid>=tp) tp_pre_hit=true;
      if(type==ORDER_TYPE_SELL_LIMIT && tp>0.0 && tick.ask<=tp) tp_pre_hit=true;
      bool expired=(EnableWATSessionFilter &&
                    (dt.hour>=SessionEndHourWAT || dt.day_of_week==0 || dt.day_of_week==6));
      if(tp_pre_hit || expired)
        {
         if(!trade.OrderDelete(ticket))
            PrintFormat("CISD order delete failed ticket=%I64u retcode=%u error=%d",
                        ticket,trade.ResultRetcode(),GetLastError());
        }
     }
  }

bool PlaceLimitOrder(const string symbol,const SignalData &s)
  {
   int diag_slot=SymbolSlot(symbol);
   MqlTick tick;
   if(!SymbolInfoTick(symbol,tick) || tick.ask<=tick.bid)
     { if(diag_slot>=0) g_diag[diag_slot].market_data_rejects++; return false; }
   double spread_price=tick.ask-tick.bid;
   double structural_risk=MathAbs(s.entry-s.sl);
   double net_reward=MathAbs(s.tp-s.entry)-spread_price;
   double net_risk=structural_risk+spread_price;
   if(net_reward<=0.0 || net_risk<=0.0 || net_reward/net_risk<MinRR)
     {
      if(diag_slot>=0) g_diag[diag_slot].rr_rejects++;
      g_status="SKIP: spread-adjusted RR below minimum";
      return false;
     }
   double risk_money=0.0;
   double lots=CalculateLots(symbol,s.entry,s.sl,spread_price,risk_money);
   g_last_lots=lots;
   g_last_risk_money=risk_money;
   double equity=AccountInfoDouble(ACCOUNT_EQUITY);
   g_last_risk_pct=(equity>0.0 ? 100.0*risk_money/equity : 0.0);
   if(lots<=0.0)
     { if(diag_slot>=0) g_diag[diag_slot].risk_volume_rejects++; g_status="SKIP: risk/volume/portfolio cap"; return false; }

   int stops=(int)SymbolInfoInteger(symbol,SYMBOL_TRADE_STOPS_LEVEL);
   double point=SymbolInfoDouble(symbol,SYMBOL_POINT);
   if(MathAbs(s.entry-s.sl)<stops*point || MathAbs(s.tp-s.entry)<stops*point)
     { if(diag_slot>=0) g_diag[diag_slot].broker_stop_rejects++; g_status="SKIP: broker stops level"; return false; }

   trade.SetExpertMagicNumber(MagicNumber);
   trade.SetDeviationInPoints(DeviationPoints);
   long filling=SymbolInfoInteger(symbol,SYMBOL_FILLING_MODE);
   if((filling & SYMBOL_FILLING_FOK)==SYMBOL_FILLING_FOK)
      trade.SetTypeFilling(ORDER_FILLING_FOK);
   else if((filling & SYMBOL_FILLING_IOC)==SYMBOL_FILLING_IOC)
      trade.SetTypeFilling(ORDER_FILLING_IOC);
   else
      trade.SetTypeFilling(ORDER_FILLING_RETURN);

   // In 24/7 mode, keep pending orders GTC; broker sessions still govern fills.
   // Optional WAT-filter mode retains the legacy session-end expiry.
   datetime expiry_server=0;
   ENUM_ORDER_TYPE_TIME order_time=ORDER_TIME_GTC;
   if(EnableWATSessionFilter)
     {
      datetime cutoff_wat=(datetime)((long)(WATTime()/86400)*86400+SessionEndHourWAT*3600);
      expiry_server=cutoff_wat-3600+BrokerGMTOffset*3600;
      order_time=ORDER_TIME_SPECIFIED;
     }
   bool ok=false;
   if(s.direction>0)
      ok=trade.BuyLimit(lots,s.entry,symbol,s.sl,s.tp,order_time,expiry_server,"CISD BUY");
   else
      ok=trade.SellLimit(lots,s.entry,symbol,s.sl,s.tp,order_time,expiry_server,"CISD SELL");
   if(!ok)
     {
      PrintFormat("CISD pending order failed %s retcode=%u (%s) error=%d",
                  symbol,trade.ResultRetcode(),trade.ResultRetcodeDescription(),GetLastError());
      if(diag_slot>=0) g_diag[diag_slot].order_send_rejects++;
      g_status="ORDER ERROR: "+trade.ResultRetcodeDescription();
      return false;
     }
   if(diag_slot>=0) g_diag[diag_slot].orders_placed++;
   g_status="PENDING "+symbol;
   return true;
  }

//+------------------------------------------------------------------+
//| Chart visuals and dashboard                                       |
//+------------------------------------------------------------------+
void DeleteOldObjects()
  {
   datetime cutoff=TimeCurrent()-MaxLookbackTradingDays*86400;
   int total=ObjectsTotal(0,0,-1);
   for(int i=total-1;i>=0;i--)
     {
      string name=ObjectName(0,i,0,-1);
      if(StringFind(name,OBJ_PREFIX)!=0) continue;
      datetime t=(datetime)ObjectGetInteger(0,name,OBJPROP_TIME);
      if(t>0 && t<cutoff) ObjectDelete(0,name);
     }
  }

void DrawHLine(const string suffix,double price,color clr,const string label)
  {
   if(!EnableChartObjects || price<=0.0) return;
   string name=OBJ_PREFIX+suffix;
   if(ObjectFind(0,name)<0) ObjectCreate(0,name,OBJ_HLINE,0,0,price);
   ObjectSetDouble(0,name,OBJPROP_PRICE,price);
   ObjectSetInteger(0,name,OBJPROP_COLOR,clr);
   ObjectSetInteger(0,name,OBJPROP_STYLE,STYLE_DOT);
   ObjectSetString(0,name,OBJPROP_TEXT,label);
  }

void DrawFVG()
  {
   if(!EnableChartObjects || g_visual_time<=0 || g_fvg_high<=g_fvg_low) return;
   string name=OBJ_PREFIX+"M5_FVG_"+IntegerToString((long)g_visual_time);
   datetime end=g_visual_time+5*60*12;
   if(ObjectFind(0,name)<0)
      ObjectCreate(0,name,OBJ_RECTANGLE,0,g_visual_time,g_fvg_high,end,g_fvg_low);
   ObjectSetInteger(0,name,OBJPROP_COLOR,clrDarkSlateBlue);
   ObjectSetInteger(0,name,OBJPROP_FILL,true);
   ObjectSetInteger(0,name,OBJPROP_BACK,true);
  }

void DrawDashboard()
  {
   if(!EnableDashboard) return;
   double eq=AccountInfoDouble(ACCOUNT_EQUITY);
   double dd=(g_day_start_equity>0.0 ? 100.0*(g_day_start_equity-eq)/g_day_start_equity : 0.0);
   string session=(EnableWATSessionFilter ?
                   (InSession() ? "WAT FILTER ACTIVE" : "OUTSIDE WAT WINDOW") :
                   "24/7 MODE (BROKER HOURS)");
   string text="CISD MASTER EA\n"+
      "Equity: $"+DoubleToString(eq,2)+"\n"+
      "Dynamic lot: "+DoubleToString(g_last_lots,2)+"\n"+
      "Dollar risk: $"+DoubleToString(g_last_risk_money,2)+
      " ("+DoubleToString(g_last_risk_pct,2)+"%)\n"+
      "Trading window: "+session+"\n"+
      "Daily DD: "+DoubleToString(dd,2)+"%\n"+
      "Status: "+g_status;
   string name=OBJ_PREFIX+"DASHBOARD";
   if(ObjectFind(0,name)<0) ObjectCreate(0,name,OBJ_LABEL,0,0,0);
   ObjectSetInteger(0,name,OBJPROP_CORNER,CORNER_LEFT_UPPER);
   ObjectSetInteger(0,name,OBJPROP_XDISTANCE,12);
   ObjectSetInteger(0,name,OBJPROP_YDISTANCE,18);
   ObjectSetInteger(0,name,OBJPROP_COLOR,clrWhite);
   ObjectSetInteger(0,name,OBJPROP_FONTSIZE,9);
   ObjectSetString(0,name,OBJPROP_FONT,"Consolas");
   ObjectSetString(0,name,OBJPROP_TEXT,text);
  }

void RefreshD1Visuals(const string symbol)
  {
   MqlRates d1[];
   if(!CopySeries(symbol,PERIOD_D1,2,d1)) return;
   g_pdh=d1[0].high;
   g_pdl=d1[0].low;
   DrawHLine("PDH",g_pdh,clrTomato,"PDH");
   DrawHLine("PDL",g_pdl,clrDeepSkyBlue,"PDL");
  }

//+------------------------------------------------------------------+
//| Event-driven updates                                              |
//+------------------------------------------------------------------+
int SymbolSlot(const string symbol)
  {
   string symbols[];
   int n=StringSplit(InpAllowedSymbols,',',symbols);
   for(int i=0;i<n && i<MAX_TRACKED_SYMBOLS;i++)
     {
      StringTrimLeft(symbols[i]);
      StringTrimRight(symbols[i]);
      if(symbols[i]==symbol) return i;
     }
   return -1;
  }

void PrintScanDiagnostics(const string symbol,int slot)
  {
   if(slot<0 || slot>=MAX_TRACKED_SYMBOLS) return;
   ScanDiagnostics d=g_diag[slot];
   double spread_avg=(d.spread_samples>0 ? d.spread_ratio_sum/d.spread_samples : 0.0);
   PrintFormat("CISD_SCAN_STAGES symbol=%s manip_pass=%I64d structure_pass=%I64d sweep_pass=%I64d cisd_pass=%I64d fvg_pattern_reject=%I64d fvg_pattern_pass=%I64d fvg_size_reject=%I64d fvg_size_pass=%I64d h1_reject=%I64d h1_pass=%I64d h4_reject=%I64d h4_pass=%I64d",
      symbol,d.manipulation_passes,d.structure_passes,d.sweep_passes,d.cisd_passes,d.fvg_pattern_rejects,d.fvg_pattern_passes,
      d.fvg_size_rejects,d.fvg_size_passes,d.h1_rejects,d.h1_passes,d.h4_rejects,d.h4_passes);
   PrintFormat("CISD_FVG_DIAG symbol=%s insufficient_sequence=%I64d triplets=%I64d active_raw_gaps=%I64d bullish_gaps=%I64d bearish_gaps=%I64d opposite_direction_gaps=%I64d closest_active_shortfall_found=%s closest_active_shortfall=%.8f closest_active_shortfall_atr=%.4f mitigated=%I64d size_reject=%I64d adjacency_reject=%I64d eligible=%I64d",
      symbol,d.fvg_insufficient_sequence,d.fvg_triplets_scanned,d.fvg_raw_gap_candidates,
      d.fvg_bullish_gap_candidates,d.fvg_bearish_gap_candidates,d.fvg_opposite_direction_candidates,
      (d.fvg_has_active_shortfall ? "true" : "false"),
      d.fvg_closest_gap_shortfall,d.fvg_closest_gap_shortfall_atr,
      d.fvg_mitigated_rejects,d.fvg_size_rejects,d.fvg_adjacency_rejects,d.fvg_eligible_candidates);
   PrintFormat("CISD_FVG_FULLRUN_DIAG symbol=%s extended_setups=%I64d structure_reject=%I64d sweep_reject=%I64d cisd_reject=%I64d triplets=%I64d active_gaps=%I64d mitigated=%I64d size_reject=%I64d adjacency_reject=%I64d eligible=%I64d beyond_cap_triplets=%I64d beyond_cap_gaps=%I64d beyond_cap_eligible=%I64d",
      symbol,d.full_run_extended_setups,d.full_run_structure_rejects,d.full_run_sweep_rejects,
      d.full_run_cisd_rejects,d.full_run_triplets,d.full_run_active_gaps,
      d.full_run_mitigated,d.full_run_size_rejects,d.full_run_adjacency_rejects,d.full_run_eligible,
      d.full_run_beyond_cap_triplets,d.full_run_beyond_cap_active_gaps,d.full_run_beyond_cap_eligible);
   PrintFormat("CISD_FVG_EXTENDED_DIAG symbol=%s attempts=%I64d structure_pass=%I64d structure_reject=%I64d sweep_pass=%I64d sweep_reject=%I64d cisd_pass=%I64d cisd_reject=%I64d valid_sequences=%I64d triplets=%I64d active_gaps=%I64d eligible=%I64d",
      symbol,d.full_run_extended_setups,d.extended_structure_passes,d.extended_structure_rejects,
      d.extended_sweep_passes,d.extended_sweep_rejects,d.extended_cisd_passes,d.extended_cisd_rejects,
      d.extended_valid_sequences,d.extended_triplets,d.extended_active_gaps,d.extended_eligible);
   double oldest_margin_avg=(d.extended_anchor_candidates>0 ? d.extended_oldest_margin_sum/d.extended_anchor_candidates : 0.0);
   double newest_open_margin_avg=(d.extended_anchor_candidates>0 ? d.extended_newest_open_margin_sum/d.extended_anchor_candidates : 0.0);
   double newest_close_margin_avg=(d.extended_anchor_candidates>0 ? d.extended_newest_close_margin_sum/d.extended_anchor_candidates : 0.0);
   PrintFormat("CISD_EXTENDED_ANCHOR_DIAG symbol=%s candidates=%I64d oldest_pass=%I64d newest_open_pass=%I64d newest_close_pass=%I64d oldest_avg_margin=%.8f newest_open_avg_margin=%.8f newest_close_avg_margin=%.8f",
      symbol,d.extended_anchor_candidates,d.extended_cisd_passes,d.extended_newest_open_passes,
      d.extended_newest_close_passes,oldest_margin_avg,newest_open_margin_avg,newest_close_margin_avg);
   PrintFormat("CISD_EXTENDED_FVG_GEOMETRY symbol=%s triplets=%I64d bullish_gaps=%I64d bearish_gaps=%I64d active_gaps=%I64d opposite_gaps=%I64d closest_found=%s closest_direction=%s signed_delta=%.8f atr=%.8f shortfall=%.8f shortfall_atr=%.4f",
      symbol,d.extended_geometry_triplets,d.extended_geometry_bullish_gaps,d.extended_geometry_bearish_gaps,
      d.extended_geometry_active_gaps,d.extended_geometry_opposite_gaps,
      (d.extended_geometry_has_shortfall ? "true" : "false"),
      (d.extended_geometry_direction>0 ? "LONG" : "SHORT"),
      d.extended_geometry_signed_delta,d.extended_geometry_atr,
      d.extended_geometry_closest_shortfall,d.extended_geometry_closest_shortfall_atr);
   if(d.extended_geometry_has_shortfall)
     {
      PrintFormat("CISD_EXTENDED_NEAR_GAP_OLDEST symbol=%s direction=%s signed_delta=%.8f atr=%.8f time=%s open=%.8f high=%.8f low=%.8f close=%.8f",
         symbol,(d.extended_geometry_direction>0 ? "LONG" : "SHORT"),
         d.extended_geometry_signed_delta,d.extended_geometry_atr,
         TimeToString(d.extended_geometry_oldest_time,TIME_DATE|TIME_MINUTES),
         d.extended_geometry_oldest_open,d.extended_geometry_oldest_high,
         d.extended_geometry_oldest_low,d.extended_geometry_oldest_close);
      PrintFormat("CISD_EXTENDED_NEAR_GAP_MIDDLE symbol=%s time=%s open=%.8f high=%.8f low=%.8f close=%.8f",
         symbol,TimeToString(d.extended_geometry_middle_time,TIME_DATE|TIME_MINUTES),
         d.extended_geometry_middle_open,d.extended_geometry_middle_high,
         d.extended_geometry_middle_low,d.extended_geometry_middle_close);
      PrintFormat("CISD_EXTENDED_NEAR_GAP_NEWEST symbol=%s time=%s open=%.8f high=%.8f low=%.8f close=%.8f",
         symbol,TimeToString(d.extended_geometry_newest_time,TIME_DATE|TIME_MINUTES),
         d.extended_geometry_newest_open,d.extended_geometry_newest_high,
         d.extended_geometry_newest_low,d.extended_geometry_newest_close);
     }
   PrintFormat("CISD_ANCHOR_FVG_DIAG symbol=%s oldest_candidates=%I64d oldest_triplets=%I64d oldest_gaps=%I64d oldest_mitigated=%I64d oldest_size_reject=%I64d oldest_adjacency_reject=%I64d oldest_eligible=%I64d newest_open_candidates=%I64d newest_open_triplets=%I64d newest_open_gaps=%I64d newest_open_mitigated=%I64d newest_open_size_reject=%I64d newest_open_adjacency_reject=%I64d newest_open_eligible=%I64d newest_close_candidates=%I64d newest_close_triplets=%I64d newest_close_gaps=%I64d newest_close_mitigated=%I64d newest_close_size_reject=%I64d newest_close_adjacency_reject=%I64d newest_close_eligible=%I64d",
      symbol,
      d.oldest_anchor_fvg_candidates,d.oldest_anchor_fvg_triplets,d.oldest_anchor_fvg_gaps,
      d.oldest_anchor_fvg_mitigated,d.oldest_anchor_fvg_size_rejects,d.oldest_anchor_fvg_adjacency_rejects,d.oldest_anchor_fvg_eligible,
      d.newest_open_anchor_fvg_candidates,d.newest_open_anchor_fvg_triplets,d.newest_open_anchor_fvg_gaps,
      d.newest_open_anchor_fvg_mitigated,d.newest_open_anchor_fvg_size_rejects,d.newest_open_anchor_fvg_adjacency_rejects,d.newest_open_anchor_fvg_eligible,
      d.newest_close_anchor_fvg_candidates,d.newest_close_anchor_fvg_triplets,d.newest_close_anchor_fvg_gaps,
      d.newest_close_anchor_fvg_mitigated,d.newest_close_anchor_fvg_size_rejects,d.newest_close_anchor_fvg_adjacency_rejects,d.newest_close_anchor_fvg_eligible);
   PrintFormat("CISD_MANIP_CAP_DIAG symbol=%s configured_max=%d cap_hits=%I64d extra_bars=%I64d max_observed_run=%I64d",
      symbol,ManipulationMaxBars,d.manipulation_cap_hits,d.manipulation_extra_bars,
      d.manipulation_max_observed_run);
   PrintFormat("CISD_SCAN_DIAG symbol=%s bars=%I64d data=%I64d spread_samples=%I64d spread_ratio_avg=%.4f spread_ratio_max=%.4f range=%I64d long_try=%I64d short_try=%I64d long_manip_reject=%I64d short_manip_reject=%I64d manip_total=%I64d structure=%I64d sweep=%I64d cisd=%I64d fvg=%I64d h1=%I64d h4=%I64d rr=%I64d entry=%I64d probability=%I64d valid=%I64d risk_gate=%I64d exposure=%I64d risk_volume=%I64d stops=%I64d send_fail=%I64d placed=%I64d",
      symbol,d.bars_scanned,d.market_data_rejects,d.spread_samples,spread_avg,d.spread_ratio_max,d.range_rejects,
      d.long_attempts,d.short_attempts,d.long_manip_rejects,d.short_manip_rejects,d.manipulation_rejects,d.structure_rejects,d.sweep_rejects,d.cisd_rejects,
      d.fvg_rejects,d.h1_rejects,d.h4_rejects,d.rr_rejects,d.entry_rejects,
      d.probability_rejects,d.valid_signals,d.risk_permission_rejects,
      d.existing_exposure_skips,d.risk_volume_rejects,d.broker_stop_rejects,
      d.order_send_rejects,d.orders_placed);
  }


//+------------------------------------------------------------------+
//| Open Price Engine: Phase 0 broker/session reference audit         |
//| Observational only. No signal, order, risk or execution decisions. |
//+------------------------------------------------------------------+
int LastSundayOfMonth(int year,int month)
  {
   MqlDateTime d;
   ZeroMemory(d);
   d.year=year; d.mon=month+1; d.day=1;
   if(month==12) { d.year=year+1; d.mon=1; }
   datetime first_next=StructToTime(d);
   datetime last_day=first_next-86400;
   MqlDateTime last;
   TimeToStruct(last_day,last);
   return last.day-last.day_of_week;
  }

int NthSundayOfMonth(int year,int month,int nth)
  {
   MqlDateTime d;
   ZeroMemory(d);
   d.year=year; d.mon=month; d.day=1;
   datetime first=StructToTime(d);
   MqlDateTime f;
   TimeToStruct(first,f);
   int first_sunday=1+((7-f.day_of_week)%7);
   return first_sunday+(nth-1)*7;
  }

int OpenPriceZoneOffsetMinutes(datetime utc,const string zone)
  {
   MqlDateTime d;
   TimeToStruct(utc,d);
   if(zone=="Europe/London")
     {
      MqlDateTime a,b;
      ZeroMemory(a); ZeroMemory(b);
      a.year=d.year; a.mon=3; a.day=LastSundayOfMonth(d.year,3); a.hour=1;
      b.year=d.year; b.mon=10; b.day=LastSundayOfMonth(d.year,10); b.hour=1;
      datetime start=StructToTime(a),finish=StructToTime(b);
      return (utc>=start && utc<finish) ? 60 : 0;
     }
   if(zone=="America/New_York")
     {
      MqlDateTime a,b;
      ZeroMemory(a); ZeroMemory(b);
      a.year=d.year; a.mon=3; a.day=NthSundayOfMonth(d.year,3,2); a.hour=7;
      b.year=d.year; b.mon=11; b.day=NthSundayOfMonth(d.year,11,1); b.hour=6;
      datetime start=StructToTime(a),finish=StructToTime(b);
      return (utc>=start && utc<finish) ? -240 : -300;
     }
   if(zone=="Asia/Tokyo") return 540;
   return 0;
  }

datetime OpenPriceSessionBoundaryUTC(datetime asof_utc,const string zone,int hour_local)
  {
   int offset=OpenPriceZoneOffsetMinutes(asof_utc,zone);
   datetime local_now=asof_utc+offset*60;
   MqlDateTime d;
   TimeToStruct(local_now,d);
   d.hour=hour_local; d.min=0; d.sec=0;
   datetime local_boundary=StructToTime(d);
   datetime utc_boundary=local_boundary-offset*60;
   // Re-evaluate the offset at the boundary itself (important around DST dates).
   int boundary_offset=OpenPriceZoneOffsetMinutes(utc_boundary,zone);
   return local_boundary-boundary_offset*60;
  }

bool FindOpenPriceSessionLevel(const MqlRates &bars[],int count,datetime asof_utc,
                               const string zone,int hour_local,double &price,
                               datetime &level_utc,string &status)
  {
   price=0.0; level_utc=0; status="MISSING";
   datetime boundary=OpenPriceSessionBoundaryUTC(asof_utc,zone,hour_local);
   if(asof_utc<boundary) { status="NOT_YET_OPEN"; return false; }
   datetime deadline=boundary+OpenPriceSessionMaxDelayMinutes*60;
   bool found=false;
   // CopyRates series arrays are newest-first; walk oldest-to-newest.
   for(int i=count-1;i>=0;i--)
     {
      datetime bar_utc=bars[i].time-BrokerGMTOffset*3600;
      if(bar_utc<boundary || bar_utc>deadline || bar_utc>asof_utc) continue;
      price=bars[i].open;
      level_utc=bar_utc;
      found=true;
      break;
     }
   if(found) status="AVAILABLE";
   else if(asof_utc<=deadline) status="WAITING_FOR_FIRST_BAR";
   else status="MISSING_OR_LATE";
   return found;
  }

void AuditOpenPriceReferences(const string symbol)
  {
   if(!EnableOpenPriceDiagnostics) return;
   datetime signal_open=iTime(symbol,PERIOD_M5,1);
   if(signal_open<=0) return;
   datetime asof_utc=signal_open+PeriodSeconds(PERIOD_M5)-BrokerGMTOffset*3600;

   MqlRates d1[],w1[],m5[];
   ArraySetAsSeries(d1,true); ArraySetAsSeries(w1,true); ArraySetAsSeries(m5,true);
   int nd=CopyRates(symbol,PERIOD_D1,0,2,d1);
   int nw=CopyRates(symbol,PERIOD_W1,0,2,w1);
   int nm=CopyRates(symbol,PERIOD_M5,0,600,m5);

   double daily=0.0,weekly=0.0;
   datetime daily_utc=0,weekly_utc=0;
   string daily_status="MISSING",weekly_status="MISSING";
   if(nd>0)
     {
      daily=d1[0].open;
      daily_utc=d1[0].time-BrokerGMTOffset*3600;
      daily_status=(asof_utc<daily_utc ? "NOT_YET_OPEN" : "AVAILABLE");
      if(asof_utc>=daily_utc+86400) { daily=0.0; daily_status="STALE"; }
     }
   if(nw>0)
     {
      weekly=w1[0].open;
      weekly_utc=w1[0].time-BrokerGMTOffset*3600;
      weekly_status=(asof_utc<weekly_utc ? "NOT_YET_OPEN" : "AVAILABLE");
      datetime weekly_expiry=weekly_utc+7*86400;
      if(asof_utc>=weekly_expiry+86400) { weekly=0.0; weekly_status="STALE"; }
      else if(asof_utc>=weekly_expiry) weekly_status="ROLLOVER_GRACE";
     }

   // Explicitly labelled UTC-day approximation only when broker D1 is unavailable.
   if(daily<=0.0 && nm>0)
     {
      MqlDateTime day;
      TimeToStruct(asof_utc,day);
      int day_key=day.year*10000+day.mon*100+day.day;
      for(int i=nm-1;i>=0;i--)
        {
         datetime bar_utc=m5[i].time-BrokerGMTOffset*3600;
         MqlDateTime bd;
         TimeToStruct(bar_utc,bd);
         if(bd.year*10000+bd.mon*100+bd.day==day_key && bar_utc<=asof_utc)
           {
            daily=m5[i].open; daily_utc=bar_utc;
            daily_status="M5_UTC_DAY_FALLBACK";
            break;
           }
        }
     }

   double ny_midnight=0.0,asia=0.0,london=0.0,new_york=0.0;
   datetime ny_time=0,asia_time=0,london_time=0,new_york_time=0;
   string ny_status="NO_M5_DATA",asia_status="NO_M5_DATA";
   string london_status="NO_M5_DATA",new_york_status="NO_M5_DATA";
   if(nm>0)
     {
      FindOpenPriceSessionLevel(m5,nm,asof_utc,"America/New_York",0,
                                ny_midnight,ny_time,ny_status);
      FindOpenPriceSessionLevel(m5,nm,asof_utc,"Asia/Tokyo",0,
                                asia,asia_time,asia_status);
      FindOpenPriceSessionLevel(m5,nm,asof_utc,"Europe/London",8,
                                london,london_time,london_status);
      FindOpenPriceSessionLevel(m5,nm,asof_utc,"America/New_York",8,
                                new_york,new_york_time,new_york_status);
     }

   PrintFormat("CISD_OPEN_PRICE_AUDIT symbol=%s asof_utc=%s broker_gmt_offset=%d d1=%.8f d1_time=%s d1_status=%s w1=%.8f w1_time=%s w1_status=%s ny_midnight=%.8f ny_status=%s asia=%.8f asia_status=%s london=%.8f london_status=%s new_york=%.8f new_york_status=%s m5_copied=%d",
      symbol,TimeToString(asof_utc,TIME_DATE|TIME_MINUTES),BrokerGMTOffset,
      daily,TimeToString(daily_utc,TIME_DATE|TIME_MINUTES),daily_status,
      weekly,TimeToString(weekly_utc,TIME_DATE|TIME_MINUTES),weekly_status,
      ny_midnight,ny_status,asia,asia_status,london,london_status,
      new_york,new_york_status,nm);
  }

void ProcessSymbol(const string symbol)
  {
   if(!SymbolSelect(symbol,true)) return;
   if(!SymbolAllowed(symbol)) return;
   int slot=SymbolSlot(symbol);
   if(slot<0) return;

   if(IsNewClosedBar(symbol,PERIOD_D1,g_last_d1[slot]))
      RefreshD1Visuals(symbol);
   if(IsNewClosedBar(symbol,PERIOD_H4,g_last_h4[slot]))
     {
      MqlRates h4[];
      if(CopySeries(symbol,PERIOD_H4,H4TargetLookbackBars,h4))
        {
         double hi=0.0,lo=0.0;
         if(FindLatestSwing(h4,H4TargetLookbackBars,true,hi)) DrawHLine("H4_SWING_HIGH",hi,clrOrange,"H4 swing high");
         if(FindLatestSwing(h4,H4TargetLookbackBars,false,lo)) DrawHLine("H4_SWING_LOW",lo,clrAqua,"H4 swing low");
        }
     }
   if(IsNewClosedBar(symbol,PERIOD_H1,g_last_h1[slot]))
     {
      double poi=0.0;
      if(DetectH1Sweep(symbol,1,poi) || DetectH1Sweep(symbol,-1,poi))
         DrawHLine("H1_SWEEP",poi,clrGold,"H1 liquidity sweep");
     }
   if(IsNewClosedBar(symbol,PERIOD_M5,g_last_m5[slot]))
     {
      g_diag[slot].bars_scanned++;
      if(g_diag[slot].bars_scanned==1 || g_diag[slot].bars_scanned%288==0)
         PrintScanDiagnostics(symbol,slot);
      if(!RiskPermission())
        { g_diag[slot].risk_permission_rejects++; return; }
      if(HasOurExposure(symbol))
        { g_diag[slot].existing_exposure_skips++; g_status="WAIT: existing exposure"; return; }
      SignalData signal;
      if(DetectSignal(symbol,signal))
        {
         DrawHLine("M5_CISD",g_cisd_level,clrLime,"M5 CISD");
         DrawFVG();
         PlaceLimitOrder(symbol,signal);
        }
      else g_status="SCANNING: no valid closed-bar setup";
     }
  }

void ProcessAllSymbols()
  {
   string symbols[];
   int n=StringSplit(InpAllowedSymbols,',',symbols);
   for(int i=0;i<n;i++)
     {
      StringTrimLeft(symbols[i]); StringTrimRight(symbols[i]);
      if(symbols[i]!="") ProcessSymbol(symbols[i]);
     }
  }

int OnInit()
  {
   PrintFormat("CISD_DIAG_INIT symbols=%s timer_seconds=%d wat_filter=%s magic=%I64u",
               InpAllowedSymbols,MathMax(1,TimerSeconds),
               (EnableWATSessionFilter ? "true" : "false"),MagicNumber);
   trade.SetExpertMagicNumber(MagicNumber);
   InitializeRiskState();
   EventSetTimer(MathMax(1,TimerSeconds));
   g_status="READY: closed-bar monitoring";
   ProcessAllSymbols();
   DrawDashboard();
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   string symbols[];
   int n=StringSplit(InpAllowedSymbols,',',symbols);
   for(int i=0;i<n;i++)
     {
      StringTrimLeft(symbols[i]); StringTrimRight(symbols[i]);
      int slot=SymbolSlot(symbols[i]);
      if(slot>=0) PrintScanDiagnostics(symbols[i],slot);
     }
   PrintFormat("CISD_DIAG_DEINIT timer_calls=%I64d reason=%d",g_timer_calls,reason);
   // Keep historical structure objects; remove only the live dashboard.
   ObjectDelete(0,OBJ_PREFIX+"DASHBOARD");
  }

void OnTimer()
  {
   g_timer_calls++;
   RefreshCircuitBreakers();
   CancelExpiredOrInvalidOrders();
   ProcessAllSymbols();
   DeleteOldObjects();
   DrawDashboard();
   ChartRedraw(0);
  }

void OnTick()
  {
   // Tick handler only services order invalidation; signal logic is closed-bar only.
   CancelExpiredOrInvalidOrders();
  }
//+------------------------------------------------------------------+
