#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FOREX INTRADAY SCREENER  -  EURUSD, GBPUSD, XAUUSD
====================================================
Run manually (double-click "Run Forex Screener.bat") at any time of day.
Produces:  output/forex_dashboard.html   and   output/forex_screener_latest.csv
(plus a time-stamped copy of both in output/history/).

Modes are picked from the clock (London / New York time, shown in IST):
  PLAN      before 07:00 London  -> levels for the London and New York sessions
  LIVE      07:00 London .. 17:00 New York -> status + "Action now"
  NEXT DAY  after 17:00 New York, or weekend -> plan for the next trading day

Educational tool only - NOT investment advice. You place and manage every trade yourself.

Command line (optional):
  python forex_screener.py                 normal run (MT5 data)
  python forex_screener.py --sim           simulated data (for testing only)
  python forex_screener.py --now "2026-11-27 14:05"   pretend the IST clock is this (testing)
  python forex_screener.py --no-open       don't open the browser
"""

# =============================================================================
# ================================  CONFIG  ===================================
# =============================================================================
# ---- Account / risk ---------------------------------------------------------
ACCOUNT_SIZE = 2500.0            # USD. Prop account size (The5%ers 2.5K)
RISK_BASE = "config"             # "config" = risk % of ACCOUNT_SIZE ; "balance" = % of live MT5 balance
RISK_PER_TRADE_USD = None        # None = no $ risk rule: Lots/Risk/Reward are shown for the minimum lot (0.01); you size yourself
DAILY_MAX_LOSS_USD = None        # None = no daily loss limit
RISK_PER_TRADE_PCT = None        # e.g. 0.5 to size by % of ACCOUNT_SIZE (only if RISK_PER_TRADE_USD is None)
DAILY_MAX_LOSS_PCT = None        # e.g. 1.0 for a daily stop as % of ACCOUNT_SIZE
MAX_TRADES_PER_DAY = None         # None = no limit on trades per day
STOP_AFTER_CONSECUTIVE_LOSSES = None   # None = no "stop after N losses in a row" rule
# Round-turn commission, read from your own The5%ers trade history (Nov 2026):
#   EURUSD / GBPUSD: $4.00 per 1.00 lot  (0.06 lot -> $0.24, 0.25 lot -> $1.00)
#   XAUUSD: 0.002% of the trade's value  (0.01 lot @ $3,636 -> $0.08, 0.05 lot @ $3,620 -> $0.36) ~ $8 per lot at $4,000
COMMISSION = {"EURUSD": ("per_lot", 4.0), "GBPUSD": ("per_lot", 4.0), "XAUUSD": ("pct_of_value", 0.002)}


def variant_name(stop_mode="range", rr=2.0, max_hold=None, be_at=None, atr_k=1.0):
    sname = f"{atr_k:g}x ATR stop" if stop_mode == "atr" else f"{stop_mode} stop"
    v = f"{sname} · {rr:g}R · " + ("hold to session end" if not max_hold else f"max {max_hold / 60:g}h")
    return v + (f" · BE at {be_at:g}R" if be_at else "")


def risk_per_trade_usd(account=None):
    if RISK_PER_TRADE_USD:
        return RISK_PER_TRADE_USD
    return (account or ACCOUNT_SIZE) * RISK_PER_TRADE_PCT / 100 if RISK_PER_TRADE_PCT else None


def daily_max_loss_usd(account=None):
    if DAILY_MAX_LOSS_USD:
        return DAILY_MAX_LOSS_USD
    return (account or ACCOUNT_SIZE) * DAILY_MAX_LOSS_PCT / 100 if DAILY_MAX_LOSS_PCT else None


def commission_per_lot(sym, price):
    kind, v = COMMISSION.get(sym, ("per_lot", 0.0))
    if kind == "pct_of_value":
        return INSTRUMENTS_CONTRACT.get(sym, 100) * price * v / 100
    return v


INSTRUMENTS_CONTRACT = {"EURUSD": 100000, "GBPUSD": 100000, "XAUUSD": 100}
MARGIN_USE_MAX = 0.50            # never let one position use more than 50% of free margin (leverage cap below)

# ---- Data -------------------------------------------------------------------
DATA_SOURCE = "MT5"              # "MT5" (your terminal must be open & logged in), "TWELVEDATA" (free cloud feed) or "SIM" (fake data, testing)
TWELVEDATA_SYMBOLS = {"EURUSD": "EUR/USD", "GBPUSD": "GBP/USD", "XAUUSD": "XAU/USD"}
TWELVEDATA_KEY_ENV = "TWELVEDATA_API_KEY"   # API key is read from this environment variable (GitHub secret) or twelvedata_key.txt
MT5_TERMINAL_PATH = None         # e.g. r"C:\Program Files\The5ers MetaTrader 5\terminal64.exe" ; None = auto
MT5_LOGIN = None                 # leave None to use the account already logged in to the terminal
MT5_PASSWORD = None
MT5_SERVER = None
SERVER_TIME_MODE = "auto"        # "auto", "NY+7" (GMT+2/+3 servers), or a fixed number of hours e.g. 2
LOOKBACK_DAYS = 45               # M5 history loaded for ATR / EMA / activity averages

DXY_SOURCE = "auto"              # "auto" (yfinance DX-Y.NYB, else synthetic DXY from MT5 pairs), "yfinance", "synthetic", "off"
GOLD_DXY_MIN_CORR = -0.20        # gold uses the DXY flag only if its daily-return correlation with DXY is below this

# ---- Instruments ------------------------------------------------------------
# pip = the price step we call "1 pip". For gold we use $0.10 = 1 pip (common MT5 convention).
# contract = units per 1.00 lot. All three are quoted in USD, so $ per 1.0 price move per lot = contract.
INSTRUMENTS = {
    "EURUSD": dict(mt5=["EURUSD", "EURUSD.", "EURUSDm", "EURUSD.raw"], tv="OANDA:EURUSD", pip=0.0001,
                   contract=100000, min_lot=0.01, lot_step=0.01, leverage=100, digits=5,
                   atr_pct_band=(0.25, 1.50), currencies=["EUR", "USD"], dxy_rel=-1, fallback_spread=0.00008),
    "GBPUSD": dict(mt5=["GBPUSD", "GBPUSD.", "GBPUSDm", "GBPUSD.raw"], tv="OANDA:GBPUSD", pip=0.0001,
                   contract=100000, min_lot=0.01, lot_step=0.01, leverage=100, digits=5,
                   atr_pct_band=(0.25, 1.60), currencies=["GBP", "USD"], dxy_rel=-1, fallback_spread=0.00012),
    "XAUUSD": dict(mt5=["XAUUSD", "XAUUSD.", "XAUUSDm", "GOLD", "XAUUSD.raw"], tv="OANDA:XAUUSD", pip=0.10,
                   contract=100, min_lot=0.01, lot_step=0.01, leverage=30, digits=2,
                   atr_pct_band=(0.50, 4.00), currencies=["USD"], dxy_rel=-1, fallback_spread=0.25),
}

# ---- Setups (times are LOCAL to the session's city; DST handled automatically) ----
# range  = the "opening range" window;  entry = when a breakout close may trigger an entry;
# entry_delay_min = no entries in the first N minutes of the entry window;  exit = flat by this time.
SETUPS = {
    "ASIA_BO":   dict(name="Asian range breakout (London)", tz="Europe/London",
                      range=("00:00", "07:00"), entry=("07:00", "11:00"), entry_delay_min=15, exit="16:00"),
    "ASIA_EARLY": dict(name="Early-Asia breakout (Tokyo range)", tz="Europe/London",
                      range=("00:00", "03:00"), entry=("03:00", "06:30"), entry_delay_min=0, exit="16:00"),
    "LDN_ORB":   dict(name="London 30-min ORB", tz="Europe/London",
                      range=("08:00", "08:30"), entry=("08:30", "11:30"), entry_delay_min=0, exit="16:00"),
    "NY_ORB":    dict(name="New York 30-min ORB (08:00 NY)", tz="America/New_York",
                      range=("08:00", "08:30"), entry=("08:30", "11:30"), entry_delay_min=0, exit="16:00"),
    "NY_ORB930": dict(name="New York 30-min ORB (09:30 NY)", tz="America/New_York",
                      range=("09:30", "10:00"), entry=("10:00", "12:30"), entry_delay_min=0, exit="16:00"),
}
SCREEN_SETUPS = ["ASIA_BO", "LDN_ORB", "NY_ORB"]     # setups shown in the details table

# ---- YOUR TRADING PLAN (what the simple dashboard cards show) ----------------
# Each entry = one card. stop_mode "range"/"mid", rr = target in R, max_hold = minutes (None = hold to setup exit),
# be_at = move stop to entry once price is this many R in profit (None = never move the stop).
USE_PLAN = True
PLAN = {
    "EURUSD": [  # Asian range breakout, longer hold (to 16:00 London = 21:30 IST winter). ASIA_EARLY removed: -0.07R in back-test
        # dict(setup="ASIA_EARLY", stop_mode="range", rr=2.0, max_hold=None, be_at=None),   # entries 08:30-12:00 IST
        dict(setup="ASIA_BO",    stop_mode="range", rr=1.0, max_hold=None, be_at=None),   # entries 12:45-16:30 IST
    ],
    "XAUUSD": [
        # early Asia (Tokyo range), 1:1, held to the London close: +0.156R, 57% wins, held-out +0.197R
        dict(setup="ASIA_EARLY", stop_mode="range", rr=1.0, max_hold=None, be_at=None),  # entries 08:30-12:00 IST
        # New York session, short hold: +0.10R on all signals, held-out +0.085R
        dict(setup="NY_ORB", stop_mode="mid", rr=2.0, max_hold=150, be_at=None),          # entries 19:00-22:00 IST, mid stop, 2R, max 2.5 h
    ],
}
BE_AT_R = None                    # default for setups outside the plan
PRIMARY_SETUP = {"EURUSD": "ASIA_BO", "GBPUSD": "ASIA_BO", "XAUUSD": "NY_ORB"}   # defaults until backtested
AUTO_PRIMARY_FROM_BACKTEST = True     # if output/backtest_results.json exists, use its best setup per symbol
BACKTEST_MIN_TRADES = 30              # ...but only if it had at least this many trades,
MIN_EDGE_R = 0.10                     # expectancy of at least +0.10R, and a positive held-out (last third) result.
                                      # Symbols that fail are marked "no tested edge - watch only".
UNPROVEN = set()
BT_TABLE = {}                         # every back-test row: "SYM|SETUP|variant" -> stats
SYMBOL_PARAMS = {}                    # filled from the back-test: stop_mode / rr / max_hold per symbol

# ---- Entry / stop / target rules -------------------------------------------
BUFFER_M15_ATR_FRAC = 0.10       # breakout buffer = spread + 0.10 x M15 ATR
MAX_STOP_DAILY_ATR_FRAC = 0.35   # SKIP if the stop distance is more than 35% of the daily ATR
MIN_RANGE_DAILY_ATR_FRAC = 0.10  # flag ranges narrower than 10% of daily ATR (fake-outs likely)
REWARD_RISK = 1.0                # target = 1R (1:1 risk:reward)
STOP_MODE = "range"              # "range" = stop at the other side of the range ; "mid" = stop at the range midpoint (half the size)
MAX_HOLD_MIN = None              # no time limit: trades run until stop, target or the setup exit time. Set e.g. 150 for a 2.5 h cap
# If output/backtest_results.json has a passing result, its stop mode / target / hold time are used for that symbol.
CHASE_LIMIT_R = 0.5              # if price is already > 0.5R past the trigger, don't chase - wait for pullback
USE_PULLBACK = True              # fallback: retest of broken range edge / 20 EMA
PULLBACK_STOP_M15_ATR = 1.0      # pullback stop = retest level -/+ 1.0 x M15 ATR (and spread)
REQUIRE_EMA_ALIGN = True         # only take breakouts in the direction of the M15 20/50 EMA trend (or when trend is mixed)
EMA_FAST, EMA_SLOW, ATR_PERIOD = 20, 50, 14
ACTIVITY_LOOKBACK_DAYS = 20      # "Activity" = today's range so far / average range at the same time of day

# ---- News -------------------------------------------------------------------
NEWS_AUTO = True                 # read the free ForexFactory weekly calendar (cached 60 min)
NEWS_IMPACTS = ["High"]          # add "Medium" for more warnings
NEWS_BUFFER_MIN = 30             # warn if an event is within 30 min of the entry window
NEWS_TODAY = None                # manual override: None, "yes" or "no"
NEWS_MANUAL = []                 # e.g. [("19:00", "USD", "Non-Farm Payrolls")]  (IST times, for the trading day)
                                 # you can also put lines like  "19:00 USD Non-Farm Payrolls"  in news.txt

OPEN_BROWSER = True

# ---- Email (used only by "Run Forex Screener - Email.bat", i.e. the --email option) ----
EMAIL_FROM = "savintambe@gmail.com"
EMAIL_TO = "sawintambe@rediffmail.com"          # several: "a@x.com, b@y.com"
EMAIL_SMTP_HOST, EMAIL_SMTP_PORT = "smtp.gmail.com", 465
EMAIL_SETTINGS_FILE = "email_settings.ini"       # holds the Gmail APP PASSWORD - keep this file private
# =============================================================================
# ============================  END OF CONFIG  ================================
# =============================================================================

import argparse
import csv
import html
import json
import math
import os
import re
import shutil
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, date

try:
    from zoneinfo import ZoneInfo
    LDN = ZoneInfo("Europe/London")
    NY = ZoneInfo("America/New_York")
    IST = ZoneInfo("Asia/Kolkata")
except Exception:  # Windows without tzdata
    print("ERROR: time-zone data missing. Run:  pip install tzdata")
    raise

import numpy as np
import pandas as pd

UTC = timezone.utc
HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "output")
TZ = {"Europe/London": LDN, "America/New_York": NY}
NS_5M = 5 * 60 * 10**9
NS_15M = 15 * 60 * 10**9


# =============================================================================
# Small helpers
# =============================================================================
def at(day: date, hhmm: str, tz) -> pd.Timestamp:
    h, m = map(int, hhmm.split(":"))
    return pd.Timestamp(datetime(day.year, day.month, day.day, h, m, tzinfo=tz)).tz_convert(UTC)


def ist(ts) -> str:
    if ts is None or (isinstance(ts, float) and math.isnan(ts)):
        return ""
    return pd.Timestamp(ts).tz_convert(IST).strftime("%H:%M")


def ist_full(ts) -> str:
    return pd.Timestamp(ts).tz_convert(IST).strftime("%a %d %b %H:%M IST")


def fmt(price, sym):
    if price is None or (isinstance(price, float) and math.isnan(price)):
        return ""
    return f"{price:.{INSTRUMENTS[sym]['digits']}f}"


def pips(dist, sym):
    return dist / INSTRUMENTS[sym]["pip"]


def ema(arr, n):
    out = np.empty_like(arr, dtype=float)
    if len(arr) == 0:
        return out
    k = 2.0 / (n + 1)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = arr[i] * k + out[i - 1] * (1 - k)
    return out


def wilder_atr(h, l, c, n):
    pc = np.concatenate([[c[0]], c[:-1]])
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    out = np.full(len(tr), np.nan)
    if len(tr) < n:
        return out
    out[n - 1] = tr[:n].mean()
    for i in range(n, len(tr)):
        out[i] = (out[i - 1] * (n - 1) + tr[i]) / n
    return out


def ns_index(idx):
    """force nanosecond resolution (pandas 3 defaults to microseconds; our maths uses ns)"""
    idx = pd.DatetimeIndex(idx)
    try:
        return idx.as_unit("ns")
    except AttributeError:
        return idx


def ny_close_label(idx_utc: pd.DatetimeIndex):
    """Trading-day label: the day that ends at 17:00 New York (Sunday evening belongs to Monday)."""
    return (idx_utc.tz_convert(NY).tz_localize(None) + pd.Timedelta(hours=7)).normalize()


# =============================================================================
# Market data container
# =============================================================================
class Market:
    """M5 bid bars (UTC) + derived M15 indicators + NY-close daily bars."""

    def __init__(self, sym, df: pd.DataFrame, live_bid=None, live_ask=None, sym_info=None):
        # df: index = UTC DatetimeIndex of bar OPEN time, cols open high low close spread(price units)
        df = df[~df.index.duplicated()].sort_index()
        df.index = ns_index(df.index)
        self.sym = sym
        self.df = df
        self.t = df.index.asi8
        self.o = df["open"].to_numpy(float)
        self.h = df["high"].to_numpy(float)
        self.l = df["low"].to_numpy(float)
        self.c = df["close"].to_numpy(float)
        self.sp = df["spread"].to_numpy(float)
        self.live_bid, self.live_ask, self.sym_info = live_bid, live_ask, sym_info
        # M15
        m15 = df.resample("15min", label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
        self.t15 = ns_index(m15.index).asi8
        self.c15 = m15["close"].to_numpy(float)
        self.ema_f = ema(self.c15, EMA_FAST)
        self.ema_s = ema(self.c15, EMA_SLOW)
        self.atr15 = wilder_atr(m15["high"].to_numpy(float), m15["low"].to_numpy(float), self.c15, ATR_PERIOD)
        # Daily (NY close)
        lab = ny_close_label(df.index)
        d1 = df.groupby(lab).agg({"open": "first", "high": "max", "low": "min", "close": "last", "spread": "count"})
        d1 = d1[d1["spread"] >= 24]  # drop tiny stubs (e.g. Sunday-only bits)
        self.d1 = d1
        self.d1_dates = [d.date() for d in d1.index]
        self.d1_atr = wilder_atr(d1["high"].to_numpy(float), d1["low"].to_numpy(float),
                                 d1["close"].to_numpy(float), ATR_PERIOD)

    # ----- lookups -----
    def last_price(self):
        return self.live_bid if self.live_bid else float(self.c[-1])

    def live_spread(self):
        if self.live_bid and self.live_ask:
            return float(self.live_ask - self.live_bid)
        tail = self.sp[-300:]
        tail = tail[tail > 0]
        return float(np.median(tail)) if len(tail) else INSTRUMENTS[self.sym]["fallback_spread"]

    def m15_at(self, ts_ns):
        """index of last CLOSED M15 bar at time ts_ns"""
        i = np.searchsorted(self.t15, ts_ns - NS_15M, side="right") - 1
        return i

    def trend_at(self, ts_ns):
        i = self.m15_at(ts_ns)
        if i < EMA_SLOW:
            return "MIXED", np.nan, np.nan
        f, s, c = self.ema_f[i], self.ema_s[i], self.c15[i]
        if f > s and c > f:
            return "UP", f, s
        if f < s and c < f:
            return "DOWN", f, s
        return "MIXED", f, s

    def atr15_at(self, ts_ns):
        i = self.m15_at(ts_ns)
        return float(self.atr15[i]) if i >= 0 and not np.isnan(self.atr15[i]) else np.nan

    def prev_day(self, trade_day: date):
        """last COMPLETED NY-close day before trade_day -> (row, daily ATR as of that day)"""
        ix = [i for i, d in enumerate(self.d1_dates) if d < trade_day]
        if not ix:
            return None, np.nan
        i = ix[-1]
        return self.d1.iloc[i], float(self.d1_atr[i])

    def slice(self, t0: pd.Timestamp, t1: pd.Timestamp):
        a = np.searchsorted(self.t, t0.value, side="left")
        b = np.searchsorted(self.t, t1.value, side="left")
        return a, b


class DXY:
    def __init__(self, s: pd.Series, source: str):
        s = s.dropna().sort_index()
        s = s[~s.index.duplicated()]
        s.index = ns_index(s.index)
        self.source = source
        self.s = s
        self.t = s.index.asi8
        self.c = s.to_numpy(float)
        self.ef = ema(self.c, EMA_FAST)
        self.es = ema(self.c, EMA_SLOW)
        lab = ny_close_label(s.index)
        self.daily = s.groupby(lab).last()

    def bias_at(self, ts_ns):
        i = np.searchsorted(self.t, ts_ns - NS_15M, side="right") - 1
        if i < EMA_SLOW:
            return "NEUTRAL", np.nan, 0.0
        c = self.c[i]
        ts = pd.Timestamp(self.t[i], tz=UTC)
        lab = ny_close_label(pd.DatetimeIndex([ts]))[0]
        prev = self.daily[self.daily.index < lab]
        chg = (c / prev.iloc[-1] - 1) * 100 if len(prev) else 0.0
        score = (1 if c > self.ef[i] else -1) + (1 if self.ef[i] > self.es[i] else -1) + \
                (1 if chg > 0.05 else (-1 if chg < -0.05 else 0))
        bias = "UP" if score >= 2 else ("DOWN" if score <= -2 else "NEUTRAL")
        return bias, c, chg


# =============================================================================
# Data loading: MT5
# =============================================================================
class MT5Source:
    def __init__(self):
        try:
            import MetaTrader5 as mt5
        except ImportError:
            raise RuntimeError("The MetaTrader5 Python package is not installed (pip install MetaTrader5).")
        self.mt5 = mt5
        kw = {}
        if MT5_TERMINAL_PATH:
            kw["path"] = MT5_TERMINAL_PATH
        if MT5_LOGIN:
            kw.update(login=int(MT5_LOGIN), password=MT5_PASSWORD, server=MT5_SERVER)
        if not mt5.initialize(**kw):
            raise RuntimeError(f"Could not connect to MetaTrader 5 ({mt5.last_error()}). "
                               "Open your MT5 terminal, log in, and enable Tools > Options > Expert Advisors > "
                               "'Allow algorithmic trading' is NOT required, but the terminal must be running.")
        self.account = mt5.account_info()
        self.offset_mode = None
        self._detect_offset()

    def _detect_offset(self):
        mt5 = self.mt5
        if isinstance(SERVER_TIME_MODE, (int, float)):
            self.offset_mode = ("fixed", float(SERVER_TIME_MODE))
            return
        if SERVER_TIME_MODE == "NY+7":
            self.offset_mode = ("NY+7", None)
            return
        # auto: compare a fresh tick's server time with real UTC
        for name in INSTRUMENTS["EURUSD"]["mt5"]:
            tick = mt5.symbol_info_tick(name)
            if tick and tick.time:
                diff_h = (tick.time - time.time()) / 3600.0
                if abs(diff_h - round(diff_h)) < 0.1 and abs(time.time() - (tick.time - round(diff_h) * 3600)) < 600:
                    off = round(diff_h)
                    ny_off = datetime.now(NY).utcoffset().total_seconds() / 3600 + 7
                    self.offset_mode = ("NY+7", None) if off == ny_off else ("fixed", float(off))
                    return
        self.offset_mode = ("NY+7", None)  # market closed (weekend): most MT5 servers are GMT+2/+3

    def server_to_utc(self, epoch_s: np.ndarray) -> pd.DatetimeIndex:
        naive = pd.to_datetime(epoch_s, unit="s")
        if self.offset_mode[0] == "fixed":
            return (naive - pd.Timedelta(hours=self.offset_mode[1])).tz_localize(UTC)
        guess = (naive - pd.Timedelta(hours=2.5)).tz_localize(UTC)  # UTC ~= server - 2/3h
        ny_local = guess.tz_convert(NY).tz_localize(None)
        off = ny_local - guess.tz_localize(None) + pd.Timedelta(hours=7)   # server offset vs UTC
        return (naive - off).tz_localize(UTC)

    def resolve(self, sym):
        mt5 = self.mt5
        for name in INSTRUMENTS[sym]["mt5"]:
            info = mt5.symbol_info(name)
            if info is not None:
                mt5.symbol_select(name, True)
                return name, info
        cands = mt5.symbols_get(f"*{sym[:3]}*{sym[3:]}*") or []
        if cands:
            name = sorted([c.name for c in cands], key=len)[0]
            mt5.symbol_select(name, True)
            return name, mt5.symbol_info(name)
        return None, None

    def m5(self, sym, days=LOOKBACK_DAYS):
        mt5 = self.mt5
        name, info = self.resolve(sym)
        if not name:
            raise RuntimeError(f"Symbol {sym} not found on your MT5 server.")
        n = int(days * 288 * 1.05) + 300
        rates = mt5.copy_rates_from_pos(name, mt5.TIMEFRAME_M5, 0, n)
        asked = n
        # MT5 refuses ("Invalid params") if we ask for more bars than 'Max bars in chart' allows -> ask for fewer
        while (rates is None or len(rates) == 0) and n > 5000:
            n = int(n * 0.8)
            rates = mt5.copy_rates_from_pos(name, mt5.TIMEFRAME_M5, 0, n)
        if rates is None or len(rates) == 0:
            raise RuntimeError(f"No M5 data for {name}: {mt5.last_error()}")
        if n < asked:
            print(f"  NOTE: MT5 gave only {len(rates)} of {asked} M5 bars for {name} (~{len(rates) / 288 / 1.05:.0f} days). "
                  "To get more: MT5 Tools > Options > Charts > Max bars in chart = Unlimited, then RESTART MT5.")
        df = pd.DataFrame(rates)
        idx = self.server_to_utc(df["time"].to_numpy())
        out = pd.DataFrame({"open": df["open"].values, "high": df["high"].values, "low": df["low"].values,
                            "close": df["close"].values,
                            "spread": df["spread"].values * info.point}, index=idx)
        tick = mt5.symbol_info_tick(name)
        bid = tick.bid if tick else None
        ask = tick.ask if tick else None
        # drop the still-forming last bar (we only use CLOSED candles)
        now = pd.Timestamp.now(tz=UTC)
        out = out[out.index + pd.Timedelta(minutes=5) <= now]
        return out, bid, ask, info, name

    def m15_close(self, name, days=LOOKBACK_DAYS):
        mt5 = self.mt5
        info = mt5.symbol_info(name)
        if info is None:
            return None
        mt5.symbol_select(name, True)
        rates = mt5.copy_rates_from_pos(name, mt5.TIMEFRAME_M15, 0, int(days * 96) + 100)
        if rates is None or len(rates) == 0:
            return None
        df = pd.DataFrame(rates)
        return pd.Series(df["close"].values, index=self.server_to_utc(df["time"].to_numpy()))

    def todays_deals(self, trade_day: date):
        """closed trades on the current NY-close day: (n_trades, pnl, consecutive_losses)"""
        mt5 = self.mt5
        try:
            frm = datetime.now() - timedelta(days=3)
            to = datetime.now() + timedelta(days=2)
            deals = mt5.history_deals_get(frm, to) or []
        except Exception:
            return None
        rows = []
        for d in deals:
            if d.type not in (0, 1):
                continue
            ts = self.server_to_utc(np.array([d.time]))[0]
            if ny_close_label(pd.DatetimeIndex([ts]))[0].date() != trade_day:
                continue
            rows.append((ts, d.entry, d.position_id, d.profit + d.commission + d.swap + getattr(d, "fee", 0.0)))
        rows.sort()
        opened = {r[2] for r in rows if r[1] == 0}
        closes = [r for r in rows if r[1] in (1, 3)]
        pnl = sum(r[3] for r in closes) + sum(r[3] for r in rows if r[1] == 0)
        consec = 0
        for r in reversed(closes):
            if r[3] < 0:
                consec += 1
            else:
                break
        return dict(trades=len(opened), closed=len(closes), pnl=pnl, consec_losses=consec)

    def shutdown(self):
        try:
            self.mt5.shutdown()
        except Exception:
            pass


# =============================================================================
# Data loading: Twelve Data (free cloud feed, used by the phone app on GitHub)
# =============================================================================
def twelvedata_m5(sym):
    """5-min bars (UTC) from Twelve Data. 1 API credit per call. Returns (df_closed_bars, last_price)."""
    key = os.environ.get(TWELVEDATA_KEY_ENV, "").strip()
    kp = os.path.join(HERE, "twelvedata_key.txt")
    if not key and os.path.exists(kp):
        key = open(kp, encoding="utf-8").read().strip()
    if not key:
        raise RuntimeError(f"No Twelve Data API key (set {TWELVEDATA_KEY_ENV} or create twelvedata_key.txt)")
    import urllib.parse
    q = urllib.parse.urlencode(dict(symbol=TWELVEDATA_SYMBOLS[sym], interval="5min", outputsize=5000,
                                    timezone="UTC", order="ASC", apikey=key))
    url = "https://api.twelvedata.com/time_series?" + q
    last_err = ""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "forex-screener"})
            with urllib.request.urlopen(req, timeout=40) as r:
                js = json.loads(r.read().decode("utf-8"))
        except Exception as ex:
            last_err = str(ex)
            time.sleep(5)
            continue
        if js.get("status") == "error":
            last_err = f"{js.get('code')}: {js.get('message')}"
            if str(js.get("code")) == "429" and attempt < 2:   # per-minute credit limit -> wait and retry
                time.sleep(62)
                continue
            break
        vals = js.get("values") or []
        if not vals:
            last_err = "no data returned"
            break
        df = pd.DataFrame(vals)
        idx = pd.to_datetime(df["datetime"]).dt.tz_localize(UTC)
        out = pd.DataFrame({c: pd.to_numeric(df[c], errors="coerce") for c in ("open", "high", "low", "close")})
        out.index = pd.DatetimeIndex(idx)
        out = out.dropna().sort_index()
        out["spread"] = INSTRUMENTS[sym]["fallback_spread"]       # the free feed has no spread: typical value from CONFIG
        last_price = float(out["close"].iloc[-1])
        now = pd.Timestamp.now(tz=UTC)
        out = out[out.index + pd.Timedelta(minutes=5) <= now]   # closed candles only
        return out, last_price
    raise RuntimeError(f"Twelve Data {TWELVEDATA_SYMBOLS[sym]}: {last_err}")


# =============================================================================
# Data loading: simulated (for testing ONLY)
# =============================================================================
DRIFT_USD, DRIFT_SYM = 0.03, 0.025   # sim only: small trend-day drift


def simulate_all(now_utc: pd.Timestamp, days=LOOKBACK_DAYS, seed=7):
    """Random-walk M5 bars with session-dependent volatility and a common USD factor.
    Purely synthetic - used to test the code path when no live data is reachable."""
    rng = np.random.default_rng(seed)
    end = now_utc.floor("min")
    start = (end - pd.Timedelta(days=days)).floor("D")
    idx = pd.date_range(start, end, freq="1min", tz=UTC, inclusive="left")
    nyl = idx.tz_convert(NY)
    wd, hr = nyl.weekday, nyl.hour
    open_mask = ~((wd == 5) | ((wd == 4) & (hr >= 17)) | ((wd == 6) & (hr < 17)))
    idx = idx[open_mask]
    lh = idx.tz_convert(LDN).hour.to_numpy()
    volw = np.select([lh < 7, lh < 12, lh < 16, lh < 21], [0.55, 1.6, 1.8, 0.9], 0.5)
    n = len(idx)
    usd = rng.standard_normal(n)
    # daily drift regimes create trend days
    daylab = ny_close_label(idx)
    uniq, inv = np.unique(daylab.asi8, return_inverse=True)
    drift_usd = rng.normal(0, DRIFT_USD, len(uniq))[inv] * (volw > 1)
    dxy_ret = (0.6 * usd + drift_usd) * volw * 0.00010
    out = {}
    specs = {"EURUSD": (1.0850, 0.000100, -0.75, 0.00008), "GBPUSD": (1.2700, 0.000115, -0.65, 0.00012),
             "XAUUSD": (4050.0, 0.000190, -0.45, 0.22)}
    for sym, (p0, sig, beta, spr) in specs.items():
        idio = rng.standard_normal(n)
        drift = rng.normal(0, DRIFT_SYM, len(uniq))[inv] * (volw > 1)
        r = beta * (dxy_ret / 0.00010) * sig * 0.8 + (0.6 * idio + drift) * volw * sig
        price = p0 * np.exp(np.cumsum(r))
        s = pd.Series(price, index=idx)
        o = s.resample("5min").first()
        df = pd.DataFrame({"open": o, "high": s.resample("5min").max(), "low": s.resample("5min").min(),
                           "close": s.resample("5min").last()}).dropna()
        h5 = df.index.tz_convert(LDN).hour
        df["spread"] = spr * np.where((h5 >= 21) | (h5 < 1), 2.5, 1.0) * rng.uniform(0.8, 1.3, len(df))
        df = df[df.index + pd.Timedelta(minutes=5) <= end]
        out[sym] = df
    dxy = pd.Series(100 * np.exp(np.cumsum(dxy_ret)), index=idx).resample("15min").last().dropna()
    return out, dxy


# =============================================================================
# DXY
# =============================================================================
def load_dxy(src, m5_close_eur=None, gbp=None):
    if DXY_SOURCE == "off":
        return None, "off"
    errors = []
    if DXY_SOURCE in ("auto", "yfinance"):
        try:
            import yfinance as yf
            d = yf.download("DX-Y.NYB", period="60d", interval="15m", progress=False, auto_adjust=False)
            if d is not None and len(d) > 100:
                c = d["Close"]
                if isinstance(c, pd.DataFrame):
                    c = c.iloc[:, 0]
                c.index = pd.DatetimeIndex(c.index).tz_convert(UTC) if c.index.tz else \
                    pd.DatetimeIndex(c.index).tz_localize(UTC)
                return DXY(c, "ICE DXY (yfinance, ~15 min delayed)"), ""
            errors.append("yfinance returned no data")
        except Exception as e:
            errors.append(f"yfinance: {e}")
    if DXY_SOURCE in ("auto", "synthetic") and src is not None:
        try:
            w = {"EURUSD": -0.576, "USDJPY": 0.136, "GBPUSD": -0.119, "USDCAD": 0.091, "USDSEK": 0.042, "USDCHF": 0.036}
            parts, used = [], []
            for p, wt in w.items():
                name = None
                for cand in (p, p + ".", p + "m", p + ".raw"):
                    if src.mt5.symbol_info(cand) is not None:
                        name = cand
                        break
                if name is None:
                    continue
                s = src.m15_close(name)
                if s is not None:
                    parts.append(np.log(s) * wt)
                    used.append(p)
            if "EURUSD" in used and len(used) >= 3:
                tot = sum(abs(w[p]) for p in used)
                df = pd.concat(parts, axis=1).dropna()
                syn = np.exp(df.sum(axis=1) / tot * sum(abs(v) for v in w.values())) * 50.14348112
                return DXY(syn, f"Synthetic DXY from MT5 ({', '.join(used)})"), ""
            errors.append("synthetic: not enough component pairs on your server")
        except Exception as e:
            errors.append(f"synthetic: {e}")
    return None, "; ".join(errors)


def gold_dxy_corr(gold: Market, dxy: DXY):
    try:
        g = gold.d1["close"].pct_change()
        d = dxy.daily.pct_change()
        j = pd.concat([g, d], axis=1, join="inner").dropna()
        if len(j) < 15:
            return np.nan, len(j)
        return float(j.iloc[:, 0].corr(j.iloc[:, 1])), len(j)
    except Exception:
        return np.nan, 0


# =============================================================================
# News
# =============================================================================
def load_news(trade_day: date, now_utc):
    events, note = [], ""
    if NEWS_AUTO:
        os.makedirs(OUT_DIR, exist_ok=True)
        cache = os.path.join(OUT_DIR, "ff_calendar_cache.json")
        data = None
        try:
            if os.path.exists(cache) and time.time() - os.path.getmtime(cache) < 3600:
                with open(cache, encoding="utf-8") as f:
                    data = json.load(f)
        except Exception:
            data = None
        if data is None:
            data = []
            for url in ("https://nfs.faireconomy.media/ff_calendar_thisweek.json",
                        "https://nfs.faireconomy.media/ff_calendar_nextweek.json"):
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 forex-screener"})
                    with urllib.request.urlopen(req, timeout=10) as r:
                        data += json.loads(r.read().decode("utf-8"))
                except Exception as e:
                    note = f"calendar download issue ({type(e).__name__}) - check news manually"
            if data:
                try:
                    with open(cache, "w", encoding="utf-8") as f:
                        json.dump(data, f)
                except Exception:
                    pass
        for ev in data or []:
            try:
                if ev.get("impact") not in NEWS_IMPACTS or ev.get("country") not in ("USD", "EUR", "GBP"):
                    continue
                ts = pd.Timestamp(ev["date"]).tz_convert(UTC)
                events.append(dict(ts=ts, ccy=ev["country"], title=ev.get("title", ""), impact=ev.get("impact", "")))
            except Exception:
                continue
        if not data and not note:
            note = "calendar unavailable - check news manually"
    manual = list(NEWS_MANUAL)
    p = os.path.join(HERE, "news.txt")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    parts = line.split(None, 2)
                    if len(parts) >= 2:
                        manual.append((parts[0], parts[1].upper(), parts[2] if len(parts) > 2 else "news"))
    for hhmm, ccy, title in manual:
        try:
            # IST time on the trading day (or day before if it falls before the London midnight in IST)
            ts = at(trade_day, hhmm, IST)
            events.append(dict(ts=ts, ccy=ccy.upper(), title=title + " (manual)", impact="High"))
        except Exception:
            pass
    d0 = at(trade_day, "00:00", LDN)
    d1 = at(trade_day, "17:00", NY)
    events = [e for e in events if d0 <= e["ts"] <= d1]
    seen, uniq = set(), []
    for e in sorted(events, key=lambda e: e["ts"]):
        k = (e["ts"], e["ccy"], e["title"])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq, note


# =============================================================================
# Clock / mode
# =============================================================================
def next_weekday(d: date):
    d = d + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def get_mode(now_utc: pd.Timestamp):
    ny = now_utc.tz_convert(NY)
    ldn = now_utc.tz_convert(LDN)
    if ny.weekday() == 5 or (ny.weekday() == 4 and ny.hour >= 17) or (ny.weekday() == 6 and ny.hour < 17):
        d = ldn.date()
        while d.weekday() != 0:
            d += timedelta(days=1)
        return "NEXT DAY", d, "Weekend - market closed. Plan for Monday."
    if ny.hour >= 17 and ldn.date() == ny.date():
        d = next_weekday(ldn.date())
        if ny.weekday() == 6:
            return "NEXT DAY", d, "Sunday open - Asian session about to start. Plan for Monday."
        return "NEXT DAY", d, "New York closed. Plan for the next trading day."
    if ldn.hour < 7:
        return "PLAN", ldn.date(), "Asian session - ranges forming. Plan for London and New York."
    return "LIVE", ldn.date(), "London / New York session - live status."


def session_now(now_utc):
    ldn = now_utc.tz_convert(LDN)
    ny = now_utc.tz_convert(NY)
    lt, nt = ldn.hour + ldn.minute / 60, ny.hour + ny.minute / 60
    names = []
    if lt < 7 and not (ny.hour >= 17 and ldn.date() == ny.date()):
        names.append("Asia")
    if 7 <= lt < 8:
        names.append("Frankfurt / pre-London")
    if 8 <= lt < 16.5:
        names.append("London")
    if 8 <= nt < 17:
        names.append("New York")
    if "London" in names and "New York" in names:
        return "London / NY overlap"
    return " + ".join(names) if names else "Quiet (after NY close)"


def session_table(trade_day: date):
    rows = [
        ("Asia (Asian range)", at(trade_day, "00:00", LDN), at(trade_day, "07:00", LDN)),
        ("Frankfurt / pre-London", at(trade_day, "07:00", LDN), at(trade_day, "08:00", LDN)),
        ("London open (ORB 30 min)", at(trade_day, "08:00", LDN), at(trade_day, "08:30", LDN)),
        ("London session", at(trade_day, "08:00", LDN), at(trade_day, "16:30", LDN)),
        ("New York open (ORB 30 min)", at(trade_day, "08:00", NY), at(trade_day, "08:30", NY)),
        ("London / NY overlap", at(trade_day, "08:00", NY), at(trade_day, "16:30", LDN)),
        ("New York session", at(trade_day, "08:00", NY), at(trade_day, "17:00", NY)),
    ]
    return [(n, ist(a), ist(b)) for n, a, b in rows]


# =============================================================================
# Core engine: one setup, one instrument, one day (used live AND in the backtest)
# =============================================================================
@dataclass
class SetupDay:
    sym: str
    setup: str
    status: str = ""             # NOT_STARTED, FORMING, ARMED, TRIGGERED, PULLBACK_WAIT, IN_TRADE, TP, SL, TIME, NO_TRADE, SKIP, NO_DATA
    skip_reason: str = ""
    r0: pd.Timestamp = None
    r1: pd.Timestamp = None
    e0: pd.Timestamp = None
    e1: pd.Timestamp = None
    x: pd.Timestamp = None
    hi: float = np.nan
    lo: float = np.nan
    datr: float = np.nan
    atr15: float = np.nan
    spread: float = np.nan
    buffer: float = np.nan
    long_trig: float = np.nan
    short_trig: float = np.nan
    long_stop: float = np.nan
    short_stop: float = np.nan
    long_dist: float = np.nan
    short_dist: float = np.nan
    max_stop: float = np.nan
    narrow: bool = False
    side: str = ""               # "BUY"/"SELL" of the actual signal (if any)
    kind: str = ""               # "breakout" / "pullback"
    sig_time: pd.Timestamp = None
    entry: float = np.nan
    stop: float = np.nan
    tp: float = np.nan
    pb_level: float = np.nan
    pb_trigger: float = np.nan
    exit_time: pd.Timestamp = None
    exit_price: float = np.nan
    r_mult: float = np.nan
    ignored: list = field(default_factory=list)
    trend_at_signal: str = ""
    chased: bool = False
    rr: float = 2.0
    stop_mode: str = "range"
    max_hold: object = None
    be_at: object = None
    be_done: bool = False
    atr_k: float = 1.0
    stop0: float = np.nan        # original stop (before any breakeven move)


def run_setup_day(mk: Market, setup_key: str, day: date, now_utc: pd.Timestamp, datr: float,
                  use_pullback=USE_PULLBACK, require_ema=REQUIRE_EMA_ALIGN, spread_override=None,
                  slippage=0.0, stop_mode=None, rr=None, max_hold=-1, be_at=-1, setup=None, atr_k=1.0):
    stop_mode = stop_mode or STOP_MODE
    rr = rr or REWARD_RISK
    max_hold = MAX_HOLD_MIN if max_hold == -1 else max_hold
    be_at = BE_AT_R if be_at == -1 else be_at
    sym = mk.sym
    st = SETUPS[setup_key]
    tz = TZ[st["tz"]]
    sd = SetupDay(sym=sym, setup=setup_key)
    sd.rr, sd.stop_mode, sd.max_hold, sd.be_at, sd.atr_k = rr, stop_mode, max_hold, be_at, atr_k
    sd.r0, sd.r1 = at(day, st["range"][0], tz), at(day, st["range"][1], tz)
    sd.e0 = max(at(day, st["entry"][0], tz) + pd.Timedelta(minutes=st["entry_delay_min"]), sd.r1)
    sd.e1 = at(day, st["entry"][1], tz)
    sd.x = at(day, st["exit"], tz)
    sd.datr = datr
    sd.max_stop = MAX_STOP_DAILY_ATR_FRAC * datr if datr == datr else np.nan
    now_ns = now_utc.value

    if now_utc <= sd.r0:
        sd.status = "NOT_STARTED"
        sd.spread = spread_override if spread_override is not None else mk.live_spread()
        return sd
    a, b = mk.slice(sd.r0, min(sd.r1, now_utc))
    # only closed bars: bar open + 5m <= now
    while b > a and mk.t[b - 1] + NS_5M > now_ns:
        b -= 1
    if b <= a:
        sd.status = "NO_DATA"
        return sd
    sd.hi = float(mk.h[a:b].max())
    sd.lo = float(mk.l[a:b].min())
    ref_ns = min(sd.r1, now_utc).value
    sd.atr15 = mk.atr15_at(ref_ns)
    if spread_override is not None:
        sd.spread = spread_override
    else:
        spr = mk.sp[a:b]
        spr = spr[spr > 0]
        # live: use current spread if we are in the session, else typical spread of the range
        sd.spread = mk.live_spread() if now_utc < sd.x else (float(np.median(spr)) if len(spr) else mk.live_spread())
    a15 = sd.atr15 if sd.atr15 == sd.atr15 else 0.0
    sd.buffer = sd.spread + BUFFER_M15_ATR_FRAC * a15
    sd.long_trig = sd.hi + sd.buffer
    sd.short_trig = sd.lo - sd.buffer
    if stop_mode == "atr":
        # tight "scalping" stop: k x M15 ATR beyond the entry (re-anchored to the real fill when the trade triggers)
        sd.long_stop = sd.long_trig + sd.spread - atr_k * a15 - sd.spread
        sd.short_stop = sd.short_trig + atr_k * a15 + sd.spread
    elif stop_mode == "mid":
        mid = (sd.hi + sd.lo) / 2
        sd.long_stop = mid - sd.spread
        sd.short_stop = mid + sd.spread
    else:
        sd.long_stop = sd.lo - sd.spread
        sd.short_stop = sd.hi + sd.spread
    sd.long_dist = sd.long_trig + sd.spread - sd.long_stop      # buy fills at ask
    sd.short_dist = sd.short_stop - sd.short_trig               # sell fills at bid; stop hit on ask (spread in stop)
    if datr == datr:
        sd.narrow = (sd.hi - sd.lo) < MIN_RANGE_DAILY_ATR_FRAC * datr
    if now_utc < sd.r1:
        sd.status = "FORMING"
        if datr == datr and min(sd.long_dist, sd.short_dist) > sd.max_stop:
            sd.skip_reason = "range already too wide"
        return sd
    if datr != datr:
        sd.status, sd.skip_reason = "SKIP", "not enough history for daily ATR"
        return sd
    if min(sd.long_dist, sd.short_dist) > sd.max_stop:
        sd.status = "SKIP"
        sd.skip_reason = (f"range too wide ({pips(sd.long_dist, sym):.0f} pips stop > max "
                          f"{pips(sd.max_stop, sym):.0f})")
        return sd

    # ---------------- scan for a breakout close in the entry window ----------------
    a, b = mk.slice(sd.e0, min(sd.e1, now_utc))
    while b > a and mk.t[b - 1] + NS_5M > now_ns:
        b -= 1
    entry_i = None
    for i in range(a, b):
        c = mk.c[i]
        side = "BUY" if c > sd.long_trig else ("SELL" if c < sd.short_trig else "")
        if not side:
            continue
        tr, _, _ = mk.trend_at(mk.t[i] + NS_5M)
        if require_ema and ((side == "BUY" and tr == "DOWN") or (side == "SELL" and tr == "UP")):
            if not sd.ignored or sd.ignored[-1] != side:
                sd.ignored.append(side)
            continue
        dist = sd.long_dist if side == "BUY" else sd.short_dist
        if dist > sd.max_stop:   # this side too wide (other side may be fine)
            if not sd.ignored or sd.ignored[-1] != side + "(wide)":
                sd.ignored.append(side + "(wide)")
            continue
        sd.side, sd.sig_time, sd.trend_at_signal = side, pd.Timestamp(mk.t[i] + NS_5M, tz=UTC), tr
        ran = (c - sd.long_trig) if side == "BUY" else (sd.short_trig - c)
        if ran > CHASE_LIMIT_R * dist:
            sd.chased = True
        entry_i = i
        break

    if entry_i is None:
        if now_utc >= sd.e1:
            sd.status = "NO_TRADE"
        else:
            sd.status = "ARMED"
        return sd

    sp_i = mk.sp[entry_i] if spread_override is None else spread_override
    sp_i = max(sp_i, 0.0)
    if not sd.chased:
        sd.kind = "breakout"
        if sd.side == "BUY":
            sd.entry = mk.c[entry_i] + sp_i + slippage
            sd.stop = sd.long_stop
        else:
            sd.entry = mk.c[entry_i] - slippage
            sd.stop = sd.short_stop
        start_i = entry_i + 1
    else:
        if not use_pullback:
            sd.status = "NO_TRADE"
            sd.skip_reason = "breakout candle closed too far past trigger (would be chasing)"
            return sd
        # ---------------- pullback / retest fallback ----------------
        sd.kind = "pullback"
        armed = False
        start_i = None
        a2, b2 = entry_i + 1, mk.slice(sd.e0, min(sd.e1, now_utc))[1]
        while b2 > a2 and mk.t[b2 - 1] + NS_5M > now_ns:
            b2 -= 1
        for i in range(a2, b2):
            _, ef, _ = mk.trend_at(mk.t[i] + NS_5M)
            a15i = mk.atr15_at(mk.t[i] + NS_5M)
            a15i = a15i if a15i == a15i else a15
            if sd.side == "BUY":
                lvl = max(sd.hi, ef) if ef == ef else sd.hi
                lvl = min(lvl, mk.c[i - 1]) if i > a2 else lvl
                sd.pb_level, sd.pb_trigger = lvl, lvl + sd.buffer
                if mk.c[i] < sd.long_stop:  # failed - back through the whole range
                    sd.status, sd.skip_reason = "NO_TRADE", "pullback failed (price fell back through the range)"
                    return sd
                if mk.l[i] <= lvl + sd.spread:
                    armed = True
                if armed and mk.c[i] > sd.pb_trigger:
                    sd.entry = mk.c[i] + mk.sp[i] + slippage
                    sd.stop = lvl - PULLBACK_STOP_M15_ATR * a15i - sd.spread
                    sd.sig_time = pd.Timestamp(mk.t[i] + NS_5M, tz=UTC)
                    start_i = i + 1
                    break
            else:
                lvl = min(sd.lo, ef) if ef == ef else sd.lo
                lvl = max(lvl, mk.c[i - 1]) if i > a2 else lvl
                sd.pb_level, sd.pb_trigger = lvl, lvl - sd.buffer
                if mk.c[i] > sd.short_stop:
                    sd.status, sd.skip_reason = "NO_TRADE", "pullback failed (price rose back through the range)"
                    return sd
                if mk.h[i] + sd.spread >= lvl - sd.spread:
                    armed = True
                if armed and mk.c[i] < sd.pb_trigger:
                    sd.entry = mk.c[i] - slippage
                    sd.stop = lvl + PULLBACK_STOP_M15_ATR * a15i + sd.spread
                    sd.sig_time = pd.Timestamp(mk.t[i] + NS_5M, tz=UTC)
                    start_i = i + 1
                    break
        if start_i is None:
            if np.isnan(sd.pb_level):
                sd.pb_level = sd.hi if sd.side == "BUY" else sd.lo
                sd.pb_trigger = sd.pb_level + (sd.buffer if sd.side == "BUY" else -sd.buffer)
            sd.status = "NO_TRADE" if now_utc >= sd.e1 else "PULLBACK_WAIT"
            if sd.status == "NO_TRADE":
                sd.skip_reason = "breakout ran away; no pullback entry in the window"
            return sd

    if stop_mode == "atr" and sd.kind == "breakout":
        a_sig = mk.atr15_at(sd.sig_time.value)
        a_sig = a_sig if a_sig == a_sig else a15
        sd.stop = (sd.entry - atr_k * a_sig - sd.spread) if sd.side == "BUY" else (sd.entry + atr_k * a_sig + sd.spread)
    risk = abs(sd.entry - sd.stop)
    if risk <= 0:
        sd.status, sd.skip_reason = "SKIP", "invalid stop"
        return sd
    sd.tp = sd.entry + rr * risk if sd.side == "BUY" else sd.entry - rr * risk
    if max_hold:
        sd.x = min(sd.x, sd.sig_time + pd.Timedelta(minutes=max_hold))

    # ---------------- manage the trade: SL / TP / time exit ----------------
    a3 = start_i
    b3 = mk.slice(sd.x, sd.x)[0]
    end_ns = min(sd.x.value, now_ns)
    i = a3
    sd.stop0 = sd.stop
    be_px = None
    if be_at:
        be_px = sd.entry + be_at * risk if sd.side == "BUY" else sd.entry - be_at * risk
    while i < b3 and i < len(mk.t) and mk.t[i] + NS_5M <= end_ns:
        hi_, lo_ = mk.h[i], mk.l[i]
        spi = mk.sp[i] if spread_override is None else spread_override
        if sd.side == "BUY":
            hit_sl, hit_tp = lo_ <= sd.stop, hi_ >= sd.tp
        else:
            hit_sl, hit_tp = hi_ + spi >= sd.stop, lo_ + spi <= sd.tp
        if hit_sl:   # if both in the same candle, assume the worst (stop first)
            sd.status, sd.exit_price, sd.exit_time = ("BE" if sd.be_done else "SL"), sd.stop, pd.Timestamp(mk.t[i] + NS_5M, tz=UTC)
            break
        if hit_tp:
            sd.status, sd.exit_price, sd.exit_time = "TP", sd.tp, pd.Timestamp(mk.t[i] + NS_5M, tz=UTC)
            break
        # breakeven: once this candle reached +be_at R, the stop moves to entry from the NEXT candle on
        if be_px is not None and not sd.be_done:
            if (sd.side == "BUY" and hi_ >= be_px) or (sd.side == "SELL" and lo_ + spi <= be_px):
                sd.be_done = True
                sd.stop = sd.entry
        i += 1
    if not sd.exit_time:
        if now_utc >= sd.x and i > a3:
            last = i - 1
            px = mk.c[last] if sd.side == "BUY" else mk.c[last] + (mk.sp[last] if spread_override is None else spread_override)
            sd.status, sd.exit_price, sd.exit_time = "TIME", px, pd.Timestamp(mk.t[last] + NS_5M, tz=UTC)
        elif now_utc >= sd.x:
            sd.status, sd.exit_price, sd.exit_time = "TIME", sd.entry, sd.x
        else:
            sd.status = "IN_TRADE"
    if sd.exit_time is not None:
        pnl = (sd.exit_price - sd.entry) if sd.side == "BUY" else (sd.entry - sd.exit_price)
        if sd.status in ("SL", "BE") and slippage:
            pnl -= slippage
        sd.r_mult = pnl / risk
    return sd


# =============================================================================
# Position sizing
# =============================================================================
def usd_per_price_per_lot(sym, info=None):
    """$ P/L for a 1.0 price move on 1.00 lot. All three symbols are quoted in USD -> = contract size.
    If MT5 symbol info is available we use the broker's own tick value / tick size."""
    if info is not None:
        try:
            if info.trade_tick_size > 0 and info.trade_tick_value > 0:
                return info.trade_tick_value / info.trade_tick_size
        except Exception:
            pass
    return INSTRUMENTS[sym]["contract"]


def size_position(sym, entry, stop, spread, risk_usd, account, info=None, rr=None):
    rr = rr or REWARD_RISK
    spec = INSTRUMENTS[sym]
    vpp = usd_per_price_per_lot(sym, info)
    min_lot = getattr(info, "volume_min", None) or spec["min_lot"]
    step = getattr(info, "volume_step", None) or spec["lot_step"]
    contract = getattr(info, "trade_contract_size", None) or spec["contract"]
    dist = abs(entry - stop)
    comm = commission_per_lot(sym, entry)
    risk_per_lot = dist * vpp + comm
    if risk_usd is None:          # no $ risk rule: show the trade at the minimum lot
        raw = min_lot
        lots = min_lot
    else:
        raw = risk_usd / risk_per_lot if risk_per_lot > 0 else 0
        lots = math.floor(raw / step + 1e-9) * step
    max_margin_lots = math.floor((account * spec["leverage"] * MARGIN_USE_MAX) / (contract * entry) / step) * step
    capped = lots > max_margin_lots and risk_usd is not None
    lots = min(lots, max_margin_lots) if risk_usd is not None else lots
    lots = round(lots, 2)
    ok = lots >= min_lot - 1e-9
    return dict(lots=lots if ok else 0.0, raw=raw, ok=ok, min_lot=min_lot, vpp=vpp,
                risk_usd=lots * risk_per_lot if ok else 0.0,
                reward_usd=lots * (dist * rr * vpp - comm) if ok else 0.0, commission_usd=lots * comm,
                margin_capped=capped)


# =============================================================================
# Build the dashboard rows
# =============================================================================
def side_pref(trend, dxy_bias, rel, use_dxy):
    if trend == "UP":
        return "BUY"
    if trend == "DOWN":
        return "SELL"
    if use_dxy and dxy_bias in ("UP", "DOWN"):
        return ("BUY" if dxy_bias == "DOWN" else "SELL") if rel < 0 else ("BUY" if dxy_bias == "UP" else "SELL")
    return ""


def dxy_flag(side, dxy_bias, use_dxy):
    if not use_dxy or dxy_bias not in ("UP", "DOWN") or not side:
        return ""
    want = "SELL" if dxy_bias == "UP" else "BUY"
    return "" if side == want else "(against DXY - caution)"


def news_for(sym, sd: SetupDay, events, now_utc):
    ccys = INSTRUMENTS[sym]["currencies"]
    rel = [e for e in events if e["ccy"] in ccys]
    if not rel:
        return "", False
    buf = pd.Timedelta(minutes=NEWS_BUFFER_MIN)
    hot, other = [], []
    for e in rel:
        txt = f"{e['ccy']} {e['title']} {ist(e['ts'])} IST"
        if sd.e0 is not None and (sd.r0 - buf) <= e["ts"] <= (sd.e1 + buf):
            hot.append(txt)
        elif e["ts"] >= now_utc - pd.Timedelta(hours=1):
            other.append(txt)
    if hot:
        return "⚠ " + "; ".join(hot) + " - inside/near this setup's window: no entries 30 min either side", True
    if other:
        return "Later/other: " + "; ".join(other[:3]), False
    return "", False


def build_rows(mkts, dxy, mode, trade_day, now_utc, events, risk_usd, account, gold_corr, lock_reason, primary):
    rows = []
    for sym, mk in mkts.items():
        spec = INSTRUMENTS[sym]
        prev, datr = mk.prev_day(trade_day)
        price = mk.last_price()
        datr_pct = datr / price * 100 if datr == datr else np.nan
        lo_b, hi_b = spec["atr_pct_band"]
        in_play = (datr_pct == datr_pct) and lo_b <= datr_pct <= hi_b
        pivot = (prev["high"] + prev["low"] + prev["close"]) / 3 if prev is not None else np.nan
        use_dxy = dxy is not None and (sym != "XAUUSD" or (gold_corr == gold_corr and gold_corr <= GOLD_DXY_MIN_CORR))
        dxy_bias, _, _ = dxy.bias_at(now_utc.value) if dxy is not None else ("NEUTRAL", None, None)
        trend_now, ef, es = mk.trend_at(now_utc.value)
        activity = activity_ratio(mk, trade_day, now_utc) if mode != "NEXT DAY" else np.nan
        jobs = []
        if USE_PLAN:
            for pl in PLAN.get(sym, []):
                jobs.append((pl["setup"], {k: v for k, v in pl.items() if k != "setup"}, True))
            planned = {pl["setup"] for pl in PLAN.get(sym, [])}
            jobs += [(sk, SYMBOL_PARAMS.get(sym, {}), False) for sk in SCREEN_SETUPS if sk not in planned]
        else:
            jobs = [(sk, SYMBOL_PARAMS.get(sym, {}), primary.get(sym) == sk) for sk in SCREEN_SETUPS]
        for sk, params, is_prim in jobs:
            sd = run_setup_day(mk, sk, trade_day, now_utc, datr, **params)
            row = make_row(sym, sk, sd, mk, mode, now_utc, price, prev, pivot, datr, datr_pct, in_play,
                           trend_now, ef, es, dxy_bias, use_dxy, activity, events, risk_usd, account,
                           lock_reason, is_prim)
            row["_variant"] = variant_name(sd.stop_mode, sd.rr, sd.max_hold, sd.be_at)
            row["_bt"] = BT_TABLE.get(f"{sym}|{sk}|{row['_variant']}")
            rows.append(row)
    return rows


def activity_ratio(mk: Market, day: date, now_utc):
    """today's high-low since 00:00 London vs the average over previous days for the same elapsed window"""
    start = at(day, "00:00", LDN)
    end = min(now_utc, at(day, "17:00", NY))
    if end <= start + pd.Timedelta(minutes=30):
        return np.nan
    a, b = mk.slice(start, end)
    if b - a < 3:
        return np.nan
    today = mk.h[a:b].max() - mk.l[a:b].min()
    hist = []
    d = day
    for _ in range(ACTIVITY_LOOKBACK_DAYS * 2):
        d = d - timedelta(days=1)
        if d.weekday() >= 5:
            continue
        s, e = at(d, "00:00", LDN), at(d, "00:00", LDN) + (end - start)
        a2, b2 = mk.slice(s, e)
        if b2 - a2 >= 3:
            hist.append(mk.h[a2:b2].max() - mk.l[a2:b2].min())
        if len(hist) >= ACTIVITY_LOOKBACK_DAYS:
            break
    if len(hist) < 5:
        return np.nan
    return float(today / np.mean(hist))


def make_row(sym, sk, sd: SetupDay, mk, mode, now_utc, price, prev, pivot, datr, datr_pct, in_play,
             trend_now, ef, es, dxy_bias, use_dxy, activity, events, risk_usd, account, lock_reason, is_primary):
    spec = INSTRUMENTS[sym]
    st = SETUPS[sk]
    f = lambda p: fmt(p, sym)
    news_txt, news_hot = news_for(sym, sd, events, now_utc)
    pref = side_pref(trend_now, dxy_bias, spec["dxy_rel"], use_dxy)
    notes = []
    action, side, entry, stop, target = "", "", np.nan, np.nan, np.nan
    status = sd.status
    window = f"range {ist(sd.r0)}-{ist(sd.r1)} IST, entries {ist(sd.e0)}-{ist(sd.e1)} IST"

    def plan_side(s):
        if s == "BUY":
            return sd.long_trig, sd.long_stop, sd.long_dist
        return sd.short_trig, sd.short_stop, sd.short_dist

    if status == "NOT_STARTED":
        ms = sd.max_stop
        action = (f"PLAN - range forms {ist(sd.r0)}-{ist(sd.r1)} IST; then trade the 5-min close beyond it"
                  + (f" (bias {pref})" if pref else ""))
        notes.append(f"Max stop allowed ~{pips(ms, sym):.0f} pips" + (f" (${ms:.2f})" if sym == "XAUUSD" else "")
                     if ms == ms else "")
    elif status == "NO_DATA":
        action = "NO DATA - market closed/holiday or MT5 history missing"
    elif status == "FORMING":
        s = pref or "BUY"
        entry, stop, dist = plan_side(s)
        side = s
        main_txt = f"BUY above {f(sd.long_trig)}" if s == "BUY" else f"SELL below {f(sd.short_trig)}"
        other = f"SELL below {f(sd.short_trig)}" if s == "BUY" else f"BUY above {f(sd.long_trig)}"
        action = f"WAIT - range forming until {ist(sd.r1)} IST (so far: {main_txt}; alt {other})"
        if not pref:
            action = (f"WAIT - range forming until {ist(sd.r1)} IST (so far: BUY above {f(sd.long_trig)} / "
                      f"SELL below {f(sd.short_trig)})")
        if sd.skip_reason:
            action += " - SKIP likely: " + sd.skip_reason
    elif status == "SKIP":
        action = "SKIP - " + sd.skip_reason
    elif status == "ARMED":
        if pref:
            side = pref
            entry, stop, dist = plan_side(pref)
            if REQUIRE_EMA_ALIGN and trend_now in ("UP", "DOWN"):
                action = f"{pref} above {f(entry)}" if pref == "BUY" else f"{pref} below {f(entry)}"
                notes.append("Opposite side blocked by EMA trend")
            else:
                alt = f"SELL below {f(sd.short_trig)}" if pref == "BUY" else f"BUY above {f(sd.long_trig)}"
                action = (f"{pref} above {f(entry)}" if pref == "BUY" else f"{pref} below {f(entry)}") + f" | alt: {alt}"
        else:
            side = "BUY"
            entry, stop, dist = plan_side("BUY")
            action = f"BUY above {f(sd.long_trig)} | SELL below {f(sd.short_trig)} (no bias - take whichever closes first)"
            notes.append("Entry/Stop/Target columns show the BUY side; SELL side: entry "
                         f"{f(sd.short_trig)}, stop {f(sd.short_stop)}, target "
                         f"{f(sd.short_trig - sd.rr * sd.short_dist)}")
        # the chosen side itself may be too wide even if the other is ok
        if dist > sd.max_stop:
            action = f"SKIP - {side} side too wide ({pips(dist, sym):.0f} pips > max {pips(sd.max_stop, sym):.0f})"
        hold_txt = f"; close after {sd.max_hold // 60}h{sd.max_hold % 60:02d} max" if sd.max_hold else ""
        action += f" (5-min close, until {ist(sd.e1)} IST{hold_txt})" if not action.startswith("SKIP") else ""
        target = entry + sd.rr * dist if side == "BUY" else entry - sd.rr * dist
    elif status in ("IN_TRADE", "TP", "SL", "TIME", "BE"):
        side = sd.side
        entry, stop, target = sd.entry, sd.stop, sd.tp
        kind = "pullback entry" if sd.kind == "pullback" else "breakout"
        if status == "IN_TRADE" and sd.be_done:
            notes.append("Stop already moved to entry (breakeven)")
        # live check: the engine only counts CLOSED 5-min candles, so a stop/target touched in the
        # still-forming candle would otherwise show up only after that candle closes
        live_hit = ""
        if status == "IN_TRADE":
            l_bid = mk.live_bid if mk.live_bid else price
            l_ask = mk.live_ask if mk.live_ask else l_bid + (sd.spread if sd.spread == sd.spread else 0)
            exit_px = l_bid if side == "BUY" else l_ask      # BUY closes at bid, SELL closes at ask
            if (side == "BUY" and exit_px >= sd.tp) or (side == "SELL" and exit_px <= sd.tp):
                live_hit = "TARGET"
            elif (side == "BUY" and exit_px <= sd.stop) or (side == "SELL" and exit_px >= sd.stop):
                live_hit = "STOP"
        if live_hit:
            nxt = (now_utc.floor("5min") + pd.Timedelta(minutes=5))
            r_live = (sd.tp - sd.entry if side == "BUY" else sd.entry - sd.tp) / abs(sd.entry - sd.stop0) \
                if live_hit == "TARGET" else (sd.stop - sd.entry if side == "BUY" else sd.entry - sd.stop) / abs(sd.entry - sd.stop0)
            action = (f"{live_hit} REACHED (live) - {side} {kind} from {ist(sd.sig_time)} IST, about {r_live:+.2f}R. "
                      f"Your MT5 {'take-profit' if live_hit == 'TARGET' else 'stop-loss'} order should have closed it "
                      f"(live {'bid' if side == 'BUY' else 'ask'} {f(exit_px)}). Screener confirms after the {ist(nxt)} IST candle close. No re-entry.")
        elif status == "IN_TRADE" and now_utc >= sd.e1:
            cur = price
            r_now = ((cur - sd.entry) if side == "BUY" else (sd.entry - cur)) / abs(sd.entry - sd.stop0)
            action = (f"IN TRADE if you took it ({side} {kind} {ist(sd.sig_time)} IST, now {r_now:+.2f}R) - hold SL/TP, "
                      f"close by {ist(sd.x)} IST at the latest. Entry window closed: no new entry")
        elif status == "IN_TRADE":
            cur = price
            run = (cur - sd.entry) if side == "BUY" else (sd.entry - cur)
            r_now = run / abs(sd.entry - sd.stop0)
            notes.append(f"Time exit: close at {ist(sd.x)} IST if stop/target not hit")
            if r_now < -0.25:
                action = (f"TRIGGERED {ist(sd.sig_time)} IST ({kind}) but price fell back ({r_now:+.2f}R). If you're in: "
                          f"keep SL/TP. If not: don't enter - failed-breakout risk")
            elif r_now <= CHASE_LIMIT_R and sd.kind == "breakout":
                action = (f"{side} NOW ok - triggered {ist(sd.sig_time)} IST at {f(sd.entry)} ({kind}); "
                          f"price {f(cur)} is {r_now:+.2f}R from entry")
            else:
                lvl = sd.hi if side == "BUY" else sd.lo
                lvl_t = lvl + sd.buffer if side == "BUY" else lvl - sd.buffer
                action = (f"TRIGGERED {ist(sd.sig_time)} IST ({kind}, now {r_now:+.2f}R). If you're in: hold SL/TP. "
                          f"If not: WAIT for pullback to ~{f(lvl)}, then {side} {'above' if side == 'BUY' else 'below'} {f(lvl_t)}")
        else:
            word = {"TP": "TARGET HIT", "SL": "STOPPED OUT", "TIME": "TIME EXIT", "BE": "BREAKEVEN STOP"}[status]
            action = f"DONE - {side} {kind} {ist(sd.sig_time)} IST -> {word} {ist(sd.exit_time)} IST ({sd.r_mult:+.2f}R). No re-entry."
    elif status == "PULLBACK_WAIT":
        side = sd.side
        entry = sd.pb_trigger
        a15 = sd.atr15 if sd.atr15 == sd.atr15 else 0
        stop = sd.pb_level - PULLBACK_STOP_M15_ATR * a15 - sd.spread if side == "BUY" else \
            sd.pb_level + PULLBACK_STOP_M15_ATR * a15 + sd.spread
        dist = abs(entry + (sd.spread if side == "BUY" else 0) - stop)
        target = entry + sd.rr * dist if side == "BUY" else entry - sd.rr * dist
        action = (f"WAIT for pullback to ~{f(sd.pb_level)} (range edge / 20 EMA), then {side} "
                  f"{'above' if side == 'BUY' else 'below'} {f(entry)} - breakout at {ist(sd.sig_time)} IST ran too far to chase")
    elif status == "NO_TRADE":
        action = "NO TRADE - " + (sd.skip_reason or "no valid breakout close in the entry window")
        if sd.ignored:
            action += f" (ignored against-trend: {', '.join(sd.ignored)})"

    # in-play / guards
    if not in_play and status not in ("NO_DATA",) and not action.startswith(("DONE", "SKIP")):
        why = f"daily ATR {datr_pct:.2f}% outside {spec['atr_pct_band'][0]}-{spec['atr_pct_band'][1]}%" \
            if datr_pct == datr_pct else "no ATR"
        action = f"SKIP - not in play ({why})"
    # sizing
    lots = risk_d = reward_d = np.nan
    risk_p = np.nan
    if side and entry == entry and stop == stop and not action.startswith(("SKIP", "NO TRADE", "NO DATA")):
        fill = entry + sd.spread if (side == "BUY" and status not in ("IN_TRADE", "TP", "SL", "TIME", "BE")) else entry
        stop_for_size = sd.stop0 if sd.stop0 == sd.stop0 else stop
        sz = size_position(sym, fill, stop_for_size, sd.spread, risk_usd, account, mk.sym_info, rr=sd.rr)
        risk_p = pips(abs(fill - stop_for_size), sym)
        if not sz["ok"]:
            min_risk = sz["min_lot"] * (abs(fill - stop_for_size) * sz["vpp"] + commission_per_lot(sym, fill))
            stop_txt = f"${abs(fill - stop_for_size):.2f}" if sym == "XAUUSD" else f"{risk_p:.0f} pips"
            if not action.startswith("DONE"):
                action = (f"SKIP - stop {stop_txt} too big: even {sz['min_lot']:.2f} lot would risk ${min_risk:.2f} "
                          f"(> your ${risk_usd:.2f})")
            else:
                action += (f" NOTE: you could NOT take this one - stop {stop_txt} means even {sz['min_lot']:.2f} lot "
                           f"risks ${min_risk:.2f}, more than your ${risk_usd:.2f}.")
        else:
            lots, risk_d, reward_d = sz["lots"], sz["risk_usd"], sz["reward_usd"]
            if sz["margin_capped"]:
                notes.append("Lots capped by leverage/margin limit")
    # flags
    flag = dxy_flag(side, dxy_bias, use_dxy)
    if flag and not action.startswith(("SKIP", "NO ", "DONE", "PLAN", "TARGET REACHED", "STOP REACHED")):
        action += " " + flag
    if trend_now in ("UP", "DOWN") and side and not action.startswith(("SKIP", "NO ", "DONE", "PLAN", "TARGET REACHED", "STOP REACHED")):
        if (side == "BUY" and trend_now == "DOWN") or (side == "SELL" and trend_now == "UP"):
            action += " (against M15 EMA trend - caution)"
    if news_hot and not action.startswith(("SKIP", "NO ", "DONE", "TARGET REACHED", "STOP REACHED")):
        action += " (NEWS - see warning)"
    if lock_reason and not action.startswith(("SKIP", "NO ", "DONE", "PLAN")):
        action = f"STOP FOR TODAY ({lock_reason}) - was: " + action
    if sd.narrow and status not in ("NOT_STARTED", "NO_DATA"):
        notes.append("Narrow range - false breakouts more likely")
    if sd.ignored and status not in ("NO_TRADE",):
        notes.append("Ignored against-trend break(s): " + ", ".join(sd.ignored))
    if sym == "XAUUSD" and not use_dxy and dxy_bias:
        notes.append("DXY link to gold weak recently - DXY flag not used")
    if not is_primary:
        notes.append("Secondary setup for this symbol (not the best-tested)")
    if sd.be_at and side and entry == entry and stop == stop and status in ("ARMED", "IN_TRADE", "PULLBACK_WAIT", "FORMING"):
        be_lvl = entry + sd.be_at * abs(entry - stop) if side == "BUY" else entry - sd.be_at * abs(entry - stop)
        notes.append(f"Move stop to entry once price reaches {f(be_lvl)} (+{sd.be_at:g}R)")
    if not USE_PLAN and sym in UNPROVEN and not action.startswith(("SKIP", "NO ", "DONE", "STOP")):
        action += " (no tested edge - watch/paper only)"
        notes.append("Back-test found no robust edge for this symbol")

    # score for default sort (higher = more interesting)
    score = 0
    if action.startswith(("BUY", "SELL")):
        score += 50
    elif action.startswith("WAIT for pullback"):
        score += 40
    elif action.startswith(("TRIGGERED", "IN TRADE")):
        score += 35
    elif action.startswith("WAIT"):
        score += 30
    elif action.startswith("PLAN"):
        score += 25
    elif action.startswith(("DONE", "TARGET REACHED", "STOP REACHED")):
        score += 10
    elif action.startswith("STOP FOR TODAY"):
        score += 5
    score += 15 if is_primary else 0
    if activity == activity:
        score += min(10, max(0, (activity - 0.8) * 20))
    if flag:
        score -= 10
    if news_hot:
        score -= 5
    if not USE_PLAN and sym in UNPROVEN:
        score -= 20

    datr_txt = (f"{pips(datr, sym):.0f} pips ({datr_pct:.2f}%)" if sym != "XAUUSD"
                else f"${datr:.2f} ({datr_pct:.2f}%)") if datr == datr else ""
    rng_w = sd.hi - sd.lo if sd.hi == sd.hi else np.nan
    row = {
        "Action": action,
        "Symbol": sym,
        "Setup": ("★ " if is_primary else "") + st["name"],
        "Window (IST)": window,
        "Side": side,
        "Entry": f(entry),
        "Stop": f(stop),
        "Target": f(target),
        "Lots": f"{lots:.2f}" if lots == lots else "",
        "Risk $": f"{risk_d:.2f}" if risk_d == risk_d else "",
        "Risk pips": f"{risk_p:.1f}" if risk_p == risk_p else "",
        "Reward $": f"{reward_d:.2f}" if reward_d == reward_d else "",
        "Range High": f(sd.hi),
        "Range Low": f(sd.lo),
        "Range pips": f"{pips(rng_w, sym):.1f}" if rng_w == rng_w else "",
        "Range % dATR": f"{rng_w / datr * 100:.0f}%" if (rng_w == rng_w and datr == datr) else "",
        "Daily ATR": datr_txt,
        "Max stop pips": f"{pips(sd.max_stop, sym):.0f}" if sd.max_stop == sd.max_stop else "",
        "Spread pips": f"{pips(sd.spread, sym):.1f}" if sd.spread == sd.spread else "",
        "M15 trend": trend_now + (f" (20EMA {f(ef)} / 50EMA {f(es)})" if ef == ef else ""),
        "DXY": (dxy_bias if use_dxy else f"{dxy_bias} (not used)") if dxy_bias else "n/a",
        "Activity": f"{activity:.2f}x" if activity == activity else "",
        "Prev Day H/L": f"{f(prev['high'])} / {f(prev['low'])}" if prev is not None else "",
        "Pivot": f(pivot),
        "Price": f(price),
        "News": news_txt,
        "Notes": "; ".join(n for n in notes if n),
        "Status": status,
        "Score": round(score, 1),
        "Chart": f"https://www.tradingview.com/chart/?symbol={spec['tv']}",
    }
    return row


# =============================================================================
# Dashboard
# =============================================================================
COLUMN_HELP = [
    ("Action", "What to do, in plain words. 'BUY above X' = buy only if a 5-minute candle CLOSES above X "
               "(chart/bid price). 'WAIT for pullback' = the breakout already ran too far; wait for price to come "
               "back to the broken range edge or 20 EMA and bounce. 'SKIP' = no trade (reason given). 'DONE' = the setup "
               "already played out today. Flags in brackets are cautions, not blocks."),
    ("Symbol / Setup", "Instrument and which opening range is used. ★ = the default (best-tested) setup for that symbol."),
    ("Window (IST)", "When the range is measured and when entries are allowed, in Indian time."),
    ("Entry", "Trigger level for the 5-min candle close. Your buy fills at the ask (≈ entry + spread); this is already in the risk."),
    ("Stop", "Other side of the range, the range midpoint ('mid'), or k × 15-min ATR beyond the entry ('ATR' = tight scalping stop), ± spread. Place it at once in MT5."),
    ("Target", f"Entry ± target-R × (entry-to-stop distance); default {REWARD_RISK:g}R. " + (f"Trades still open after {MAX_HOLD_MIN} min are closed at market." if MAX_HOLD_MIN else "No time limit: trades run to stop, target or the setup's exit time.")),
    ("Lots", "If a $ risk per trade is set in CONFIG: size so the stop loses that amount (rounded down). If not (current setting): always 0.01 - the minimum lot - so you can scale it yourself."),
    ("Risk $ / Risk pips", "Money (for the Lots shown) and pips lost if the stop is hit, incl. spread and commission ($4/lot EURUSD/GBPUSD, 0.002% of value on gold). With 0.01 lot shown: for 0.05 lot multiply Risk $ and Reward $ by 5."),
    ("Reward $", "Money made if the target is hit."),
    ("Range High / Low / pips", "The opening range. 'Range % dATR' = range size as a share of the daily ATR."),
    ("Daily ATR", "Average daily movement (14 days). 'In play' requires daily ATR % inside a sweet spot per symbol."),
    ("Max stop pips", f"Largest stop allowed = {MAX_STOP_DAILY_ATR_FRAC:.0%} of daily ATR. Bigger -> SKIP (range too wide)."),
    ("Spread pips", "Current (live MT5) spread. Included in the buffer, the stop and the risk."),
    ("M15 trend", f"UP if 20 EMA > 50 EMA and price > 20 EMA on 15-min candles; DOWN the opposite; else MIXED. "
                  f"Replaces VWAP. {'Breakouts against it are ignored.' if REQUIRE_EMA_ALIGN else 'Used as a caution flag.'}"),
    ("DXY", "US Dollar Index direction (UP/DOWN/NEUTRAL). EURUSD, GBPUSD and usually gold move opposite to DXY. "
            "A trade in the same direction as DXY's push gets '(against DXY - caution)'. Replaces 'Nifty direction'."),
    ("Activity", "Today's high-low so far vs the average for the same time of day over 20 days. "
                 "1.0x = normal, >1.2x = more active than usual (good for breakouts). Replaces relative volume."),
    ("Prev Day H/L, Pivot", "Yesterday's high/low and classic pivot (H+L+C)/3. Common reaction levels - watch them near your target."),
    ("News", "High-impact USD/EUR/GBP events today (ForexFactory + your manual list). ⚠ = inside or within 30 min of this setup's window. "
             "Not blocked - your call. Safer: no entries 30 min either side."),
    ("Notes / Status", "Extra info. Status is the engine's internal state (FORMING, ARMED, IN_TRADE, TP, SL, ...)."),
    ("Chart", "Opens the symbol on TradingView (OANDA feed - small price differences vs your broker are normal)."),
]


TABLE_COLS = ["Action", "Symbol", "Setup", "Window (IST)", "Entry", "Stop", "Target", "Lots", "Risk $", "Risk pips",
              "Reward $", "Range High", "Range Low", "Range pips", "Range % dATR", "Daily ATR", "Max stop pips",
              "Spread pips", "M15 trend", "DXY", "Activity", "Prev Day H/L", "Pivot", "Price", "News", "Notes",
              "Status", "Score", "Chart"]


def render_html(ctx, rows):
    e = html.escape
    cols = TABLE_COLS

    def cls(a):
        if a.startswith("STOP FOR TODAY"):
            return "lock"
        if a.startswith(("DONE", "IN TRADE", "TARGET REACHED", "STOP REACHED")):
            return "done"
        if a.startswith(("SKIP", "NO ")):
            return "skip"
        if a.startswith("BUY") or " BUY" in a[:12] or a.startswith("TRIGGERED") and "BUY" in a:
            return "buy"
        if a.startswith("SELL") or a.startswith("TRIGGERED") and "SELL" in a:
            return "sell"
        if a.startswith(("WAIT", "PLAN")):
            return "wait"
        if a.startswith(("DONE", "IN TRADE")):
            return "done"
        return "skip"

    body = []
    for r in sorted(rows, key=lambda r: -r["Score"]):
        tds = []
        for c in cols:
            v = r[c]
            if c == "Chart":
                tds.append(f'<td><a href="{e(v)}" target="_blank">TradingView</a></td>')
            elif c == "Action":
                tds.append(f'<td class="act {cls(v)}">{e(v)}</td>')
            elif c == "News" and str(v).startswith("⚠"):
                tds.append(f'<td class="warn">{e(str(v))}</td>')
            else:
                tds.append(f"<td>{e(str(v))}</td>")
        body.append("<tr>" + "".join(tds) + "</tr>")
    head = "".join(f'<th onclick="sortT({i})">{e(c)}</th>' for i, c in enumerate(cols))

    cards = "".join(f'<div class="card"><div class="k">{e(k)}</div><div class="v">{v}</div>'
                    f'<div class="s">{e(s)}</div></div>' for k, v, s in ctx["cards"])
    sess = "".join(f"<tr><td>{e(n)}</td><td>{a}</td><td>{b}</td></tr>" for n, a, b in ctx["sessions"])
    news = "".join(f"<li>{e(ist(x['ts']))} IST - {e(x['ccy'])} {e(x['title'])}</li>" for x in ctx["events"]) \
        or "<li>No high-impact USD/EUR/GBP events found for this trading day.</li>"
    helpt = "".join(f"<tr><td><b>{e(k)}</b></td><td>{e(v)}</td></tr>" for k, v in COLUMN_HELP)
    banners = "".join(f'<div class="banner {c}">{e(t)}</div>' for c, t in ctx["banners"])

    # ---- SIMPLE VIEW: one card per instrument, its best-tested (★) setup only ----
    simple = []
    for r in [x for x in rows if x["Setup"].startswith("★")]:
        sym = r["Symbol"]
        a = r["Action"]
        bt = r.get("_bt")
        if USE_PLAN:
            if not bt:
                watch, tag = True, '<span class="tag grey">not back-tested yet - paper only</span>'
            elif bt["expectancy_r"] >= MIN_EDGE_R and bt.get("oos_exp_r", 0) > 0 and bt["trades"] >= BACKTEST_MIN_TRADES:
                watch, tag = False, f'<span class="tag green">tested edge {bt["expectancy_r"]:+.2f}R / {bt["trades"]} trades</span>'
            elif bt["expectancy_r"] > 0:
                watch, tag = False, f'<span class="tag amber">weak edge {bt["expectancy_r"]:+.2f}R / {bt["trades"]} trades</span>'
            else:
                watch, tag = True, f'<span class="tag grey">no edge in back-test ({bt["expectancy_r"]:+.2f}R)</span>'
        else:
            watch = sym in UNPROVEN
            tag = ('<span class="tag grey">watch only - no tested edge</span>' if watch
                   else '<span class="tag green">tradable setup</span>')
        nums = ""
        if r["Entry"] and not a.startswith(("SKIP", "NO ", "PLAN", "DONE")):
            nums = (f'<div class="nums"><div><span>Entry</span>{e(r["Entry"])}</div><div><span>Stop</span>{e(r["Stop"])}</div>'
                    f'<div><span>Target</span>{e(r["Target"])}</div><div><span>Lots</span>{e(r["Lots"] or "-")}</div>'
                    f'<div><span>Risk</span>${e(r["Risk $"] or "-")}</div><div><span>Reward</span>${e(r["Reward $"] or "-")}</div></div>')
        news_line = f'<div class="nw">{e(r["News"])}</div>' if str(r["News"]).startswith("⚠") else ""
        if "Move stop to entry" in r["Notes"] or "Time exit" in r["Notes"]:
            news_line += "".join(f'<div class="sm" style="margin-top:8px">{e(n)}</div>' for n in r["Notes"].split("; ")
                                 if n.startswith(("Move stop", "Time exit")))
        simple.append(f'<div class="scard {"dim" if watch else ""}"><div class="sh"><b>{sym}</b> {tag}'
                      f'<a href="{e(r["Chart"])}" target="_blank">chart</a></div>'
                      f'<div class="sm">{e(r["Setup"].lstrip("★ "))} · {e(r["Window (IST)"])}<br>{e(r.get("_variant", ""))}</div>'
                      f'<div class="big act {cls(a)}">{e(a)}</div>{nums}{news_line}</div>')
    simple_html = "".join(simple)

    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Forex Screener - {e(ctx['mode'])} - {e(ctx['now_ist'])}</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;700&family=Space+Grotesk:wght@400;500;700&display=swap" rel="stylesheet">
<style>
:root{{--bg:#0D1117;--panel:#161B22;--line:#2A313C;--txt:#F0F3F6;--body:#B8C1CC;--mut:#9AA4B2;--org:#FF8A3D;--blu:#4DA3FF;--zone:#1F3A5C;--amb:#FFB020;
--sans:'Space Grotesk',system-ui,sans-serif;--mono:'JetBrains Mono',ui-monospace,monospace}}
*{{box-sizing:border-box}} body{{margin:0;font:15px/1.45 var(--sans);background:var(--bg);color:var(--body)}}
header{{padding:28px 32px 22px;border-bottom:2px solid var(--line);display:flex;justify-content:space-between;align-items:flex-end;flex-wrap:wrap;gap:12px}}
.eb{{font:700 12px/1 var(--mono);color:var(--org);text-transform:uppercase;letter-spacing:.06em;margin-bottom:10px}}
h1{{margin:0;font:700 30px/1.05 var(--sans);letter-spacing:-.02em;color:var(--txt)}}
h2{{font:700 12px/1 var(--mono);color:var(--org);text-transform:uppercase;letter-spacing:.06em;margin:34px 0 12px}}
.mut{{color:var(--mut)}} .hmeta{{font:500 12.5px/1.6 var(--mono);color:var(--mut)}}
main{{padding:0 32px 40px;max-width:1500px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:20px;margin-top:16px}}
.card{{background:var(--panel);border:2px solid var(--line);border-radius:20px;padding:16px 18px}}
.card .k{{color:var(--mut);font-size:13px}} .card .v{{font:700 20px/1.3 var(--mono);color:var(--txt);margin:4px 0}} .card .s{{color:var(--mut);font-size:12.5px}}
.banner{{margin-top:14px;padding:12px 16px;border-radius:20px;background:var(--panel);border:2px solid var(--line);color:var(--txt);font-weight:500}}
.banner.red{{border-color:var(--org)}} .banner.amber{{border-color:var(--amb)}} .banner.blue{{border-color:var(--blu)}}
.grid2{{display:grid;grid-template-columns:1.3fr 1fr;gap:20px}} @media(max-width:900px){{.grid2{{grid-template-columns:1fr}}}}
.box{{background:var(--panel);border:2px solid var(--line);border-radius:20px;padding:14px 20px}} .box ul,.box ol{{margin:6px 0;padding-left:20px}} .box li{{margin:4px 0}}
.box b{{color:var(--txt)}}
.tw{{overflow:auto;border:2px solid var(--line);border-radius:20px;max-height:75vh}}
table{{border-collapse:collapse;width:100%}} th,td{{padding:9px 11px;border-bottom:2px solid var(--line);text-align:left;vertical-align:top;white-space:nowrap}}
#t td{{font:500 13px/1.45 var(--mono);color:var(--txt)}}
#t td:nth-child(1){{white-space:normal;min-width:330px;max-width:460px;font-family:var(--sans);font-size:14px}}
#t td:nth-child(3),#t td:nth-child(4),#t td:nth-child(25),#t td:nth-child(26){{font-family:var(--sans);color:var(--body)}}
#t td:nth-child(6),#t td:nth-child(9){{color:var(--org)}} #t td:nth-child(7),#t td:nth-child(11){{color:var(--blu)}}
#t td:nth-child(25),#t td:nth-child(26){{white-space:normal;min-width:260px}}
th{{position:sticky;top:0;background:var(--panel);cursor:pointer;font:700 11px/1.2 var(--mono);text-transform:uppercase;letter-spacing:.04em;color:var(--mut)}} th:hover{{color:var(--txt)}}
tr:hover td{{background:#131820}}
.act{{font-weight:700;border-left:4px solid var(--line)}} .act.buy{{border-color:var(--blu);color:var(--blu)}} .act.sell{{border-color:var(--org);color:var(--org)}}
.act.wait{{border-color:var(--amb);color:var(--amb)}} .act.done{{border-color:var(--mut);color:var(--txt)}} .act.skip{{color:var(--mut)}} .act.lock{{border-color:var(--org);color:var(--mut)}}
#t td.act.buy{{color:var(--blu)}} #t td.act.sell{{color:var(--org)}} #t td.act.wait{{color:var(--amb)}} #t td.act.skip,#t td.act.lock{{color:var(--mut)}}
td.warn{{color:var(--amb)!important;white-space:normal}} a{{color:var(--blu);text-decoration:none}} a:hover{{text-decoration:underline}}
.small td{{white-space:normal}} .small td,.small th{{border-bottom-width:1px}} code{{font-family:var(--mono);background:var(--bg);padding:1px 6px;border-radius:6px}}
footer{{color:var(--mut);font-size:13px;padding:18px 32px;border-top:2px solid var(--line);display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}}
footer .h{{font:700 13px var(--mono);color:var(--txt)}}
.strip{{display:flex;flex-wrap:wrap;gap:20px;margin-top:20px}} .strip div{{background:var(--panel);border:2px solid var(--line);border-radius:20px;padding:12px 20px;font:700 17px/1.3 var(--sans);color:var(--txt)}}
.strip span,.nums span{{display:block;color:var(--mut);font:400 12.5px/1.4 var(--sans);margin-bottom:2px}}
.scards{{display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:20px;margin-top:20px}}
.scard{{background:var(--panel);border:2px solid var(--line);border-radius:24px;padding:22px 24px}} .scard.dim{{opacity:.7}}
.sh{{display:flex;align-items:center;gap:10px;font:700 22px var(--mono);color:var(--txt)}} .sh a{{margin-left:auto;font:500 13px var(--sans)}} .sm{{color:var(--mut);font-size:13px;margin:6px 0 14px}}
.tag{{font:700 11px/1 var(--mono);padding:6px 11px;border-radius:999px;border:2px solid var(--line);color:var(--mut);text-transform:uppercase;letter-spacing:.03em}}
.tag.green{{border-color:var(--blu);color:var(--blu)}} .tag.grey{{color:var(--mut)}} .tag.amber{{border-color:var(--amb);color:var(--amb)}}
.big{{font-size:16px;padding:12px 14px;background:var(--bg);border-radius:12px}}
.nums{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:14px;font:700 18px/1.3 var(--mono);color:var(--txt)}}
.nums div{{background:var(--bg);border:2px solid var(--line);border-radius:14px;padding:10px 12px}}
.nums div:nth-child(2),.nums div:nth-child(5){{color:var(--org)}} .nums div:nth-child(3),.nums div:nth-child(6){{color:var(--blu)}}
.nw{{margin-top:12px;color:var(--amb);font-size:13px}}
details{{margin-top:30px}} summary{{cursor:pointer;color:var(--blu);font:700 13px var(--mono);text-transform:uppercase;letter-spacing:.04em;padding:10px 0}}
</style></head><body>
<header><div><div class="eb">01 — Intraday screener · {e(ctx['mode'])}</div><h1>EURUSD · GBPUSD · XAUUSD</h1>
<div class="hmeta" style="margin-top:10px">{e(ctx['now_ist'])} · London {e(ctx['now_ldn'])} · New York {e(ctx['now_ny'])} · Trading day {e(ctx['trade_day'])}</div></div>
<div class="hmeta">Data: {e(ctx['data_src'])}<br>DXY: {e(ctx['dxy_src'])}</div></header>
<main>
{banners}
<div class="strip"><div><span>Mode</span>{e(ctx['mode'])}</div>{ctx['risk_strip']}<div><span>Today</span>{ctx['today_txt']}</div></div>
<div class="scards">{simple_html}</div>
<div class="mut" style="margin-top:10px">Enter only on a 5-minute candle CLOSE beyond the entry · set stop &amp; target at once{ctx['loss_rule_txt']}.</div>

<details><summary>Show details — all setups, rules, sessions, news, column help</summary>
<div class="cards">{cards}</div>
<h2>02 — All setups · click a column to sort</h2>
<div class="tw"><table id="t"><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>

<div class="grid2">
<div><h2>03 — Rules · read before every trade</h2><div class="box"><ol>
<li>Only enter on a <b>5-minute candle CLOSE</b> beyond the trigger - not on a wick. No entries in the first 15 minutes of the Frankfurt/London open (07:00-07:15 London).</li>
<li>Place the <b>stop and target immediately</b> when you enter. Never widen a stop.</li>
{ctx['risk_rules_html']}
<li>Don't chase: if price is already more than {CHASE_LIMIT_R}R past the trigger, wait for the pullback entry.</li>
<li>One trade per setup per symbol per day - after DONE, no re-entry. EURUSD and GBPUSD move together: a BUY on both is nearly double risk - take the better one.</li>
<li>Avoid new entries 30 min before/after a ⚠ high-impact event. Close anything still open by the setup's exit time ({e(ctx['exit_note'])}).</li>
<li>Prop rules ({e(ctx['prop_note'])}) override this screener.</li>
</ol></div>
<h2>04 — Formulas</h2><div class="box small"><ul>
<li><b>Buffer</b> = spread + {BUFFER_M15_ATR_FRAC} × M15 ATR. <b>BUY trigger</b> = range high + buffer. <b>SELL trigger</b> = range low − buffer.</li>
<li><b>Stop</b> = other side of the range ∓ spread. <b>Target</b> = entry ± R-multiple × (entry − stop). <b>Max hold</b>: {f"close at market {MAX_HOLD_MIN} min after entry" if MAX_HOLD_MIN else "none - hold to stop, target or setup exit time"}.</li>
<li><b>Lots</b> = Risk $ ÷ (stop distance in price × $ per 1.0 move per lot + commission per lot), rounded down to 0.01. Commission: $4/lot round turn on EURUSD/GBPUSD; gold 0.002% of value (≈ $8/lot at $4,000).</li>
<li>EURUSD / GBPUSD: 1 lot = 100,000 units → $10 per pip (1 pip = 0.0001). Example: $25 risk, 20-pip stop → 25 ÷ (20 × 10) = 0.12 lots.</li>
<li>XAUUSD: 1 lot = 100 oz → $100 per $1.00 move ($10 per 'pip' of $0.10). Example: $25 risk, $6.00 stop → 25 ÷ (6 × 100) = 0.04 lots.</li>
<li>Lots are also capped so margin ≤ {MARGIN_USE_MAX:.0%} of the account at the leverage set in CONFIG.</li>
</ul></div></div>
<div><h2>05 — Sessions · {e(ctx['trade_day'])} · IST</h2><div class="box"><table class="small"><tr><th>Session</th><th>Start</th><th>End</th></tr>{sess}</table>
<div class="mut" style="margin-top:6px">UK and US daylight saving are handled automatically.</div></div>
<h2>06 — News · {e(ctx['trade_day'])}</h2><div class="box"><ul>{news}</ul><div class="mut">{e(ctx['news_note'])}</div></div></div>
</div>

<h2>07 — What every column means</h2><div class="box"><table class="small">{helpt}</table></div>
</details>
</main>
<footer><span class="h">@fyisavin_fx</span><span>Not financial advice. Trading carries risk. Back-test results are not a guarantee — paper trade at least 20 sessions first.</span><span style="font-family:var(--mono)">{e(ctx['now_ist'])}</span></footer>
<script>
let dir={{}};
function sortT(n){{const t=document.getElementById('t'),b=t.tBodies[0],r=[...b.rows];dir[n]=!dir[n];
const num=s=>{{const x=parseFloat(String(s).replace(/[^0-9.\\-]/g,''));return isNaN(x)?null:x}};
r.sort((a,c)=>{{let x=a.cells[n].innerText,y=c.cells[n].innerText,nx=num(x),ny=num(y);
let v=(nx!==null&&ny!==null&&!/[A-Za-z]{{3}}/.test(x))?nx-ny:x.localeCompare(y);return dir[n]?v:-v}});r.forEach(x=>b.appendChild(x))}}
</script></body></html>"""


# =============================================================================
# Main
# =============================================================================
def load_primary():
    prim = dict(PRIMARY_SETUP)
    note = "defaults (not yet back-tested)"
    p = os.path.join(OUT_DIR, "backtest_results.json")
    if AUTO_PRIMARY_FROM_BACKTEST and os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                res = json.load(f)
            BT_TABLE.update(res.get("table", {}))
            if USE_PLAN:
                return prim, f"your PLAN in CONFIG (back-test {res.get('generated', '')} shown per card)"
            used = []
            for sym, best in res.get("best", {}).items():
                ok = (best and best.get("trades", 0) >= BACKTEST_MIN_TRADES and best.get("expectancy_r", 0) >= MIN_EDGE_R
                      and best.get("out_of_sample_exp_r", 0) > 0 and best.get("setup") in SETUPS)
                if not ok:
                    UNPROVEN.add(sym)
                if ok and "stop_mode" in best:
                    SYMBOL_PARAMS[sym] = dict(stop_mode=best["stop_mode"], rr=best["rr"], max_hold=best["max_hold"])
                if ok:
                    prim[sym] = best["setup"]
                    if best["setup"] not in SCREEN_SETUPS:
                        SCREEN_SETUPS.append(best["setup"])
                    used.append(f"{sym}:{best['setup']}" + (f" {best.get('variant', '')}" if best.get("variant") else ""))
            note = f"from back-test {res.get('generated', '')}" + (f" ({', '.join(used)})" if used else
                                                                    " - no setup passed, using defaults")
        except Exception:
            pass
    return prim, note


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    global DATA_SOURCE
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", action="store_true", help="use simulated data (testing only)")
    ap.add_argument("--now", help='pretend IST time, e.g. "2026-11-27 14:05"')
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--email", action="store_true", help="email the result (needs email_settings.ini)")
    ap.add_argument("--source", choices=["MT5", "TWELVEDATA", "SIM"], help="override DATA_SOURCE")
    ap.add_argument("--json", help="also write a JSON summary for the phone app to this path")
    ap.add_argument("--outdir", help="write dashboard/CSV to this folder instead of output/ (used by phone sync)")
    ap.add_argument("--no-history", action="store_true", help="don't save a copy in output/history/")
    ap.add_argument("--public", action="store_true", help="hide your MT5 balance and today's trades/P&L (phone page is public)")
    args = ap.parse_args()
    res_dir = os.path.abspath(args.outdir) if args.outdir else OUT_DIR
    os.makedirs(res_dir, exist_ok=True)
    if args.source:
        DATA_SOURCE = args.source
    if args.sim:
        DATA_SOURCE = "SIM"
    now_utc = pd.Timestamp(args.now).tz_localize(IST).tz_convert(UTC) if args.now else pd.Timestamp.now(tz=UTC)
    os.makedirs(os.path.join(OUT_DIR, "history"), exist_ok=True)
    mode, trade_day, mode_txt = get_mode(now_utc)
    print(f"Forex screener | {ist_full(now_utc)} | mode {mode} | trading day {trade_day}")

    banners, src, account_live, deals = [], None, None, None
    mkts = {}
    if DATA_SOURCE == "TWELVEDATA":
        errs = []
        for sym in INSTRUMENTS:
            try:
                df, last = twelvedata_m5(sym)
                spr = INSTRUMENTS[sym]["fallback_spread"]
                mkts[sym] = Market(sym, df, last, last + spr, None)
                print(f"  {sym}: {len(df)} M5 bars from Twelve Data")
            except Exception as ex:
                errs.append(str(ex))
                banners.append(("red", f"{sym}: {ex}"))
                print("  ", sym, ex)
        if not mkts:
            msg = "; ".join(errs)
            print("ERROR:", msg)
            if args.json:
                write_app_json(args.json, now_utc, mode, trade_day, mode_txt, "Twelve Data", [], [("red", msg)], error=msg)
            sys.exit(1)
        dxy, dxy_err = load_dxy(None)
        data_src = "Twelve Data free feed (not your MT5 broker - levels can differ by a few pips/dollars)"
        banners.append(("amber", "Cloud data (Twelve Data). Prices can differ slightly from your MT5 broker - check levels on your MT5 chart before entering."))
    elif DATA_SOURCE == "SIM":
        data, dxy_raw = simulate_all(now_utc)
        for sym, df in data.items():
            mkts[sym] = Market(sym, df)
        dxy, dxy_err = DXY(dxy_raw, "SIMULATED"), ""
        data_src = "SIMULATED DATA (random walk) - NOT REAL PRICES"
        banners.append(("red", "SIMULATED DATA - these levels are NOT real market prices. Test mode only."))
    else:
        try:
            src = MT5Source()
        except Exception as ex:
            print("ERROR:", ex)
            write_error_page(str(ex), now_utc, args)
            if args.email:
                send_email(f"Forex Screener ERROR - {ist_full(now_utc)}",
                           f"<p style='font-family:Arial'>The screener could not get data from MT5:</p>"
                           f"<p style='font-family:Arial;color:#b00020'>{html.escape(str(ex))}</p>"
                           f"<p style='font-family:Arial'>Is MetaTrader 5 open and logged in on your PC?</p>", [])
            sys.exit(1)
        for sym in INSTRUMENTS:
            try:
                df, bid, ask, info, name = src.m5(sym)
                mkts[sym] = Market(sym, df, bid, ask, info)
                print(f"  {sym}: {len(df)} M5 bars from MT5 symbol {name}")
            except Exception as ex:
                banners.append(("red", f"{sym}: {ex}"))
                print("  ", sym, ex)
        acc = src.account
        account_live = acc
        data_src = (f"MT5 {getattr(acc, 'server', '')} #{getattr(acc, 'login', '')} - server time "
                    f"{src.offset_mode[0]}{'' if src.offset_mode[1] is None else ' ' + str(src.offset_mode[1]) + 'h'}")
        dxy, dxy_err = load_dxy(src)
        deals = src.todays_deals(trade_day if mode == "LIVE" else ny_close_label(pd.DatetimeIndex([now_utc]))[0].date())
    if dxy is None:
        banners.append(("amber", f"DXY unavailable ({dxy_err or 'off'}) - DXY flags disabled."))

    primary, primary_note = load_primary()
    account = ACCOUNT_SIZE
    if RISK_BASE == "balance" and account_live is not None:
        account = float(account_live.balance)
    risk_usd = risk_per_trade_usd(account)
    daily_loss_usd = daily_max_loss_usd(account)
    risk_note = (f"{risk_usd / account * 100:.2f}% of ${account:,.0f}" if risk_usd else "no $ risk rule - shown per 0.01 lot")

    events, news_note = load_news(trade_day, now_utc)
    if NEWS_TODAY == "yes":
        news_note = (news_note + " | Manual flag: NEWS TODAY = yes").strip(" |")
        banners.append(("amber", "You flagged NEWS TODAY - be extra careful around release times."))

    gold_corr, ncorr = (gold_dxy_corr(mkts["XAUUSD"], dxy) if (dxy is not None and "XAUUSD" in mkts) else (np.nan, 0))

    lock = ""
    if deals and mode == "LIVE":
        if MAX_TRADES_PER_DAY and deals["trades"] >= MAX_TRADES_PER_DAY:
            lock = f"{deals['trades']} trades taken"
        elif STOP_AFTER_CONSECUTIVE_LOSSES and deals["consec_losses"] >= STOP_AFTER_CONSECUTIVE_LOSSES:
            lock = f"{deals['consec_losses']} losses in a row"
        elif daily_loss_usd and deals["pnl"] <= -daily_loss_usd:
            lock = f"daily loss ${-deals['pnl']:.2f}"
        if lock:
            banners.append(("red", f"STOP TRADING FOR TODAY - {lock}. Come back tomorrow."))
        left = (daily_loss_usd + min(0.0, deals["pnl"])) if daily_loss_usd else None
        if not lock and left is not None and risk_usd and left < risk_usd:
            risk_usd = max(0.0, left)
            risk_note = f"reduced to what's left of today's ${daily_loss_usd:.0f} limit"
            banners.append(("amber", f"Only ${left:.2f} of today's loss limit left - next trade sized to that."))

    rows = build_rows(mkts, dxy, mode, trade_day, now_utc, events, risk_usd, account, gold_corr, lock, primary)

    if mode == "LIVE":
        last_entry_end = max(at(trade_day, SETUPS[k]["entry"][1], TZ[SETUPS[k]["tz"]]) for k in SCREEN_SETUPS)
        if now_utc > last_entry_end:
            banners.append(("blue", f"All entry windows have closed for today (last at {ist(last_entry_end)} IST). "
                                    "Manage open trades only; re-run after the NY close for tomorrow's plan."))

    if args.public:     # phone page is public: no balance, no trades / P&L
        account_live, deals = None, None
    dxy_bias, dxy_px, dxy_chg = dxy.bias_at(now_utc.value) if dxy is not None else ("n/a", np.nan, 0.0)
    cards = [
        ("Account", f"${account:,.0f}", f"{RISK_BASE} basis" + (f" | MT5 balance ${account_live.balance:,.2f}, equity ${account_live.equity:,.2f}" if account_live else "")),
        *([("Risk / trade", f"${risk_usd:.2f}", risk_note)] if risk_usd else []),
        *([("Daily max loss", f"${daily_loss_usd:.2f}", "")] if daily_loss_usd else []),
        ("Today (MT5)", (f"{deals['trades']} trades, ${deals['pnl']:+.2f}" if deals else "n/a"),
         (f"losses in a row: {deals['consec_losses']}" if deals else "reads your MT5 history when connected")),
        ("DXY bias", html.escape(str(dxy_bias)), (f"{dxy_px:.2f} ({dxy_chg:+.2f}% vs prev close)" if dxy_px == dxy_px else "")),
        ("Gold vs DXY corr", (f"{gold_corr:+.2f}" if gold_corr == gold_corr else "n/a"),
         f"daily returns, {ncorr} days; DXY flag used for gold if ≤ {GOLD_DXY_MIN_CORR}"),
        ("Mode", mode, mode_txt),
        ("Current session", session_now(now_utc), f"{ist_full(now_utc)}"),
        ("Primary setups", "<span style='font-size:14px'>" + "<br>".join(f"{s}: {v}" for s, v in primary.items()) + "</span>", primary_note),
    ]
    ctx = dict(
        mode=mode, now_ist=ist_full(now_utc), now_ldn=now_utc.tz_convert(LDN).strftime("%H:%M %Z"),
        now_ny=now_utc.tz_convert(NY).strftime("%H:%M %Z"), trade_day=trade_day.strftime("%a %d %b %Y"),
        data_src=data_src, dxy_src=(dxy.source if dxy is not None else "unavailable"), cards=cards,
        sessions=session_table(trade_day), events=events, news_note=news_note or "Source: ForexFactory weekly calendar (+ news.txt / CONFIG manual entries).",
        banners=banners, risk_usd=risk_usd, daily_loss_usd=daily_loss_usd,
        risk_strip=(f"<div><span>Risk per trade</span>${risk_usd:.2f}</div>" if risk_usd else
                    "<div><span>Sizing</span>Lots / Risk / Reward shown for 0.01 lot</div>")
                   + (f"<div><span>Daily loss limit</span>${daily_loss_usd:.0f}</div>" if daily_loss_usd else ""),
        loss_rule_txt=(f" · stop for the day at a ${daily_loss_usd:.0f} loss" if daily_loss_usd else ""),
        risk_rules_html=((f"<li>Risk <b>${risk_usd:.2f}</b> per trade. Use the Lots shown - never round up.</li>" if risk_usd else
                          "<li>No $ risk rule: Lots, Risk $ and Reward $ are shown for <b>0.01 lot</b>. For 0.05 lot multiply them by 5, etc. "
                          "Decide your size before entering and keep it the same on every trade.</li>")
                         + (f"<li>Stop for the day after a loss of <b>${daily_loss_usd:.0f}</b>.</li>" if daily_loss_usd else "")),
        today_txt=(f"{deals['trades']} trades, ${deals['pnl']:+.2f}" if deals else "-")
                  + (' · <a href="journal/my_trades.html">My trades</a>'
                     if not (args.public or args.email or args.outdir)
                     and os.path.exists(os.path.join(OUT_DIR, "journal", "my_trades.html")) else ""),
        exit_note="16:00 London for London setups, 16:00 New York for NY setups",
        prop_note="daily/overall drawdown, news and weekend-holding rules of The5%ers",
    )
    html_txt = render_html(ctx, rows)
    stamp = now_utc.tz_convert(IST).strftime("%Y-%m-%d_%H%M")
    p_html = os.path.join(res_dir, "forex_dashboard.html")
    p_csv = os.path.join(res_dir, "forex_screener_latest.csv")
    with open(p_html, "w", encoding="utf-8") as f:
        f.write(html_txt)
    cols = [k for k in rows[0].keys() if not k.startswith("_")] if rows else []
    with open(p_csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["Run (IST)", "Mode"] + cols)
        w.writeheader()
        for r in sorted(rows, key=lambda r: -r["Score"]):
            w.writerow({"Run (IST)": ist_full(now_utc), "Mode": mode, **{k: v for k, v in r.items() if not k.startswith("_")}})
    if args.json:
        write_app_json(args.json, now_utc, mode, trade_day, mode_txt, data_src, rows, banners, sessions=ctx["sessions"],
                       events=events)
    tag = "_SIM" if DATA_SOURCE == "SIM" else ""
    if not args.no_history:
        shutil.copy(p_html, os.path.join(OUT_DIR, "history", f"forex_dashboard_{stamp}{tag}.html"))
        shutil.copy(p_csv, os.path.join(OUT_DIR, "history", f"forex_screener_{stamp}{tag}.csv"))
    print(f"\nSaved:\n  {p_html}\n  {p_csv}")
    for r in sorted(rows, key=lambda r: -r["Score"]):
        print(f"  {r['Symbol']:7} {r['Setup'][:32]:32} | {r['Action']}")
    if src:
        src.shutdown()
    if args.email:
        subj, body = email_summary(ctx, rows, now_utc)
        send_email(subj, body, [p_html, p_csv])
    if OPEN_BROWSER and not args.no_open:
        import webbrowser
        webbrowser.open("file:///" + p_html.replace("\\", "/"))


# =============================================================================
# Email
# =============================================================================
def _email_password():
    """Gmail APP password from email_settings.ini (never from this script)."""
    import configparser
    path = os.path.join(HERE, EMAIL_SETTINGS_FILE)
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("[email]\n# Paste your 16-character Gmail APP PASSWORD after the = sign (no spaces needed).\n"
                    "# Create it at https://myaccount.google.com/apppasswords (2-Step Verification must be ON).\n"
                    "# Keep this file private - do not share or upload it.\napp_password =\n")
        return None
    cp = configparser.ConfigParser()
    cp.read(path, encoding="utf-8")
    pw = cp.get("email", "app_password", fallback="").replace(" ", "").strip()
    return pw or None


def email_summary(ctx, rows, now_utc):
    """subject + simple HTML body (inline styles - email apps ignore stylesheets)"""
    e = html.escape
    cards = [r for r in rows if r["Setup"].startswith("★")] or sorted(rows, key=lambda r: -r["Score"])[:3]
    short = []
    blocks = []
    for r in cards:
        a = r["Action"]
        color = ("#1f9d6b" if a.startswith(("BUY", "SELL")) and "SKIP" not in a[:5] else
                 "#d99a2b" if a.startswith(("WAIT", "PLAN", "TRIGGERED", "IN TRADE")) else
                 "#4b6fb5" if a.startswith(("DONE", "TARGET REACHED", "STOP REACHED")) else "#777777")
        short.append(f"{r['Symbol']}: {a.split(' (')[0][:45]}")
        nums = ""
        if r["Entry"] and not a.startswith(("SKIP", "NO ", "PLAN", "DONE")):
            nums = ("<table cellpadding='4' style='font-family:Arial;font-size:14px;margin-top:6px'><tr>"
                    + "".join(f"<td style='color:#666'>{k}</td><td><b>{e(str(v) or '-')}</b></td>"
                              for k, v in [("Entry", r["Entry"]), ("Stop", r["Stop"]), ("Target", r["Target"])])
                    + "</tr><tr>"
                    + "".join(f"<td style='color:#666'>{k}</td><td><b>{e(str(v) or '-')}</b></td>"
                              for k, v in [("Lots", r["Lots"]), ("Risk $", r["Risk $"]), ("Reward $", r["Reward $"])])
                    + "</tr></table>")
        news = f"<div style='color:#b26a00;font-size:13px;margin-top:6px'>{e(r['News'])}</div>" if str(r["News"]).startswith("⚠") else ""
        notes = f"<div style='color:#666;font-size:12px;margin-top:4px'>{e(r['Notes'])}</div>" if r["Notes"] else ""
        blocks.append(f"<div style='border:1px solid #ddd;border-left:5px solid {color};border-radius:6px;padding:10px 12px;margin:10px 0'>"
                      f"<div style='font-family:Arial;font-size:16px'><b>{e(r['Symbol'])}</b> "
                      f"<span style='color:#666;font-size:13px'>{e(r['Setup'].lstrip('★ '))} · {e(r['Window (IST)'])}</span></div>"
                      f"<div style='font-family:Arial;font-size:15px;margin-top:6px;color:{color}'><b>{e(a)}</b></div>"
                      f"{nums}{news}{notes}<div style='font-size:12px;margin-top:6px'><a href='{e(r['Chart'])}'>TradingView chart</a></div></div>")
    banners = "".join(f"<div style='font-family:Arial;padding:8px;background:#fff4e5;border:1px solid #d99a2b;margin:6px 0'>{e(t)}</div>"
                      for _, t in ctx["banners"])
    subject = f"Forex Screener {now_utc.tz_convert(IST).strftime('%d %b %H:%M')} IST - " + " | ".join(short)
    body = (f"<div style='font-family:Arial;max-width:640px'>"
            f"<h2 style='margin:0 0 4px'>Forex Screener - {e(ctx['mode'])}</h2>"
            f"<div style='color:#666;font-size:13px'>{e(ctx['now_ist'])} · Trading day {e(ctx['trade_day'])} · "
            + (f"Risk/trade ${ctx['risk_usd']:.2f}" if ctx['risk_usd'] else "Lots/Risk/Reward shown for 0.01 lot")
            + (f" · Daily loss limit ${ctx['daily_loss_usd']:.0f}" if ctx['daily_loss_usd'] else "") + "</div>"
            f"{banners}{''.join(blocks)}"
            f"<p style='font-size:13px'>Enter only on a 5-minute candle CLOSE beyond the entry; set stop and target at once. "
            f"Prices move after this email - re-run the screener before entering.</p>"
            f"<p style='font-size:12px;color:#888'>Full dashboard and CSV attached. Educational tool, not investment advice.</p></div>")
    return subject, body


def send_email(subject, html_body, attachments):
    import smtplib
    import ssl
    from email.message import EmailMessage
    pw = _email_password()
    if not pw:
        print(f"\nEMAIL NOT SENT: put your Gmail app password in {os.path.join(HERE, EMAIL_SETTINGS_FILE)}")
        return False
    msg = EmailMessage()
    msg["Subject"] = subject[:180]
    msg["From"] = EMAIL_FROM
    msg["To"] = EMAIL_TO
    msg.set_content("Your email app does not show HTML. Open the attached forex_dashboard.html.")
    msg.add_alternative(html_body, subtype="html")
    for pth in attachments:
        try:
            with open(pth, "rb") as f:
                data = f.read()
            sub = "html" if pth.endswith(".html") else "csv"
            msg.add_attachment(data, maintype="text", subtype=sub, filename=os.path.basename(pth))
        except Exception as ex:
            print("  could not attach", pth, ex)
    for attempt in (1, 2):
        try:
            with smtplib.SMTP_SSL(EMAIL_SMTP_HOST, EMAIL_SMTP_PORT, context=ssl.create_default_context(), timeout=30) as s:
                s.login(EMAIL_FROM, pw)
                s.send_message(msg)
            print(f"\nEmail sent to {EMAIL_TO}")
            return True
        except smtplib.SMTPAuthenticationError:
            print("\nEMAIL NOT SENT: Gmail rejected the login. Use an APP PASSWORD (not your normal password) in "
                  f"{EMAIL_SETTINGS_FILE}.")
            return False
        except Exception as ex:
            print(f"\nEmail attempt {attempt} failed: {ex}")
            time.sleep(5)
    return False


def write_app_json(path, now_utc, mode, trade_day, mode_txt, data_src, rows, banners, sessions=None, events=None, error=None):
    """compact summary for the phone app"""
    def tag(r):
        bt = r.get("_bt")
        if not bt:
            return ("grey", "not back-tested")
        if bt["expectancy_r"] >= MIN_EDGE_R and bt.get("oos_exp_r", 0) > 0 and bt["trades"] >= BACKTEST_MIN_TRADES:
            return ("green", f"tested edge {bt['expectancy_r']:+.2f}R / {bt['trades']} trades")
        if bt["expectancy_r"] > 0:
            return ("amber", f"weak edge {bt['expectancy_r']:+.2f}R / {bt['trades']} trades")
        return ("grey", f"no edge in back-test ({bt['expectancy_r']:+.2f}R)")
    keep = TABLE_COLS + ["Side"]
    out_rows = []
    for r in sorted(rows, key=lambda r: -r["Score"]):
        d = {k: r.get(k, "") for k in keep}
        d["plan"] = r["Setup"].startswith("★")
        d["Setup"] = r["Setup"].lstrip("★ ")
        d["variant"] = r.get("_variant", "")
        d["tag_color"], d["tag"] = tag(r)
        out_rows.append(d)
    # the phone page is public: hide most of the MT5 account number
    data_src = re.sub(r"#(\d+)(\d{3})\b", lambda m: "#" + "*" * len(m.group(1)) + m.group(2), str(data_src or ""))
    js = dict(generated_utc=now_utc.isoformat(), generated_ist=ist_full(now_utc), mode=mode, mode_txt=mode_txt,
              trade_day=trade_day.strftime("%a %d %b %Y"), data_src=data_src, session=session_now(now_utc),
              source=("laptop" if DATA_SOURCE == "MT5" else "cloud" if DATA_SOURCE == "TWELVEDATA" else "sim"),
              table_cols=TABLE_COLS,
              banners=[t for _, t in banners], rows=out_rows, error=error,
              sessions=[list(x) for x in (sessions or [])],
              news=[f"{ist(e['ts'])} IST - {e['ccy']} {e['title']}" for e in (events or [])])
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(js, f, ensure_ascii=False, indent=1)
    print("  app JSON:", path)


def write_error_page(msg, now_utc, args):
    out = os.path.abspath(args.outdir) if getattr(args, "outdir", None) else OUT_DIR
    os.makedirs(out, exist_ok=True)
    p = os.path.join(out, "forex_dashboard.html")
    with open(p, "w", encoding="utf-8") as f:
        f.write(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Forex Screener - error</title></head>
<body style="font-family:Segoe UI,Arial;background:#0f1420;color:#e6ebf5;padding:30px">
<h2>Forex screener could not get data</h2><p style="color:#ff9bab">{html.escape(msg)}</p>
<ol><li>Open your MetaTrader 5 terminal and log in to your account.</li>
<li>Check that EURUSD, GBPUSD and XAUUSD are in Market Watch (right-click > Show All).</li>
<li>Run "Run Forex Screener.bat" again.</li></ol>
<p>{html.escape(ist_full(now_utc))}</p></body></html>""")
    if OPEN_BROWSER and not args.no_open:
        import webbrowser
        webbrowser.open("file:///" + p.replace("\\", "/"))


if __name__ == "__main__":
    main()
