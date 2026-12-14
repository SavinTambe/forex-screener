#!/usr/bin/env python3
"""
Trade journal - LAPTOP ONLY. Reads your MT5 trade history (read-only) and keeps a journal of every trade:
open time, pair, side, lots, entry, SL/TP, exit, result in $ and R, which screener setup it matches.

Files (never uploaded anywhere):
  output/journal/trade_journal.csv   every trade, one row per MT5 position
  output/journal/my_trades.html      today, open trades, your real win rate per setup vs the back-test, last 30 days

Normally run automatically by laptop_sync.py (checks every minute). Run by hand:  python journal.py
It never places, changes or closes orders.
"""
import csv
import html
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta

import forex_screener as fs

J_DIR = os.path.join(fs.OUT_DIR, "journal")
CSV_PATH = os.path.join(J_DIR, "trade_journal.csv")
HTML_PATH = os.path.join(J_DIR, "my_trades.html")
STATE_PATH = os.path.join(J_DIR, "journal_state.json")
SCAN_JSON = os.path.join(fs.OUT_DIR, "phone_sync", "laptop.json")
FIRST_RUN_DAYS = 120          # history to load the first time
IST = fs.IST
REASON = {0: "closed by you", 1: "closed by you (mobile)", 2: "closed by you (web)", 3: "closed by EA",
          4: "STOP LOSS hit", 5: "TARGET hit", 6: "stop-out (margin)", 7: "rollover", 8: "margin", 9: "split"}
COLS = ["position", "status", "open_ist", "symbol", "side", "lots", "entry", "sl", "tp", "close_ist", "exit",
        "result", "pnl_usd", "costs_usd", "r", "hold_min", "setup", "plan", "bt_win_rate", "comment"]


def terminal_running():
    """don't start MT5 just to read the journal - only read it when the terminal is already open"""
    if os.name != "nt":
        return True
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq terminal64.exe", "/NH"], capture_output=True,
                             text=True, creationflags=0x08000000, timeout=15).stdout
        return "terminal64.exe" in out.lower()
    except Exception:
        return True


def base_symbol(name):
    for sym, ins in fs.INSTRUMENTS.items():
        if name in ins["mt5"] or name.upper().startswith(sym):
            return sym
    return name


def load_bt():
    try:
        with open(os.path.join(fs.OUT_DIR, "backtest_results.json"), encoding="utf-8") as f:
            return json.load(f).get("table", {})
    except Exception:
        return {}


def plan_variant(sym, code):
    for p in fs.PLAN.get(sym, []):
        if p["setup"] == code:
            return fs.variant_name(p.get("stop_mode", "range"), p.get("rr", 1.0), p.get("max_hold"), p.get("be_at"),
                                   p.get("atr_k", 1.0)), True
    return fs.variant_name(fs.STOP_MODE, fs.REWARD_RISK, fs.MAX_HOLD_MIN), False


def match_setup(sym, side, open_utc, entry):
    """which screener setup this trade most likely belongs to (by entry window, then by entry price)"""
    if sym not in fs.INSTRUMENTS:
        return "", False
    cands = []
    codes = list(dict.fromkeys([p["setup"] for p in fs.PLAN.get(sym, [])] + list(fs.SCREEN_SETUPS)))
    for code in codes:
        s = fs.SETUPS.get(code)
        if not s:
            continue
        tz = fs.TZ[s["tz"]]
        day = open_utc.tz_convert(tz).date()
        start = fs.at(day, s["entry"][0], tz) + fs.pd.Timedelta(minutes=s.get("entry_delay_min", 0))
        end = fs.at(day, s["entry"][1], tz) + fs.pd.Timedelta(minutes=20)   # a few minutes of slack for slow fills
        if start - fs.pd.Timedelta(minutes=5) <= open_utc <= end:
            cands.append(code)
    if not cands:
        return "", False
    best = cands[0]
    if len(cands) > 1:
        # several windows overlap: pick the one whose screener entry was closest to your fill
        try:
            js = json.load(open(SCAN_JSON, encoding="utf-8"))
            dist = {}
            for r in js.get("rows", []):
                name = str(r.get("Setup", "")).lstrip("★ ").strip()
                code = next((c for c in cands if fs.SETUPS[c]["name"] == name), None)
                if code and r.get("Symbol") == sym and r.get("Entry") and (not r.get("Side") or r.get("Side") == side):
                    dist[code] = abs(float(str(r["Entry"]).replace(",", "")) - entry)
            if dist:
                best = min(dist, key=dist.get)
            else:
                best = next((c for c in cands if plan_variant(sym, c)[1]), cands[0])
        except Exception:
            best = next((c for c in cands if plan_variant(sym, c)[1]), cands[0])
    return best, plan_variant(sym, best)[1]


class Journal:
    def __init__(self):
        os.makedirs(J_DIR, exist_ok=True)
        self.src = None
        try:
            self.state = json.load(open(STATE_PATH, encoding="utf-8"))
        except Exception:
            self.state = {"sltp": {}, "status": {}, "loaded_once": False}
        self.bt = load_bt()

    def _connect(self):
        if self.src is None:
            self.src = fs.MT5Source()
        return self.src

    def close(self):
        if self.src:
            self.src.shutdown()
            self.src = None

    def update(self):
        """read MT5, rebuild the journal files. Returns a list of short event texts (new trade / closed trade)."""
        if not terminal_running():
            return []
        try:
            src = self._connect()
            mt5 = src.mt5
            days = 10 if self.state.get("loaded_once") else FIRST_RUN_DAYS
            deals = mt5.history_deals_get(datetime.now() - timedelta(days=days), datetime.now() + timedelta(days=2))
            if deals is None:
                raise RuntimeError(f"MT5 history not available: {mt5.last_error()}")
            positions = {p.ticket: p for p in (mt5.positions_get() or [])}
        except Exception:
            self.close()    # reconnect next time
            raise
        by_pos = {}
        for d in deals:
            if d.type in (0, 1) and d.position_id:
                by_pos.setdefault(d.position_id, []).append(d)
        old = self._read_csv()
        events = []
        for pid, ds in by_pos.items():
            row = self._build(src, pid, sorted(ds, key=lambda x: (x.time_msc, x.ticket)), positions.get(pid))
            if row is None:
                continue
            prev = self.state["status"].get(str(pid))
            if prev != row["status"] and self.state.get("loaded_once"):
                if row["status"] == "OPEN":
                    events.append(f"NEW TRADE {row['symbol']} {row['side']} {row['lots']} lots @ {row['entry']}"
                                  f" SL {row['sl'] or '-'} TP {row['tp'] or '-'} ({row['setup'] or 'own trade'})")
                else:
                    events.append(f"CLOSED {row['symbol']} {row['side']} -> {row['result']}, ${row['pnl_usd']}"
                                  + (f", {row['r']}R" if row['r'] != "" else ""))
            self.state["status"][str(pid)] = row["status"]
            old[str(pid)] = row
        # positions still open but whose opening deal is older than the window
        self.state["loaded_once"] = True
        self._write(old)
        json.dump(self.state, open(STATE_PATH, "w", encoding="utf-8"))
        return events

    def _build(self, src, pid, ds, pos):
        mt5 = src.mt5
        ins = [d for d in ds if d.entry == 0]
        outs = [d for d in ds if d.entry in (1, 3)]
        if not ins:
            return None
        sym_name = ins[0].symbol
        sym = base_symbol(sym_name)
        side = "BUY" if ins[0].type == 0 else "SELL"
        vin = sum(d.volume for d in ins)
        entry = sum(d.price * d.volume for d in ins) / vin
        vout = sum(d.volume for d in outs)
        open_utc = src.server_to_utc(fs.np.array([ins[0].time]))[0]
        info = mt5.symbol_info(sym_name)
        digits = info.digits if info else 5
        # SL/TP: the first values you set (kept even if you later move the stop)
        key = str(pid)
        sltp = self.state["sltp"].get(key)
        if not sltp:
            sl = tp = 0.0
            try:
                for o in sorted(mt5.history_orders_get(position=pid) or [], key=lambda o: o.time_setup_msc):
                    if o.sl and not sl:
                        sl = o.sl
                    if o.tp and not tp:
                        tp = o.tp
            except Exception:
                pass
            if pos is not None:
                sl = sl or pos.sl
                tp = tp or pos.tp
            if sl or tp or vout >= vin - 1e-9:
                sltp = {"sl": sl, "tp": tp}
                if sl:
                    self.state["sltp"][key] = sltp
        sl = (sltp or {}).get("sl") or (pos.sl if pos is not None else 0.0)
        tp = (sltp or {}).get("tp") or (pos.tp if pos is not None else 0.0)
        money = sum(d.profit for d in ds)
        costs = sum(d.commission + d.swap + getattr(d, "fee", 0.0) for d in ds)
        closed = vout >= vin - 1e-9 and pos is None
        if pos is not None:
            money_open = pos.profit + pos.swap
        risk_usd = None
        if sl and info and info.trade_tick_size:
            risk_usd = abs(entry - sl) / info.trade_tick_size * info.trade_tick_value * vin
        setup, is_plan = match_setup(sym, side, open_utc, entry)
        bt_wr = ""
        if setup:
            var, _ = plan_variant(sym, setup)
            bt = self.bt.get(f"{sym}|{setup}|{var}")
            bt_wr = f"{bt['win_rate']:.1f}" if bt else ""
        row = dict(position=pid, symbol=sym, side=side, lots=f"{vin:.2f}", entry=f"{entry:.{digits}f}",
                   sl=(f"{sl:.{digits}f}" if sl else ""), tp=(f"{tp:.{digits}f}" if tp else ""),
                   open_ist=open_utc.tz_convert(IST).strftime("%Y-%m-%d %H:%M"),
                   setup=(fs.SETUPS[setup]["name"] if setup else ""), plan=("yes" if is_plan else ""),
                   bt_win_rate=bt_wr, comment=ins[0].comment or "")
        if closed:
            exit_px = sum(d.price * d.volume for d in outs) / vout
            close_utc = src.server_to_utc(fs.np.array([outs[-1].time]))[0]
            total = money + costs
            row.update(status="CLOSED", exit=f"{exit_px:.{digits}f}",
                       close_ist=close_utc.tz_convert(IST).strftime("%Y-%m-%d %H:%M"),
                       result=REASON.get(outs[-1].reason, "closed"), pnl_usd=f"{total:.2f}", costs_usd=f"{costs:.2f}",
                       r=(f"{total / risk_usd:+.2f}" if risk_usd else ""),
                       hold_min=str(int((close_utc - open_utc).total_seconds() // 60)))
        else:
            cur = money_open if pos is not None else money
            row.update(status="OPEN", exit=(f"{pos.price_current:.{digits}f}" if pos is not None else ""), close_ist="",
                       result="open", pnl_usd=f"{cur + costs:.2f}", costs_usd=f"{costs:.2f}",
                       r=(f"{(cur + costs) / risk_usd:+.2f}" if risk_usd else ""), hold_min="")
        return row

    def _read_csv(self):
        out = {}
        if os.path.exists(CSV_PATH):
            with open(CSV_PATH, encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    out[r["position"]] = r
        return out

    def _write(self, rows):
        rs = sorted(rows.values(), key=lambda r: r["open_ist"], reverse=True)
        tmp = CSV_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore")
            w.writeheader()
            w.writerows(rs)
        try:
            os.replace(tmp, CSV_PATH)
        except PermissionError:      # CSV open in Excel - try again next minute
            os.remove(tmp)
        with open(HTML_PATH, "w", encoding="utf-8") as f:
            f.write(render(rs))


# ----------------------------------------------------------------------------- HTML
def fnum(x):
    try:
        return float(x)
    except Exception:
        return None


def render(rs):
    e = html.escape
    now = datetime.now(IST)
    today = now.strftime("%Y-%m-%d")
    closed = [r for r in rs if r["status"] == "CLOSED"]
    opened = [r for r in rs if r["status"] == "OPEN"]
    tday = [r for r in rs if r["open_ist"].startswith(today) or r["close_ist"].startswith(today)]
    tclosed = [r for r in tday if r["status"] == "CLOSED"]

    def stats(lst):
        n = len(lst)
        wins = sum(1 for r in lst if (fnum(r["pnl_usd"]) or 0) > 0)
        usd = sum(fnum(r["pnl_usd"]) or 0 for r in lst)
        rr = [fnum(r["r"]) for r in lst if fnum(r["r"]) is not None]
        return n, wins, (100 * wins / n if n else 0), usd, sum(rr), (sum(rr) / len(rr) if rr else None)

    n, w, wr, usd, rsum, _ = stats(tclosed)
    tiles = [("Trades today", f"{len(tday)}", ""), ("Open now", f"{len(opened)}", ""),
             ("Won / closed", f"{w} / {n}", ""), ("Today R", f"{rsum:+.2f}", "o" if rsum < 0 else "b"),
             ("Today $", f"{usd:+.2f}", "o" if usd < 0 else "b")]
    tiles_html = "".join(f'<div class="tile {c}"><span>{e(k)}</span>{e(v)}</div>' for k, v, c in tiles)

    def table(lst, empty):
        if not lst:
            return f'<p class="mut">{e(empty)}</p>'
        head = ["Opened (IST)", "Pair", "Side", "Lots", "Entry", "SL", "TP", "Exit / now", "Closed (IST)", "Result",
                "$", "R", "Held", "Setup"]
        body = []
        for r in lst:
            p = fnum(r["pnl_usd"]) or 0
            cls = "b" if p > 0 else "o" if p < 0 else ""
            held = f"{int(r['hold_min']) // 60}h {int(r['hold_min']) % 60:02d}m" if r.get("hold_min") else ""
            setup = (("Plan · " if r["plan"] else "") + r["setup"]) if r["setup"] else "own trade (no screener window)"
            body.append("<tr>" + "".join([
                f'<td class="m">{e(r["open_ist"][5:])}</td>', f'<td class="m w">{e(r["symbol"])}</td>',
                f'<td><span class="pill {"b" if r["side"] == "BUY" else "o"}">{e(r["side"])}</span></td>',
                f'<td class="m">{e(r["lots"])}</td>', f'<td class="m w">{e(r["entry"])}</td>',
                f'<td class="m o">{e(r["sl"])}</td>', f'<td class="m b">{e(r["tp"])}</td>',
                f'<td class="m">{e(r["exit"])}</td>', f'<td class="m">{e(r["close_ist"][5:])}</td>',
                f'<td>{e(r["result"])}</td>', f'<td class="m {cls}">{e(r["pnl_usd"])}</td>',
                f'<td class="m {cls}">{e(r["r"])}</td>', f'<td class="m">{e(held)}</td>', f'<td>{e(setup)}</td>']) + "</tr>")
        return ('<div class="tw"><table><thead><tr>' + "".join(f"<th>{h}</th>" for h in head) +
                "</tr></thead><tbody>" + "".join(body) + "</tbody></table></div>")

    # by setup: your real results vs the back-test
    groups = {}
    for r in closed:
        k = (r["symbol"], r["setup"] or "own trade", r["plan"], r["bt_win_rate"])
        groups.setdefault(k, []).append(r)
    srows = []
    for (sym, setup, plan, bt), lst in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        n2, w2, wr2, usd2, rs2, avg2 = stats(lst)
        verdict = ""
        if bt and n2 >= 30:
            verdict = "in line with back-test" if abs(wr2 - float(bt)) <= 10 else (
                "better than back-test" if wr2 > float(bt) else "worse than back-test - review")
        elif bt:
            verdict = f"need {30 - n2} more trades to judge"
        srows.append(f'<tr><td class="m w">{e(sym)}</td><td>{e(("Plan · " if plan else "") + setup)}</td>'
                     f'<td class="m">{n2}</td><td class="m w">{wr2:.0f}%</td><td class="m">{(bt + "%") if bt else "-"}</td>'
                     + (f'<td class="m {"o" if rs2 < 0 else "b"}">{rs2:+.2f}</td><td class="m">{avg2:+.2f}</td>' if avg2 is not None
                        else '<td class="m mut">-</td><td class="m mut">-</td>') +
                     f'<td class="m {"o" if usd2 < 0 else "b"}">{usd2:+.2f}</td><td class="mut">{e(verdict)}</td></tr>')
    setup_html = ('<div class="tw"><table><thead><tr><th>Pair</th><th>Setup</th><th>Trades</th><th>Your win rate</th>'
                  '<th>Back-test win rate</th><th>Total R</th><th>Avg R</th><th>Total $</th><th>Verdict</th></tr></thead><tbody>'
                  + "".join(srows) + "</tbody></table></div>") if srows else '<p class="mut">No closed trades yet.</p>'

    # last 30 days by IST day
    days = {}
    for r in closed:
        days.setdefault(r["close_ist"][:10], []).append(r)
    drows = []
    for d in sorted(days, reverse=True)[:30]:
        n3, w3, _, usd3, rs3, _ = stats(days[d])
        drows.append(f'<tr><td class="m">{e(d)}</td><td class="m">{n3}</td><td class="m">{w3}</td>'
                     f'<td class="m {"o" if rs3 < 0 else "b"}">{rs3:+.2f}</td><td class="m {"o" if usd3 < 0 else "b"}">{usd3:+.2f}</td></tr>')
    day_html = ('<div class="tw"><table><thead><tr><th>Day (IST)</th><th>Trades</th><th>Wins</th><th>R</th><th>$</th></tr></thead><tbody>'
                + "".join(drows) + "</tbody></table></div>") if drows else '<p class="mut">No closed trades yet.</p>'
    na, wa, wra, usda, rsa, _ = stats(closed)

    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="60"><title>My trades · {e(now.strftime('%d %b %H:%M'))}</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;700&family=Space+Grotesk:wght@400;500;700&display=swap" rel="stylesheet">
<style>
:root{{--bg:#0D1117;--panel:#161B22;--line:#2A313C;--txt:#F0F3F6;--body:#B8C1CC;--mut:#9AA4B2;--org:#FF8A3D;--blu:#4DA3FF;
--sans:'Space Grotesk',system-ui,sans-serif;--mono:'JetBrains Mono',ui-monospace,monospace}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--bg);color:var(--body);font:15px/1.45 var(--sans)}}
header{{padding:28px 32px 22px;border-bottom:2px solid var(--line)}} main{{padding:0 32px 40px;max-width:1500px}}
.eb,h2{{font:700 12px/1 var(--mono);color:var(--org);text-transform:uppercase;letter-spacing:.06em}} h2{{margin:34px 0 12px}}
h1{{margin:10px 0 0;font:700 30px/1.05 var(--sans);letter-spacing:-.02em;color:var(--txt)}}
.meta{{font:500 12.5px var(--mono);color:var(--mut);margin-top:10px}} .mut{{color:var(--mut)}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:20px;margin-top:22px}}
.tile{{background:var(--panel);border:2px solid var(--line);border-radius:20px;padding:16px 20px;font:700 28px/1.2 var(--mono);color:var(--txt)}}
.tile span{{display:block;font:400 13px var(--sans);color:var(--mut);margin-bottom:4px}} .tile.o{{color:var(--org)}} .tile.b{{color:var(--blu)}}
.tw{{overflow:auto;border:2px solid var(--line);border-radius:20px}}
table{{border-collapse:collapse;width:100%}} th,td{{padding:9px 12px;border-bottom:2px solid var(--line);text-align:left;white-space:nowrap}}
th{{background:var(--panel);font:700 11px var(--mono);text-transform:uppercase;letter-spacing:.04em;color:var(--mut)}}
td.m{{font:500 13px var(--mono)}} td.w{{color:var(--txt)}} td.o,.o{{color:var(--org)}} td.b,.b{{color:var(--blu)}}
.pill{{font:700 11px var(--mono);padding:5px 10px;border-radius:999px;color:#0D1117}} .pill.b{{background:var(--blu);color:#0D1117}} .pill.o{{background:var(--org);color:#0D1117}}
footer{{color:var(--mut);font-size:13px;padding:18px 32px;border-top:2px solid var(--line);display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}}
footer b{{font:700 13px var(--mono);color:var(--txt)}}
</style></head><body>
<header><div class="eb">01 — Trade journal · laptop only</div><h1>My trades</h1>
<div class="meta">Updated {e(now.strftime('%a %d %b %Y %H:%M'))} IST · refreshes every minute · read from MT5 (read-only)</div>
<div class="tiles">{tiles_html}</div></header>
<main>
<h2>02 — Open now</h2>{table(opened, "No open trades.")}
<h2>03 — Today · {e(now.strftime('%d %b'))}</h2>{table(tday, "No trades today yet.")}
<h2>04 — By setup · your results vs the back-test</h2>
<p class="mut">All closed trades so far: {na} trades, {wa} wins ({wra:.0f}%), {rsa:+.2f}R, ${usda:+.2f}. A fair comparison needs about 30 trades per setup.
R = result ÷ the risk to your first stop loss (costs included). "-" in R means MT5 history did not keep the stop loss for those trades
(older trades, or a stop added after entry); new trades are recorded with their stop while they are open, so R will fill in from now on.</p>{setup_html}
<h2>05 — Last 30 days</h2>{day_html}
<h2>06 — All trades</h2>{table(rs[:300], "No trades yet.")}
<p class="mut">Full list: output/journal/trade_journal.csv (opens in Excel). The setup is matched by the time you opened the trade and your entry price;
"own trade" means it was outside every screener window.</p>
</main>
<footer><b>@fyisavin_fx</b><span>Not financial advice. Trading carries risk. This page stays on your laptop and is never uploaded.</span></footer>
</body></html>"""


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    j = Journal()
    if not terminal_running():
        print("MetaTrader 5 is not open - open it and log in, then run this again.")
        sys.exit(1)
    try:
        for ev in j.update():
            print(ev)
    finally:
        j.close()
    print("Journal updated:", HTML_PATH)
    if "--no-open" not in sys.argv:
        try:
            os.startfile(HTML_PATH)
        except Exception:
            pass
