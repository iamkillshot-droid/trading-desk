"""Futures (Hyperliquid perps) and Forex (Yahoo Finance) desks on the shared 6-role core.

Same roles as the meme desk: Scout -> Filter -> Analyst -> Executor -> Risk -> Logger, same SQLite State,
same status/dashboard/office. Only the market adapter differs. PAPER only; LIVE paths are stubbed.
"""
import json, time
from datetime import datetime, timezone

import requests

from desk import State, Http, write_status, now, f, clip01, local_day  # shared core

UA = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}


# ----------------------------------------------------------------- indicators
def ema(xs, n):
    k, out, e = 2 / (n + 1), [], None
    for x in xs:
        e = x if e is None else x * k + e * (1 - k); out.append(e)
    return out

def atr(bars, n=14):
    trs = [max(b["h"] - b["l"], abs(b["h"] - a["c"]), abs(b["l"] - a["c"])) for a, b in zip(bars, bars[1:])]
    if len(trs) < n: return None
    a = sum(trs[:n]) / n
    for t in trs[n:]: a = (a * (n - 1) + t) / n
    return a

def adx(bars, n=14):
    if len(bars) < 2 * n + 1: return None
    pdm, mdm, tr = [], [], []
    for a, b in zip(bars, bars[1:]):
        up, dn = b["h"] - a["h"], a["l"] - b["l"]
        pdm.append(up if up > dn and up > 0 else 0); mdm.append(dn if dn > up and dn > 0 else 0)
        tr.append(max(b["h"] - b["l"], abs(b["h"] - a["c"]), abs(b["l"] - a["c"])))
    def wild(xs):
        s = sum(xs[:n]); out = [s]
        for x in xs[n:]: s = s - s / n + x; out.append(s)
        return out
    TR, P, M = wild(tr), wild(pdm), wild(mdm)
    dx = [100 * abs(p - m) / (p + m) if p + m else 0 for p, m, t in zip(P, M, TR)]
    a = sum(dx[:n]) / n
    for d in dx[n:]: a = (a * (n - 1) + d) / n
    return a

def rsi(cl, n=14):
    if len(cl) < n + 1: return 50.0
    g = [max(0, b - a) for a, b in zip(cl, cl[1:])]; l = [max(0, a - b) for a, b in zip(cl, cl[1:])]
    ag, al = sum(g[:n]) / n, sum(l[:n]) / n
    for x, y in zip(g[n:], l[n:]): ag, al = (ag * (n - 1) + x) / n, (al * (n - 1) + y) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


# ----------------------------------------------------------------- adapters
class HyperliquidAdapter:
    """Free public info API, no account. https://api.hyperliquid.xyz/info"""
    name, url = "hyperliquid", "https://api.hyperliquid.xyz/info"

    def __init__(self, c, http):
        self.c, self.h = c, http

    def post(self, body, timeout=12):
        t0 = time.time()
        if getattr(self, "_cool", 0) > t0:   # recently rate-limited (shared-IP hosts): back off
            self.h.stats["hyperliquid:skipped_cooldown"] += 1; return None
        try:
            r = requests.post(self.url, json=body, headers=UA, timeout=timeout)
            self.h.stats["hyperliquid:ok" if r.status_code == 200 else "hyperliquid:fail"] += 1
            if r.status_code != 200:
                self.h.last_error["hyperliquid"] = f"HTTP {r.status_code}"
                if r.status_code == 429: self._cool = time.time() + 45
            self.h.lat.append(time.time() - t0)
            return r.json() if r.status_code == 200 else None
        except Exception as e:
            self.h.stats["hyperliquid:fail"] += 1; self.h.last_error["hyperliquid"] = type(e).__name__
            return None

    def market_open(self):
        return True, "24/7"

    def snapshot(self, instruments):
        meta = self.post({"type": "metaAndAssetCtxs"})
        ctx = {}
        if meta:
            for u, c in zip(meta[0]["universe"], meta[1]):
                ctx[u["name"]] = c
        end = int(time.time() * 1000)
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(2) as pool:
            res = list(pool.map(lambda sym: self.one(sym, ctx.get(sym), end), instruments))
        return {r["symbol"]: r for r in res if r}

    def one(self, sym, c, end):
            if not c: return None
            snap = {"symbol": sym, "mid": f(c.get("midPx") or c.get("markPx")), "funding_hourly": f(c.get("funding")),
                    "day_volume_usd": f(c.get("dayNtlVlm"))}
            book = self.post({"type": "l2Book", "coin": sym})
            if book and book.get("levels") and book["levels"][0] and book["levels"][1]:
                bid, ask = f(book["levels"][0][0]["px"]), f(book["levels"][1][0]["px"])
                snap.update(bid=bid, ask=ask, spread_bps=(ask - bid) / ((ask + bid) / 2) * 1e4)
            cache = self.__dict__.setdefault("_c1h", {})
            for tf, ms in (("15m", 9e5), ("1h", 3.6e6)):
                if tf == "1h" and sym in cache and time.time() - cache[sym][0] < 600:
                    snap["1h"] = cache[sym][1]; continue   # 1h bars change slowly: refresh every 10 min (saves rate limit)
                cs = self.post({"type": "candleSnapshot", "req": {"coin": sym, "interval": tf,
                                "startTime": int(end - ms * 200), "endTime": end}}) or []
                snap[tf] = [{"t": x["t"] / 1000, "o": f(x["o"]), "h": f(x["h"]), "l": f(x["l"]), "c": f(x["c"])} for x in cs]
                if tf == "1h" and snap[tf]: cache[sym] = (time.time(), snap[tf])
            if snap.get("15m"):
                snap["last_bar_age_s"] = time.time() - snap["15m"][-1]["t"]
                snap["data_ts"] = time.time()  # mid/book are real-time
            return snap


class YahooFxAdapter:
    """Keyless Yahoo Finance chart endpoint. FX is near-real-time (seconds to ~1 min); XAUUSD uses COMEX gold futures GC=F as a proxy."""
    name = "yahoo"

    def __init__(self, c, http):
        self.c, self.h = c, http

    def ticker(self, sym):
        return (self.c.get("yahoo_tickers") or {}).get(sym, sym + "=X")

    def market_open(self):
        # Spot FX trades ~Sun 22:00 UTC -> Fri 22:00 UTC (approximation; DST shifts this by an hour).
        n = datetime.now(timezone.utc); wd, hr = n.weekday(), n.hour
        closed = wd == 5 or (wd == 4 and hr >= 22) or (wd == 6 and hr < 22)
        return (not closed), ("weekend: FX market closed (opens Sun 22:00 UTC = Mon 06:00 PHT)" if closed else "open")

    def chart(self, tk, interval, rng):
        t0 = time.time()
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{tk}",
                             params={"interval": interval, "range": rng}, headers=UA, timeout=12)
            self.h.lat.append(time.time() - t0)
            if r.status_code != 200:
                self.h.stats["yahoo:fail"] += 1; self.h.last_error["yahoo"] = f"HTTP {r.status_code}"; return None
            self.h.stats["yahoo:ok"] += 1
            return r.json()["chart"]["result"][0]
        except Exception as e:
            self.h.stats["yahoo:fail"] += 1; self.h.last_error["yahoo"] = type(e).__name__; return None

    def snapshot(self, instruments):
        out = {}
        for sym in instruments:
            snap = {"symbol": sym}
            for tf, rng in (("15m", "5d"), ("1h", "1mo")):
                j = self.chart(self.ticker(sym), tf, rng)
                if not j: continue
                q = j["indicators"]["quote"][0]; bars = []
                for i, t in enumerate(j.get("timestamp") or []):
                    o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
                    if None not in (o, h, l, c): bars.append({"t": t, "o": o, "h": h, "l": l, "c": c})
                snap[tf] = bars
                if tf == "15m":
                    m = j.get("meta", {})
                    snap["mid"] = f(m.get("regularMarketPrice")) or (bars[-1]["c"] if bars else 0)
                    snap["data_ts"] = f(m.get("regularMarketTime"))
            if snap.get("15m"):
                snap["last_bar_age_s"] = time.time() - snap["15m"][-1]["t"]
                # Yahoo gives no bid/ask for FX here: use a configured typical retail spread
                snap["spread_bps"] = (self.c.get("assumed_spread_bps") or {}).get(sym, 1.0)
                snap["funding_hourly"] = 0.0
            out[sym] = snap
        return out


def live_order(market, side, symbol, qty):
    """LIVE stubs. Futures -> Hyperliquid exchange API (signed EIP-712 actions with an API wallet);
    Forex -> broker API such as OANDA v20 (account id + token). Deliberately not implemented: nothing is ever sent."""
    raise NotImplementedError(f"LIVE {market} trading is stubbed; no order was built or sent.")


# ----------------------------------------------------------------- the bar desk (6 roles)
class BarDesk:
    def __init__(self, c):
        self.c, self.market = c, c["market"]
        self.http = Http(); self.http.lat = []
        self.st = BarState(c)
        self.ad = (HyperliquidAdapter if self.market == "futures" else YahooFxAdapter)(c, self.http)
        self.st.set("mode", "PAPER")
        self.cost = (c["executor"]["slippage_bps"] + c["executor"]["fee_bps"]) / 1e4

    # ---- Risk helpers
    def equity_open(self):
        return self.st.equity()

    def day_check(self):
        st, day = self.st, local_day(self.c)
        if st.get("day") != day:
            st.set("day", day); st.set("day_start_equity", st.equity()); st.set("killswitch", False)
            st.log("Risk", "new_day", f"day {day} start equity ${st.equity():.2f}")

    def mark(self, pos, px):
        side = 1 if pos["side"] == "long" else -1
        return side * (px - pos["entry_fill"]) * pos["qty"]

    def manage(self, snaps):
        st, rc = self.st, self.c["risk"]
        for pos in st.open_positions():
            s = snaps.get(pos["mint"]); px = f((s or {}).get("mid"))
            if px <= 0:
                st.log("Risk", "hold", "no fresh price; holding", pos["mint"], pos["symbol"]); continue
            side = 1 if pos["side"] == "long" else -1
            # funding accrual (perps): longs pay positive funding, shorts receive it
            fh = f((s or {}).get("funding_hourly"))
            hrs = (now() - (pos["last_funding_ts"] or pos["opened_at"])) / 3600
            fund = -side * fh * pos["qty"] * px * hrs
            peak = max(pos["peak_px"], px) if side > 0 else min(pos["peak_px"], px)
            a = atr(s.get("15m") or []) or abs(pos["entry_px"] - pos["stop_px"]) / rc["stop_atr_mult"]
            r_dist = abs(pos["entry_px"] - pos["stop_px"]) if pos["stop_px"] else a
            stop = pos["stop_px"]
            if side * (peak - pos["entry_px"]) >= rc["trail_activate_r"] * r_dist:   # trailing take-profit
                trail = peak - side * rc["trail_atr_mult"] * a
                stop = max(stop, trail) if side > 0 else min(stop, trail)
            st.db.execute("UPDATE positions SET last_px=?, peak_px=?, stop_px=?, funding_usd=funding_usd+?, last_funding_ts=? WHERE id=?",
                          (px, peak, stop, fund, now(), pos["id"]))
            pos.update(last_px=px, peak_px=peak, stop_px=stop, funding_usd=(pos["funding_usd"] or 0) + fund)
            hit = px <= stop if side > 0 else px >= stop
            if hit:
                trailed = side * (stop - pos["entry_px"]) > 0
                self.close(pos, px, ("trailing TP hit" if trailed else "hard stop hit") + f" @ {stop:.6g}", stopped=not trailed)
            elif rc.get("max_hold_hours") and now() - pos["opened_at"] > rc["max_hold_hours"] * 3600:
                self.close(pos, px, f"time stop {rc['max_hold_hours']}h", stopped=False)
            else:
                st.log("Risk", "hold", f"{pos['side']} {side*(px/pos['entry_px']-1)*100:+.2f}%, stop {stop:.6g}", pos["mint"], pos["symbol"])
        st.commit()
        start = st.get("day_start_equity") or st.equity()
        dd = (st.equity() / start - 1) * 100
        if dd <= -rc["daily_loss_limit_pct"] and not st.get("killswitch"):
            st.set("killswitch", True)
            st.log("Risk", "killswitch", f"daily loss {dd:.1f}% <= -{rc['daily_loss_limit_pct']}%: closing all, no entries today")
            for pos in st.open_positions():
                self.close(pos, pos["last_px"], "daily loss kill switch", stopped=False)

    def close(self, pos, px, reason, stopped):
        st = self.st
        if self.c.get("live"): live_order(self.market, "close", pos["mint"], pos["qty"])
        side = 1 if pos["side"] == "long" else -1
        fill = px * (1 - side * self.cost)
        gross = side * (fill - pos["entry_fill"]) * pos["qty"]
        pnl = gross + (pos.get("funding_usd") or 0)
        pnl_pct = pnl / max(1e-9, pos["cost_usd"]) * 100  # vs margin used
        st.db.execute("""UPDATE positions SET status='closed', closed_at=?, exit_px=?, exit_fill=?, proceeds_usd=?, pnl_usd=?,
            pnl_pct=?, exit_reason=? WHERE id=?""", (now(), px, fill, pnl, pnl, pnl_pct, reason, pos["id"]))
        st.set("cash", st.get("cash") + pnl)
        st.incr("wins" if pnl > 0 else "losses")
        if stopped:
            st.db.execute("INSERT OR REPLACE INTO banned VALUES (?,?,?)", (pos["mint"], now(), "stopped out"))
        st.log("Executor", "sell", f"PAPER close {pos['side']} @ {px:.6g}: {reason}; PnL {pnl:+.2f} USD (fees+slip incl, funding {pos.get('funding_usd') or 0:+.3f})",
               pos["mint"], pos["symbol"], pnl=pnl)

    def can_enter(self, sym):
        st, rc = self.st, self.c["risk"]
        if st.get("killswitch"): return "kill switch active (daily loss limit)"
        opens = st.open_positions()
        if any(o["mint"] == sym for o in opens): return "already in position (no averaging down / adding)"
        if len(opens) >= rc["max_concurrent_positions"]: return f"max {rc['max_concurrent_positions']} concurrent positions"
        b = st.db.execute("SELECT ts FROM banned WHERE mint=?", (sym,)).fetchone()
        if b and now() - b[0] < rc["reentry_cooldown_min"] * 60:
            return f"stopped out {int((now()-b[0])/60)}m ago (no revenge trading, cooldown {rc['reentry_cooldown_min']}m)"
        return None

    # ---- Filter
    def filt(self, s):
        fc = self.c["filter"]
        if not s.get("15m") or not s.get("1h") or len(s["15m"]) < 60:
            return "stale", "not enough candle data"
        if s.get("last_bar_age_s", 1e9) > fc["max_data_age_min"] * 60:
            return "stale", f"stale data: last bar {s['last_bar_age_s']/60:.0f} min old"
        if s.get("spread_bps", 0) > fc["max_spread_bps"]:
            return "spread", f"spread {s['spread_bps']:.1f} bps > {fc['max_spread_bps']}"
        a = atr(s["15m"]); atr_pct = a / s["15m"][-1]["c"] * 100 if a else 0
        s["atr"], s["atr_pct"] = a, atr_pct
        if atr_pct < fc["min_atr_pct"]:
            return "low_vol", f"ATR(15m) {atr_pct:.3f}% < {fc['min_atr_pct']}% (dead/chop)"
        ax = adx(s["1h"]) or 0; s["adx_1h"] = ax
        if ax < fc["min_adx"]:
            return "chop", f"ADX(1h) {ax:.1f} < {fc['min_adx']} (no trend / chop)"
        fh = abs(s.get("funding_hourly", 0)) * 100
        if fh > fc.get("max_abs_funding_pct_hourly", 1e9):
            return "funding", f"funding {fh:.4f}%/h beyond {fc['max_abs_funding_pct_hourly']}%/h"
        hr = datetime.now(timezone.utc).strftime("%H:%M")
        for w in fc.get("blackout_utc", []):  # manual news windows, e.g. "12:25-12:45" on NFP day
            lo, hi = w.split("-")
            if lo <= hr <= hi: return "news_window", f"inside blackout window {w} UTC"
        return None, None

    # ---- Analyst: trend + pullback/breakout, multi-timeframe
    def analyse(self, s):
        c15, c1h = [b["c"] for b in s["15m"]], [b["c"] for b in s["1h"]]
        e20h, e50h = ema(c1h, 20)[-1], ema(c1h, 50)[-1]
        e20, e50 = ema(c15, 20)[-1], ema(c15, 50)[-1]
        side = "long" if e20h > e50h else "short"; sd = 1 if side == "long" else -1
        px, a = c15[-1], s["atr"]
        htf = clip01((s["adx_1h"] - 15) / 25)                         # trend strength 1h
        ltf = 1.0 if sd * (e20 - e50) > 0 else 0.0                     # 15m agrees
        dist = abs(px - e20) / a                                       # pullback to 15m EMA20
        hi20, lo20 = max(b["h"] for b in s["15m"][-21:-1]), min(b["l"] for b in s["15m"][-21:-1])
        breakout = (px > hi20) if sd > 0 else (px < lo20)
        pullback = dist <= 0.6 and sd * (px - e50) > 0
        setup = 1.0 if breakout else clip01(1 - dist / 1.5) if pullback else 0.2 * clip01(1 - dist / 3)
        r = rsi(c15)
        mom = clip01((r - 45) / 20) if sd > 0 else clip01((55 - r) / 20)
        if (sd > 0 and r > 78) or (sd < 0 and r < 22): mom *= 0.3      # don't chase exhaustion
        w = self.c["analyst"]["weights"]
        parts = {"htf_trend": htf, "ltf_align": ltf, "setup": setup, "momentum": mom}
        score = sum(parts[k] * w[k] for k in parts) / sum(w.values())
        d = {k: round(v, 2) for k, v in parts.items()}
        d.update(side=side, adx_1h=round(s["adx_1h"], 1), atr_pct=round(s["atr_pct"], 3), rsi=round(r, 1),
                 setup_type="breakout" if breakout else "pullback" if pullback else "none")
        return round(score, 3), side, d

    # ---- Executor: risk-based sizing, long/short
    def open(self, sym, s, side, score):
        st, ec, rc = self.st, self.c["executor"], self.c["risk"]
        eq = st.equity(); px = s["mid"]; sd = 1 if side == "long" else -1
        stop = px - sd * rc["stop_atr_mult"] * s["atr"]
        risk_usd = eq * ec["risk_per_trade_pct"] / 100
        qty = risk_usd / abs(px - stop)
        notional = qty * px
        cap = eq * ec["max_leverage"]
        used = sum((o["notional"] or 0) for o in st.open_positions())
        if notional > cap - used:
            qty = max(0.0, (cap - used) / px); notional = qty * px
        if notional < ec["min_notional_usd"]:
            st.log("Executor", "skip", f"notional ${notional:.2f} below min (leverage cap {ec['max_leverage']}x)", sym, sym); return
        if self.c.get("live"): live_order(self.market, side, sym, qty)
        fill = px * (1 + sd * self.cost)
        margin = notional / ec["max_leverage"]
        st.db.execute("""INSERT INTO positions (mint,symbol,pair,status,opened_at,entry_px,entry_fill,qty,cost_usd,peak_px,last_px,
            score,side,stop_px,notional,last_funding_ts) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sym, sym, self.market, "open", now(), px, fill, qty, margin, px, px, score, side, stop, notional, now()))
        st.incr("trades_opened")
        st.log("Executor", "buy", f"PAPER {side.upper()} {sym} notional ${notional:.2f} ({notional/eq:.2f}x) @ {px:.6g}, "
               f"stop {stop:.6g} ({rc['stop_atr_mult']} ATR), risk ${risk_usd:.2f} = {ec['risk_per_trade_pct']}% equity", sym, sym,
               side=side, qty=qty, stop=stop)

    # ---- loop
    def cycle(self):
        st = self.st
        self.day_check()
        is_open, note = self.ad.market_open()
        st.set("market_note", note)
        insts = self.c["instruments"]
        if not is_open:
            if st.open_positions():
                st.log("Risk", "hold", "market closed: positions frozen until reopen (weekend gap risk)")
            st.log("Scout", "closed", note); return
        snaps = self.ad.snapshot(insts)
        if not snaps:
            st.log("Scout", "scan", f"no data from {self.ad.name} this cycle (rate-limited or down); skipping, will retry"); return
        if st.open_positions(): self.manage(snaps)
        st.incr("pairs_scanned", len(snaps))
        st.log("Scout", "scan", f"watching {len(insts)} instruments; {len(snaps)} snapshots from {self.ad.name}",
               lat_ms=round(1000 * sum(self.http.lat[-10:]) / max(1, len(self.http.lat[-10:]))))
        for sym in insts:
            s = snaps.get(sym)
            if not s:
                st.incr("killed"); st.incr("kill:no_data"); st.log("Filter", "kill", "no data from source", sym, sym); continue
            code, reason = self.filt(s)
            if code:
                st.incr("killed"); st.incr("kill:" + code)
                st.log("Filter", "kill", reason, sym, sym, code=code); continue
            st.incr("passed_filter")
            st.log("Filter", "pass", f"spread {s.get('spread_bps',0):.1f}bps, ATR {s['atr_pct']:.3f}%, ADX {s['adx_1h']:.0f}", sym, sym)
            score, side, d = self.analyse(s); st.incr("scored")
            if score < self.c["analyst"]["min_score"]:
                st.log("Analyst", "reject", f"{side} score {score} < {self.c['analyst']['min_score']} ({d['setup_type']})", sym, sym, **d)
                continue
            st.log("Analyst", "approve", f"{side} score {score} ({d['setup_type']}, ADX {d['adx_1h']}, RSI {d['rsi']})", sym, sym, **d)
            block = self.can_enter(sym)
            if block:
                st.log("Risk", "block", block, sym, sym); continue
            self.open(sym, s, side, score)
        st.commit()

    def run(self, minutes):
        end = now() + minutes * 60
        self.st.log("Logger", "session_start", f"PAPER {self.market} session {'(continuous)' if minutes > 1e5 else f'for {minutes:g} min'}, equity ${self.st.equity():.2f}")
        n = 0
        while now() < end:
            t0 = now(); n += 1
            try:
                self.cycle()
            except Exception as e:
                self.st.log("Logger", "error", f"cycle {n} error: {type(e).__name__}: {e}")
            self.st.db.execute("INSERT INTO equity VALUES (?,?)", (now(), self.st.equity())); self.st.commit()
            lat = self.http.lat[-50:]
            self.st.set("api_stats_last_session", {"stats": dict(self.http.stats), "errors": self.http.last_error,
                        "avg_latency_ms": round(1000 * sum(lat) / max(1, len(lat)))})
            write_status(self.c, self.st)
            time.sleep(max(1, min(self.c["loop_interval_sec"] - (now() - t0), end - now())))
        self.st.log("Logger", "session_end", f"{n} cycles, equity ${self.st.equity():.2f}")
        write_status(self.c, self.st)


class BarState(State):
    """Margin account: equity = cash (realized) + unrealized PnL incl. accrued funding."""
    def equity(self):
        eq = self.get("cash", 0.0)
        for o in self.open_positions():
            side = 1 if (o["side"] or "long") == "long" else -1
            exit_fill = (o["last_px"] or o["entry_px"])
            eq += side * (exit_fill - o["entry_fill"]) * o["qty"] + (o["funding_usd"] or 0)
        return eq


