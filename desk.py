#!/usr/bin/env python3
"""Memecoin Desk: a 6-agent Solana memecoin paper-trading desk.

Scout -> Filter -> Analyst -> Executor -> Risk -> Logger.
PAPER mode (default): real live market data, simulated fills. No wallet, no funds.
LIVE mode: gated and stubbed. See README.md.
"""
import argparse, json, math, os, sqlite3, sys, time
from collections import Counter
from datetime import datetime, timezone, timedelta

import requests
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
UA = {"User-Agent": "Mozilla/5.0 (memecoin-desk paper bot)", "Accept": "application/json"}
SOL_RPC = "https://api.mainnet-beta.solana.com"
WSOL = "So11111111111111111111111111111111111111112"
STABLES = {WSOL, "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"}
AGENTS = ["Scout", "Filter", "Analyst", "Executor", "Risk", "Logger"]
SAFETY_KILLS = {"mint_authority", "freeze_authority", "lp_unlocked", "dev_rugs", "rugged", "top10_holders", "rugcheck_danger"}


# ----------------------------------------------------------------- utils
def now():
    return time.time()

def iso(ts=None):
    return datetime.fromtimestamp(ts or now(), timezone.utc).isoformat(timespec="seconds")

def f(x, d=0.0):
    try:
        return float(x) if x is not None else d
    except (TypeError, ValueError):
        return d

def clip01(x):
    return max(0.0, min(1.0, x))

def local_hms(cfg, ts):
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromtimestamp(ts, ZoneInfo(cfg.get("timezone", "UTC"))).strftime("%H:%M:%S")
    except Exception:
        return iso(ts)[11:19] + "Z"

def mode_cfg(cfg, mode):
    """Per-market config view. 'meme' uses the top-level keys (original layout); others use their own section."""
    if mode == "meme":
        return dict(cfg, market="meme", status_file="status.json")
    m = dict(cfg[mode])
    m.setdefault("timezone", cfg.get("timezone", "UTC"))
    m.update(market=mode, status_file=f"status_{mode}.json")
    return m

def enabled_modes(cfg):
    return [m for m in ("meme", "futures", "forex") if (cfg.get("markets") or {}).get(m, m == "meme")]

def load_cfg(path=None):
    with open(path or os.path.join(HERE, "config.yaml")) as fh:
        return yaml.safe_load(fh)

def p(cfg, key):
    v = cfg[key]
    return v if os.path.isabs(v) else os.path.join(HERE, v)

def local_day(cfg, ts=None):
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromtimestamp(ts or now(), ZoneInfo(cfg.get("timezone", "UTC"))).strftime("%Y-%m-%d")
    except Exception:
        return datetime.utcfromtimestamp(ts or now()).strftime("%Y-%m-%d")


class Http:
    """Small HTTP helper that records per-API success/failure for the report."""
    def __init__(self):
        self.stats = Counter()
        self.last_error = {}

    def cooling(self, name):
        return getattr(self, "_cool", {}).get(name, 0) > time.time()

    def _backoff(self, name, r=None, default=75):
        wait = default
        if r is not None:
            ra = r.headers.get("Retry-After")
            if ra:
                try:
                    wait = max(1.0, float(ra))
                except ValueError:
                    wait = default
        import random
        wait = wait + random.uniform(2, 12)  # jitter so we don't stampede
        cd = getattr(self, "_cool", None)
        if cd is None: cd = self._cool = {}
        cd[name] = time.time() + wait
        return wait

    def get(self, name, url, params=None, timeout=12, retries=1):
        cd = getattr(self, "_cool", None)
        if cd is None: cd = self._cool = {}
        if cd.get(name, 0) > time.time():   # rate-limited recently: back off instead of hammering shared-IP hosts
            self.stats[name + ":skipped_cooldown"] += 1
            self.last_status = "cooldown"
            return None
        for attempt in range(retries + 1):
            try:
                r = requests.get(url, params=params, headers=UA, timeout=timeout)
                self.last_status = r.status_code
                if r.status_code == 429:
                    wait = self._backoff(name, r)
                    self.stats[name + ":fail"] += 1
                    self.last_error[name] = f"HTTP 429 (backing off {wait:.0f}s, Retry-After honored)"
                    return None
                if r.status_code != 200:
                    self.stats[name + ":fail"] += 1; self.last_error[name] = f"HTTP {r.status_code}"
                    if r.status_code in (500, 502, 503, 504):
                        self._backoff(name, r, default=30)
                    return None
                self.stats[name + ":ok"] += 1
                return r.json()
            except Exception as e:  # network / json
                if attempt < retries:
                    time.sleep(1.0); continue
                self.stats[name + ":fail"] += 1; self.last_error[name] = type(e).__name__
                self.last_status = type(e).__name__
                return None

    def rpc(self, method, params):
        try:
            r = requests.post(SOL_RPC, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                              headers=UA, timeout=12)
            j = r.json()
            if "result" in j:
                self.stats["solana_rpc:ok"] += 1; return j["result"]
            self.stats["solana_rpc:fail"] += 1; self.last_error["solana_rpc"] = str(j.get("error"))[:80]
        except Exception as e:
            self.stats["solana_rpc:fail"] += 1; self.last_error["solana_rpc"] = type(e).__name__
        return None


# ----------------------------------------------------------------- state (SQLite)
SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, agent TEXT, action TEXT,
    mint TEXT, symbol TEXT, reason TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS tokens (mint TEXT PRIMARY KEY, symbol TEXT, first_seen REAL, last_checked REAL,
    source TEXT, verdict TEXT, kill_code TEXT, kill_reason TEXT, score REAL, permanent INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS positions (id INTEGER PRIMARY KEY AUTOINCREMENT, mint TEXT, symbol TEXT, pair TEXT,
    status TEXT, opened_at REAL, closed_at REAL, entry_px REAL, entry_fill REAL, qty REAL, cost_usd REAL,
    peak_px REAL, last_px REAL, exit_px REAL, exit_fill REAL, proceeds_usd REAL, pnl_usd REAL, pnl_pct REAL,
    exit_reason TEXT, score REAL);
CREATE TABLE IF NOT EXISTS equity (ts REAL, equity REAL);
CREATE TABLE IF NOT EXISTS banned (mint TEXT PRIMARY KEY, ts REAL, reason TEXT);
"""

class State:
    def __init__(self, cfg):
        self.cfg = cfg
        self.db = sqlite3.connect(p(cfg, "db_path"))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(positions)")}
        for col, typ in (("side", "TEXT DEFAULT 'long'"), ("stop_px", "REAL"), ("notional", "REAL"),
                         ("fees_usd", "REAL DEFAULT 0"), ("funding_usd", "REAL DEFAULT 0"), ("last_funding_ts", "REAL")):
            if col not in cols:
                self.db.execute(f"ALTER TABLE positions ADD COLUMN {col} {typ}")
        self.logf = open(p(cfg, "log_path"), "a")
        if self.get("cash") is None:
            self.set("cash", cfg["starting_equity_usd"])
            self.set("starting_equity", cfg["starting_equity_usd"])
            self.set("created_at", now())
        self.db.commit()

    def get(self, k, d=None):
        r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else d

    def set(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (k, json.dumps(v)))

    def incr(self, k, n=1):
        self.set(k, (self.get(k, 0) or 0) + n)

    def log(self, agent, action, reason, mint=None, symbol=None, **data):
        ts = now()
        self.db.execute("INSERT INTO events (ts,agent,action,mint,symbol,reason,data) VALUES (?,?,?,?,?,?,?)",
                        (ts, agent, action, mint, symbol, reason, json.dumps(data, default=str)))
        line = {"ts": iso(ts), "agent": agent, "action": action, "symbol": symbol, "mint": mint, "reason": reason}
        if data: line["data"] = data
        self.logf.write(json.dumps(line, default=str) + "\n"); self.logf.flush()
        self.set("last_action:" + agent, {"ts": ts, "action": action, "symbol": symbol, "reason": reason})
        self.db.commit()
        if ts - getattr(self, "_last_status", 0) > 2:  # keep status.json fresh for the live site
            self._last_status = ts
            write_status(self.cfg, self)

    def open_positions(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM positions WHERE status='open' ORDER BY id")]

    def equity(self):
        cash = self.get("cash", 0.0)
        return cash + sum(r["qty"] * (r["last_px"] or r["entry_px"]) for r in self.open_positions())

    def commit(self):
        self.db.commit()


# ----------------------------------------------------------------- 1. SCOUT
class Scout:
    def __init__(self, cfg, http, st):
        self.c, self.h, self.st = cfg["scout"], http, st

    def ok_dex(self, dex):
        dex = (dex or "").lower()
        return any(dex == a or dex.startswith(a) for a in self.c["allowed_dexes"])

    def find(self):
        found = {}  # mint -> source
        c = self.c
        # Rotate sources each cycle so we don't hit both GeckoTerminal and DexScreener in the same loop
        # (those two share a rate-limit problem on Render). Alternate on cycle count.
        n = int(self.st.get("scout_cycles", 0) or 0)
        self.st.set("scout_cycles", n + 1)
        use_gecko = (n % 2 == 0)
        used = []
        if use_gecko and c.get("geckoterminal_new_pools_pages"):
            used.append("geckoterminal")
            for page in range(1, int(c.get("geckoterminal_new_pools_pages", 1)) + 1):
                j = self.h.get("geckoterminal", "https://api.geckoterminal.com/api/v2/networks/solana/new_pools",
                               {"page": page})
                for pool in (j or {}).get("data", []):
                    rel = pool.get("relationships", {})
                    dex = rel.get("dex", {}).get("data", {}).get("id")
                    mint = rel.get("base_token", {}).get("data", {}).get("id", "").split("_", 1)[-1]
                    if mint and mint not in STABLES and self.ok_dex(dex):
                        found.setdefault(mint, f"gecko_new:{dex}")
            trend = []
            for dur in (c.get("geckoterminal_trending_durations") or (["1h"] if c.get("geckoterminal_trending") else [])):
                j = self.h.get("geckoterminal", "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools",
                               {"duration": dur})
                trend += (j or {}).get("data", [])
            for pool in trend:
                rel = pool.get("relationships", {})
                dex = rel.get("dex", {}).get("data", {}).get("id")
                created = pool.get("attributes", {}).get("pool_created_at")
                mint = rel.get("base_token", {}).get("data", {}).get("id", "").split("_", 1)[-1]
                try:
                    age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(created.replace("Z", "+00:00"))).total_seconds() / 3600
                except Exception:
                    age_h = 1e9
                if mint and mint not in STABLES and self.ok_dex(dex) and age_h <= c["max_pair_age_hours"]:
                    found.setdefault(mint, f"gecko_trending:{dex}")
        else:
            used.append("dexscreener")
            for name, url in (("dexscreener_profiles", "https://api.dexscreener.com/token-profiles/latest/v1"),
                              ("dexscreener_boosts", "https://api.dexscreener.com/token-boosts/latest/v1"),
                              ("dexscreener_boosts", "https://api.dexscreener.com/token-boosts/top/v1")):
                if c.get(name if not name.endswith("boosts") else "dexscreener_boosts"):
                    for t in self.h.get("dexscreener", url) or []:
                        if t.get("chainId") == "solana" and t.get("tokenAddress") not in STABLES:
                            found.setdefault(t["tokenAddress"], name)
        if c.get("pumpfun_api") and not self.st.get("pumpfun_disabled_until", 0) > now():
            j = self.h.get("pumpfun", "https://frontend-api-v3.pump.fun/coins",
                           {"offset": 0, "limit": 50, "sort": "last_trade_timestamp", "order": "DESC",
                            "includeNsfw": "false"}, retries=0)
            if isinstance(j, list):
                for t in j:
                    if t.get("mint"): found.setdefault(t["mint"], "pumpfun")
            else:  # blocked from this network; back off for an hour
                self.st.set("pumpfun_disabled_until", now() + 3600)
        self.last_sources = used
        return found


def dex_pairs(http, mints):
    """DexScreener batch lookup (30 comma-separated addresses per call). Returns (best, lookup_ok).

    lookup_ok is False if every batch call failed or was rate-limited (so a missing pair is
    'deferred', not 'no pair'). True if at least one batch returned 200, even if a particular
    mint is absent from the response (that mint genuinely has no DexScreener pair).
    """
    best, any_ok, any_attempt = {}, False, False
    mints = list(mints)
    for i in range(0, len(mints), 30):
        chunk = mints[i:i + 30]
        any_attempt = True
        j = http.get("dexscreener", "https://api.dexscreener.com/tokens/v1/solana/" + ",".join(chunk))
        if j is None:
            continue
        any_ok = True
        for pr in j or []:
            m = pr.get("baseToken", {}).get("address")
            if m not in chunk: continue
            if f(pr.get("liquidity", {}).get("usd")) >= f((best.get(m) or {}).get("liquidity", {}).get("usd"), -1):
                best[m] = pr
    return best, (any_ok if any_attempt else False)


# ----------------------------------------------------------------- 2. FILTER
class Filter:
    def __init__(self, cfg, http):
        self.c, self.h = cfg["filter"], http

    def market_checks(self, pair, lookup_ok=True):
        """Cheap checks from DexScreener first (no extra API calls).

        If the DexScreener batch lookup failed / was rate-limited, return the special
        'deferred' code so the caller can recheck later without counting a filter kill.
        """
        if not pair:
            if not lookup_ok:
                return "deferred", "deferred (rate-limited): DexScreener/GeckoTerminal unavailable this cycle"
            return "no_pair", "no tradable Solana pair on DexScreener yet"
        liq = f(pair.get("liquidity", {}).get("usd"))
        if not pair.get("liquidity") and (pair.get("dexId") or "").startswith("pump"):
            return "liquidity", "still on pump.fun bonding curve (no pool liquidity yet)"
        if liq < self.c["min_liquidity_usd"]:
            return "liquidity", f"liquidity ${liq:,.0f} < ${self.c['min_liquidity_usd']:,.0f}"
        v1 = f(pair.get("volume", {}).get("h1"))
        if v1 < self.c["min_volume_1h_usd"]:
            return "volume_1h", f"1h volume ${v1:,.0f} < ${self.c['min_volume_1h_usd']:,.0f}"
        return None, None

    def safety_checks(self, mint):
        """RugCheck report + Solana RPC cross-check. Returns (code, reason, info)."""
        c, info = self.c, {}
        rc = self.h.get("rugcheck", f"https://api.rugcheck.xyz/v1/tokens/{mint}/report", timeout=20)
        time.sleep(0.4)  # be polite to the free API
        rpc_mint = self.h.rpc("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
        parsed = (((rpc_mint or {}).get("value") or {}).get("data") or {})
        parsed = parsed.get("parsed", {}).get("info", {}) if isinstance(parsed, dict) else {}
        mint_auth = parsed.get("mintAuthority") if parsed else (rc or {}).get("mintAuthority")
        freeze_auth = parsed.get("freezeAuthority") if parsed else (rc or {}).get("freezeAuthority")
        info["mint_authority"], info["freeze_authority"] = mint_auth, freeze_auth
        if c["require_mint_authority_revoked"] and mint_auth:
            return "mint_authority", "mint authority not revoked", info
        if c["require_no_freeze_authority"] and freeze_auth:
            return "freeze_authority", "freeze authority present", info
        if not rc:
            return "unverified", "RugCheck unavailable: can't verify LP lock / holders / dev history", info
        if rc.get("rugged"):
            return "rugged", "RugCheck marks token as rugged", info
        # LP lock on the main market
        markets = rc.get("markets") or []
        main = max(markets, key=lambda m: f((m.get("lp") or {}).get("quoteUSD")) + f((m.get("lp") or {}).get("baseUSD")),
                   default=None)
        lp_pct = f((main or {}).get("lp", {}).get("lpLockedPct"), 0.0)
        info["lp_locked_pct"], info["main_market"] = round(lp_pct, 1), (main or {}).get("marketType")
        if lp_pct < c["min_lp_locked_pct"]:
            return "lp_unlocked", f"LP only {lp_pct:.0f}% locked/burned (<{c['min_lp_locked_pct']}%)", info
        # top-10 holders, excluding pools / bonding curves / lockers
        excl = set()
        for m in markets:
            excl.add(m.get("pubkey"))
            excl.add(m.get("liquidityA")); excl.add(m.get("liquidityB"))
        for addr, ka in (rc.get("knownAccounts") or {}).items():
            if (ka or {}).get("type") in ("AMM", "LOCKER"): excl.add(addr)
        holders = [h for h in rc.get("topHolders") or [] if h.get("owner") not in excl and h.get("address") not in excl]
        top10 = sum(f(h.get("pct")) for h in holders[:10])
        info["top10_pct"] = round(top10, 2); info["holders"] = rc.get("totalHolders")
        if top10 > c["max_top10_holders_pct"]:
            return "top10_holders", f"top-10 holders own {top10:.1f}% (>{c['max_top10_holders_pct']}%)", info
        # dev wallet history
        prior = [t for t in rc.get("creatorTokens") or [] if t.get("mint") != mint]
        dead = [t for t in prior if f(t.get("marketCap")) < c["dev_dead_mcap_usd"]]
        info["dev_prior_tokens"], info["dev_dead_tokens"] = len(prior), len(dead)
        rug_risk = [r.get("name") for r in rc.get("risks") or [] if "rug" in (r.get("name") or "").lower()]
        if rug_risk:
            return "dev_rugs", "dev linked to past rugs: " + ", ".join(rug_risk), info
        if len(dead) >= c["dev_max_dead_prior_tokens"]:
            return "dev_rugs", f"dev wallet launched {len(dead)} prior tokens that died", info
        danger = [r.get("name") for r in rc.get("risks") or [] if r.get("level") == "danger"]
        if danger:
            return "rugcheck_danger", "RugCheck danger: " + ", ".join(danger[:3]), info
        return None, None, info


# ----------------------------------------------------------------- 3. ANALYST
class Analyst:
    def __init__(self, cfg):
        self.c = cfg["analyst"]; self.min_liq = cfg["filter"]["min_liquidity_usd"]

    def score(self, pair, info):
        pc, tx = pair.get("priceChange") or {}, (pair.get("txns") or {}).get("h1") or {}
        m5, h1 = f(pc.get("m5")), f(pc.get("h1"))
        momentum = 0.4 * clip01((m5 + 5) / 20) + 0.6 * clip01((h1 + 10) / 60)
        b, s = f(tx.get("buys")), f(tx.get("sells"))
        ratio = b / (b + s) if b + s else 0.0
        buy_sell = clip01((ratio - 0.4) / 0.3)
        liq = f(pair.get("liquidity", {}).get("usd"))
        liquidity = clip01(math.log10(max(liq, 1) / self.min_liq))  # 40k -> 0, 400k -> 1
        holders = clip01((20 - f(info.get("top10_pct"), 20)) / 15)
        age_h = (now() * 1000 - f(pair.get("pairCreatedAt"), now() * 1000)) / 3.6e6
        age = 0.3 if age_h < 0.25 else 1.0 if age_h < 6 else 0.7 if age_h < 24 else 0.4
        parts = {"momentum": momentum, "buy_sell": buy_sell, "liquidity": liquidity, "holders": holders, "age": age}
        w = self.c["weights"]
        total = sum(parts[k] * w[k] for k in parts) / sum(w.values())
        detail = {k: round(v, 2) for k, v in parts.items()}
        detail.update(m5=m5, h1=h1, buy_ratio=round(ratio, 2), liq=round(liq), age_h=round(age_h, 2))
        return round(total, 3), detail


# ----------------------------------------------------------------- 4. EXECUTOR
class Executor:
    def __init__(self, cfg, http, st, live=False):
        self.c, self.h, self.st, self.cfg = cfg["executor"], http, st, cfg
        self.live = live
        self.cost = (self.c["slippage_pct"] + self.c["fee_pct"]) / 100.0

    def buy(self, mint, symbol, pair, score):
        eq = self.st.equity(); cash = self.st.get("cash")
        size = min(eq * self.c["max_position_pct"] / 100.0, cash)
        if size < self.c["min_position_usd"]:
            self.st.log("Executor", "skip", f"size ${size:.2f} below minimum (cash ${cash:.2f})", mint, symbol)
            return
        px = f(pair.get("priceUsd"))
        if px <= 0:
            self.st.log("Executor", "skip", "no price", mint, symbol); return
        if self.live:
            live_swap(self.cfg, self.h, "buy", mint, size)  # raises: stubbed on purpose
        fill = px * (1 + self.cost)
        qty = size / fill
        self.st.db.execute("""INSERT INTO positions (mint,symbol,pair,status,opened_at,entry_px,entry_fill,qty,cost_usd,
            peak_px,last_px,score) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (mint, symbol, pair.get("pairAddress"), "open", now(), px, fill, qty, size, px, px, score))
        self.st.set("cash", cash - size); self.st.incr("trades_opened")
        self.st.log("Executor", "buy", f"PAPER buy ${size:.2f} ({self.c['max_position_pct']}% cap) @ ${px:.8g} "
                    f"(fill ${fill:.8g} incl {self.cost*100:.1f}% slip+fee), score {score}", mint, symbol,
                    size=size, px=px, fill=fill, qty=qty)

    def sell(self, pos, px, reason):
        if self.live:
            live_swap(self.cfg, self.h, "sell", pos["mint"], pos["qty"])
        fill = px * (1 - self.cost)
        proceeds = pos["qty"] * fill
        pnl = proceeds - pos["cost_usd"]; pnl_pct = pnl / pos["cost_usd"] * 100
        self.st.db.execute("""UPDATE positions SET status='closed', closed_at=?, exit_px=?, exit_fill=?, proceeds_usd=?,
            pnl_usd=?, pnl_pct=?, exit_reason=?, last_px=? WHERE id=?""",
            (now(), px, fill, proceeds, pnl, pnl_pct, reason, px, pos["id"]))
        self.st.set("cash", self.st.get("cash") + proceeds)
        self.st.incr("wins" if pnl > 0 else "losses")
        self.st.log("Executor", "sell", f"PAPER sell @ ${px:.8g}: {reason}; PnL {pnl:+.2f} USD ({pnl_pct:+.1f}%)",
                    pos["mint"], pos["symbol"], pnl=pnl, pnl_pct=pnl_pct)
        return pnl


def live_swap(cfg, http, side, mint, amount):
    """LIVE path (Jupiter). Deliberately NOT implemented: gated + stubbed.

    Guards: mode: live in config AND --live flag AND SOLANA_PRIVATE_KEY env AND DESK_LIVE_CONFIRM=I_UNDERSTAND_REAL_MONEY.
    TODO (only after Eric explicitly approves real-money trading with a dedicated burner wallet):
      1. GET {jupiter_quote_url}?inputMint=<SOL|mint>&outputMint=<mint|SOL>&amount=<lamports>&slippageBps=150
      2. POST https://lite-api.jup.ag/swap/v1/swap with quoteResponse + userPublicKey -> base64 tx
      3. Sign with the keypair from SOLANA_PRIVATE_KEY (solders), send via RPC, confirm, read actual fill.
    """
    raise NotImplementedError("LIVE trading is stubbed. No transaction was built, signed or sent. See README 'LIVE mode'.")


def live_guard(cfg, flag):
    if not flag:
        return False
    problems = []
    if cfg.get("mode") != "live": problems.append("config.yaml mode is not 'live'")
    if not os.environ.get("SOLANA_PRIVATE_KEY"): problems.append("SOLANA_PRIVATE_KEY env var not set")
    if os.environ.get("DESK_LIVE_CONFIRM") != "I_UNDERSTAND_REAL_MONEY": problems.append("DESK_LIVE_CONFIRM not set")
    if problems:
        sys.exit("LIVE refused: " + "; ".join(problems))
    return True


# ----------------------------------------------------------------- 5. RISK
class Risk:
    def __init__(self, cfg, st, ex):
        self.c, self.st, self.ex, self.cfg = cfg["risk"], st, ex, cfg

    def day_check(self):
        day = local_day(self.cfg)
        if self.st.get("day") != day:
            self.st.set("day", day); self.st.set("day_start_equity", self.st.equity()); self.st.set("killswitch", False)
            self.st.log("Risk", "new_day", f"day {day} start equity ${self.st.equity():.2f}")

    def killswitch(self):
        return bool(self.st.get("killswitch"))

    def manage(self, prices):
        """Mark open positions, apply hard stop / trailing TP / time stop, then daily loss limit."""
        c = self.c
        for pos in self.st.open_positions():
            pr = prices.get(pos["mint"])
            px = f((pr or {}).get("priceUsd"))
            if px <= 0:
                self.st.log("Risk", "hold", "no fresh price this cycle; holding", pos["mint"], pos["symbol"]); continue
            peak = max(pos["peak_px"] or px, px)
            self.st.db.execute("UPDATE positions SET last_px=?, peak_px=? WHERE id=?", (px, peak, pos["id"]))
            chg = (px / pos["entry_px"] - 1) * 100
            stop = pos["entry_px"] * (1 - c["hard_stop_pct"] / 100)
            reason = None
            if px <= stop:
                reason = f"hard stop -{c['hard_stop_pct']}% hit (price {chg:+.1f}%)"
                if c.get("no_reentry_after_stop"):
                    self.st.db.execute("INSERT OR REPLACE INTO banned VALUES (?,?,?)", (pos["mint"], now(), "stopped out"))
            elif peak >= pos["entry_px"] * (1 + c["trail_activation_pct"] / 100) and px <= peak * (1 - c["trail_pct"] / 100):
                reason = f"trailing TP: {c['trail_pct']}% off peak (peak {(peak/pos['entry_px']-1)*100:+.1f}%, now {chg:+.1f}%)"
            elif c.get("max_hold_minutes") and now() - pos["opened_at"] > c["max_hold_minutes"] * 60:
                reason = f"time stop {c['max_hold_minutes']}m"
            if reason:
                self.ex.sell(dict(pos, last_px=px), px, reason)
            else:
                self.st.log("Risk", "hold", f"price {chg:+.1f}% vs entry, peak {(peak/pos['entry_px']-1)*100:+.1f}%, "
                            f"stop ${stop:.8g}", pos["mint"], pos["symbol"])
        self.st.commit()
        start = self.st.get("day_start_equity") or self.st.equity()
        dd = (self.st.equity() / start - 1) * 100
        if dd <= -c["daily_loss_limit_pct"] and not self.killswitch():
            self.st.set("killswitch", True)
            self.st.log("Risk", "killswitch", f"daily loss {dd:.1f}% <= -{c['daily_loss_limit_pct']}%: closing all, no new entries today")
            for pos in self.st.open_positions():
                px = f((prices.get(pos["mint"]) or {}).get("priceUsd")) or pos["last_px"]
                self.ex.sell(pos, px, "daily loss kill switch")

    def can_enter(self, mint):
        c = self.c
        if self.killswitch(): return "kill switch active (daily loss limit)"
        opens = self.st.open_positions()
        if c.get("no_averaging_down") and any(o["mint"] == mint for o in opens):
            return "already holding (no averaging down / adding)"
        if len(opens) >= c["max_concurrent_positions"]:
            return f"max {c['max_concurrent_positions']} concurrent positions"
        if c.get("no_reentry_after_stop") and self.st.db.execute("SELECT 1 FROM banned WHERE mint=?", (mint,)).fetchone():
            return "stopped out before (no revenge trading)"
        return None


# ----------------------------------------------------------------- the desk loop
class Desk:
    def __init__(self, cfg, live=False):
        self.cfg, self.http = cfg, Http()
        self.st = State(cfg)
        self.scout, self.filter, self.analyst = Scout(cfg, self.http, self.st), Filter(cfg, self.http), Analyst(cfg)
        self.ex = Executor(cfg, self.http, self.st, live)
        self.risk = Risk(cfg, self.st, self.ex)
        self.st.set("mode", "LIVE" if live else "PAPER")

    def cycle(self):
        st, fc = self.st, self.cfg["filter"]
        self.risk.day_check()
        # Risk first: recheck open positions (also covers positions carried over from previous runs)
        opens = st.open_positions()
        if opens:
            prices, _ok = dex_pairs(self.http, [o["mint"] for o in opens])
            self.risk.manage(prices)
        # Scout
        found = self.scout.find()
        fresh = []
        for mint, src in found.items():
            row = st.db.execute("SELECT * FROM tokens WHERE mint=?", (mint,)).fetchone()
            if row and (row["permanent"] or row["verdict"] in ("traded",) or
                        now() - row["last_checked"] < fc["recheck_soft_kills_after_min"] * 60):
                continue
            # Deferred (rate-limited) tokens can be retried as soon as the source is off cooldown
            if row and row["verdict"] == "deferred":
                fresh.append((mint, src, False)); continue
            fresh.append((mint, src, row is None))
        fresh = fresh[: self.cfg["scout"]["max_candidates_per_cycle"]]
        new_count = sum(1 for x in fresh if x[2])
        st.log("Scout", "scan", f"{len(found)} pairs seen from {len(set(s.split(':')[0] for s in found.values()) or ['none'])} sources; "
               f"{new_count} new, {len(fresh) - new_count} rechecks", sources=Counter(s.split(":")[0] for s in found.values()))
        if not fresh:
            return
        pairs, lookup_ok = dex_pairs(self.http, [m for m, _, _ in fresh])
        deferred = 0
        for mint, src, is_new in fresh:
            pair = pairs.get(mint)
            sym = ("$" + pair["baseToken"]["symbol"]) if pair else mint[:6]
            code, reason = self.filter.market_checks(pair, lookup_ok=lookup_ok)
            info = {}
            if not code:
                code, reason, info = self.filter.safety_checks(mint)
            if code == "deferred":
                # Do not count as a filter kill. Recheck as soon as the source cools down.
                self._save(mint, sym, src, "deferred", "deferred", reason, None, 0)
                st.incr("deferred")
                deferred += 1
                st.log("Filter", "defer", reason, mint, sym, code=code, source=src)
                continue
            if is_new:
                st.incr("pairs_scanned")
            if code:
                perm = 1 if code in SAFETY_KILLS else 0
                self._save(mint, sym, src, "killed", code, reason, None, perm)
                st.incr("killed"); st.incr("kill:" + code)
                st.log("Filter", "kill", reason, mint, sym, code=code, source=src, **info)
                continue
            st.incr("passed_filter")
            st.log("Filter", "pass", f"passed all checks (LP {info.get('lp_locked_pct')}% locked, top10 {info.get('top10_pct')}%)",
                   mint, sym, **info)
            score, detail = self.analyst.score(pair, info)
            st.incr("scored")
            if score < self.cfg["analyst"]["min_score"]:
                self._save(mint, sym, src, "low_score", "low_score", f"score {score} < {self.cfg['analyst']['min_score']}", score, 0)
                st.log("Analyst", "reject", f"score {score} < {self.cfg['analyst']['min_score']}", mint, sym, **detail)
                continue
            st.log("Analyst", "approve", f"score {score} >= {self.cfg['analyst']['min_score']}", mint, sym, **detail)
            block = self.risk.can_enter(mint)
            if block:
                self._save(mint, sym, src, "blocked", "risk_block", block, score, 0)
                st.log("Risk", "block", block, mint, sym); continue
            self.ex.buy(mint, sym, pair, score)
            self._save(mint, sym, src, "traded", None, None, score, 1)
        st.commit()

    def _save(self, mint, sym, src, verdict, code, reason, score, perm):
        self.st.db.execute("""INSERT INTO tokens (mint,symbol,first_seen,last_checked,source,verdict,kill_code,kill_reason,score,permanent)
            VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(mint) DO UPDATE SET last_checked=excluded.last_checked,
            verdict=excluded.verdict, kill_code=excluded.kill_code, kill_reason=excluded.kill_reason,
            score=excluded.score, permanent=excluded.permanent, symbol=excluded.symbol""",
            (mint, sym, now(), now(), src, verdict, code, reason, score, perm))

    def run(self, minutes):
        end = now() + minutes * 60
        self.st.log("Logger", "session_start", f"{self.st.get('mode')} session for {'continuous' if minutes > 1e5 else str(minutes) + ' min'}, equity ${self.st.equity():.2f}")
        n = 0
        try:
            while now() < end:
                t0 = now(); n += 1
                try:
                    self.cycle()
                except Exception as e:  # never die mid-session; log and continue
                    self.st.log("Logger", "error", f"cycle {n} error: {type(e).__name__}: {e}")
                self.st.db.execute("INSERT INTO equity VALUES (?,?)", (now(), self.st.equity()))
                self.st.set("api_stats_last_session", {"stats": dict(self.http.stats), "errors": self.http.last_error})
                self.st.commit()
                write_status(self.cfg, self.st)
                time.sleep(max(1, min(self.cfg["loop_interval_sec"] - (now() - t0), end - now())))
        except KeyboardInterrupt:
            pass
        api = dict(self.http.stats)
        self.st.set("api_stats_last_session", {"stats": api, "errors": self.http.last_error})
        self.st.log("Logger", "session_end", f"{n} cycles, equity ${self.st.equity():.2f}", api=api)
        write_status(self.cfg, self.st)


# ----------------------------------------------------------------- status / dashboard
def _event_kind(r):
    act, reason = r.get("action") or "", (r.get("reason") or "").lower()
    return {
        "scan": "scout_found",
        "kill": "filter_killed",
        "pass": "filter_passed",
        "defer": "filter_deferred",
        "approve": "analyst_scored",
        "reject": "analyst_rejected",
        "buy": "executor_buy",
        "block": "risk_block",
        "hold": "risk_hold",
        "killswitch": "risk_killswitch",
        "new_day": "logger_write",
        "session_start": "logger_write",
        "session_end": "logger_write",
        "closed": "logger_write",
        "error": "logger_write",
        "skip": "executor_skip",
    }.get(act, act if act != "sell" else (
        "risk_stop" if "hard stop" in reason else
        "risk_trail_exit" if "trailing" in reason else
        "executor_sell"))


def _event(cfg, r):
    return {
        "id": r["id"], "ts": r["ts"], "t": local_hms(cfg, r["ts"]),
        "kind": _event_kind(r), "agent": r["agent"], "action": r["action"],
        "symbol": r.get("symbol"), "reason": r.get("reason"), "mint": r.get("mint"),
    }


def status(cfg, st=None, n_log=20):
    st = st or State(cfg)
    start = st.get("starting_equity"); eq = st.equity()
    kills = Counter({r[0][5:]: json.loads(r[1]) for r in st.db.execute("SELECT k,v FROM kv WHERE k LIKE 'kill:%'")})
    opens = st.open_positions()
    closed = [dict(r) for r in st.db.execute("SELECT * FROM positions WHERE status='closed' ORDER BY id DESC LIMIT 20")]
    evrows = [dict(r) for r in st.db.execute(
        "SELECT id,ts,agent,action,mint,symbol,reason FROM events ORDER BY id DESC LIMIT ?", (max(n_log, 80),))]
    logs = evrows  # same rows; last_log is formatted below
    agents = {a: st.get("last_action:" + a) for a in AGENTS}
    realized = sum(r[0] or 0 for r in st.db.execute("SELECT pnl_usd FROM positions WHERE status='closed'"))
    return {
        "mode": st.get("mode", "PAPER"), "market": st.cfg.get("market", "meme"), "as_of": iso(),
        "market_note": st.get("market_note"),
        "equity_usd": round(eq, 2), "starting_equity_usd": start, "pnl_pct": round((eq / start - 1) * 100, 2),
        "multiplier": round(eq / start, 3), "cash_usd": round(st.get("cash"), 2), "realized_pnl_usd": round(realized, 2),
        "wins": st.get("wins", 0), "losses": st.get("losses", 0),
        "pairs_scanned": st.get("pairs_scanned", 0), "killed": st.get("killed", 0),
        "deferred": st.get("deferred", 0),
        "passed_filter": st.get("passed_filter", 0), "scored": st.get("scored", 0),
        "trades_opened": st.get("trades_opened", 0),
        "kill_rate_pct": round(100 * st.get("killed", 0) / max(1, st.get("killed", 0) + st.get("passed_filter", 0)), 1),
        "killswitch": bool(st.get("killswitch")),
        "daily_pnl_pct": round((eq / (st.get("day_start_equity") or start) - 1) * 100, 2) if (st.get("day_start_equity") or start) else 0.0,
        "daily_loss_limit_pct": (cfg.get("risk") or {}).get("daily_loss_limit_pct", 15),
        "open_positions": [{"symbol": o["symbol"], "mint": o["mint"], "side": o.get("side") or "long",
                            "cost_usd": round(o["cost_usd"], 2), "notional_usd": round(o.get("notional") or o["cost_usd"], 2),
                            "entry_px": o["entry_px"], "last_px": o["last_px"], "stop_px": o.get("stop_px"),
                            "chg_pct": round(sgn(o) * (o["last_px"] / o["entry_px"] - 1) * 100, 2),
                            "peak_pct": round(sgn(o) * (o["peak_px"] / o["entry_px"] - 1) * 100, 2)} for o in opens],
        "recent_closed": [{"symbol": c["symbol"], "pnl_usd": round(c["pnl_usd"], 2), "pnl_pct": round(c["pnl_pct"], 1),
                           "exit_reason": c["exit_reason"]} for c in closed],
        "top_kill_reasons": kills.most_common(8),
        "agents": agents,
        "api_last_session": st.get("api_stats_last_session"),
        "last_log": [f"{local_hms(cfg, l['ts'])} {l['agent']}: {l['action']} {l['symbol'] or ''} {l['reason'] or ''}".strip()
                     for l in logs],
        "events": [_event(cfg, r) for r in evrows],
    }


def sgn(o):
    return -1 if (o.get("side") or "long") == "short" else 1


def write_status(cfg, st):
    try:
        fn = os.path.join(HERE, st.cfg.get("status_file", "status.json"))
        with open(fn + ".tmp", "w") as fh:
            json.dump(status(st.cfg, st, 40), fh, default=str, indent=1)
        os.replace(fn + ".tmp", fn)
    except Exception:
        pass


STATIC_FILES = {"three.module.min.js", "OrbitControls.js"}  # vendored Three.js (MIT), served read-only


def make_desk(cfg, mode):
    c = mode_cfg(cfg, mode)
    if mode == "meme":
        return Desk(c, live=False)
    from markets import BarDesk
    return BarDesk(c)


def serve(cfg, port, host="127.0.0.1"):
    """Continuous PAPER loops for every enabled market + a strictly read-only web app on 127.0.0.1:<port>.

    Routes (GET/HEAD only): / and /overview, /dashboard?m=, /office?m=, /bridge?m=, /office3d?m=, /static/(vendored three.js), /status.json?m=, /healthz (+ .frag partials).
    Pages only render the public status snapshots; no controls, config, env, keys or wallet code are reachable.
    """
    import threading
    from urllib.parse import urlparse, parse_qs
    from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
    from views import dashboard_html, office_html, bridge_html, office3d_html, overview_html
    modes = enabled_modes(cfg)
    files = {m: os.path.join(HERE, mode_cfg(cfg, m)["status_file"]) for m in modes}

    def loop(mode):
        while True:  # restart the session loop if anything ever escapes
            try:
                make_desk(cfg, mode).run(60 * 24 * 365)
            except Exception as e:
                print(f"{mode} loop crashed, restarting in 10s:", e, flush=True); time.sleep(10)
    for m in modes:
        threading.Thread(target=loop, args=(m,), daemon=True, name=m).start()

    def snap(m):
        try:
            with open(files[m]) as fh:
                return json.load(fh)
        except Exception:
            return None

    class H(BaseHTTPRequestHandler):
        server_version = "Desk"; sys_version = ""
        def _send(self, code, body, ctype, cache="no-store"):
            b = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", cache); self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline' 'self'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            if self.command != "HEAD": self.wfile.write(b)
        def do_GET(self):
            u = urlparse(self.path); path = u.path
            m = (parse_qs(u.query).get("m") or ["meme"])[0]
            if m not in files: m = modes[0]
            if path.startswith("/static/"):
                name = path[len("/static/"):]
                if name not in STATIC_FILES:
                    return self._send(404, "not found", "text/plain")
                try:
                    with open(os.path.join(HERE, "static", name), "rb") as fh:
                        body = fh.read()
                except OSError:
                    return self._send(404, "not found", "text/plain")
                return self._send(200, body, "application/javascript; charset=utf-8", cache="public, max-age=86400")
            if path == "/healthz":
                ages = {k: round(now() - os.path.getmtime(v), 1) if os.path.exists(v) else None for k, v in files.items()}
                ok = all(a is not None and a < 300 for a in ages.values())
                return self._send(200 if ok else 503, json.dumps({"ok": ok, "status_age_sec": ages, "mode": "PAPER"}), "application/json")
            if path in ("/", "/overview", "/overview.frag"):
                return self._send(200, overview_html({k: snap(k) for k in modes}, fragment=path.endswith(".frag")), "text/html; charset=utf-8")
            if path == "/overview.json":
                return self._send(200, json.dumps({k: snap(k) for k in modes}, default=str), "application/json")
            s = snap(m)
            if s is None:
                return self._send(503, "warming up, refresh in a few seconds", "text/plain")
            if path == "/status.json":
                return self._send(200, json.dumps(s, default=str), "application/json")
            if path in ("/dashboard", "/dashboard.frag"):
                return self._send(200, dashboard_html(s, cfg, live=True, fragment=path.endswith(".frag")), "text/html; charset=utf-8")
            if path == "/office":
                return self._send(200, office_html(s, cfg, live=True), "text/html; charset=utf-8")
            if path == "/bridge":
                return self._send(200, bridge_html(s, cfg, live=True), "text/html; charset=utf-8")
            if path == "/office3d":
                return self._send(200, office3d_html(s, cfg, live=True), "text/html; charset=utf-8")
            return self._send(404, "not found", "text/plain")
        do_HEAD = do_GET
        def _deny(self): self._send(405, "read-only", "text/plain")
        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _deny
        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    print(f"serving read-only desks {modes} on http://{host}:{port}", flush=True)
    ThreadingHTTPServer((host, port), H).serve_forever()


def main():
    ap = argparse.ArgumentParser(description="Memecoin Desk (paper by default)")
    ap.add_argument("cmd", choices=["run", "serve", "status", "dashboard", "office", "bridge", "reset"])
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--host", default="127.0.0.1", help="bind address for serve (default localhost)")
    ap.add_argument("--mode", choices=["meme", "futures", "forex"], default="meme", help="market desk")
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--config")
    ap.add_argument("--live", action="store_true", help="LIVE trading (gated, stubbed). Default is PAPER.")
    a = ap.parse_args()
    cfg = load_cfg(a.config)
    mc = mode_cfg(cfg, a.mode)
    if a.cmd == "run":
        if a.mode == "meme":
            d = Desk(mc, live=live_guard(cfg, a.live))
        else:
            if a.live: sys.exit(f"LIVE {a.mode} is stubbed and refused.")
            d = make_desk(cfg, a.mode)
        d.run(a.minutes)
        print(json.dumps(status(mc, d.st), indent=1, default=str))
    elif a.cmd == "serve":
        serve(cfg, int(os.environ.get("PORT") or a.port), os.environ.get("HOST") or a.host)
    elif a.cmd == "status":
        print(json.dumps(status(mc, State(mc) if a.mode == "meme" else __import__("markets").BarState(mc)), indent=1, default=str))
    elif a.cmd == "dashboard":
        from views import dashboard_html
        st = State(mc) if a.mode == "meme" else __import__("markets").BarState(mc)
        out = p(cfg, "dashboard_path") if a.mode == "meme" else os.path.join(HERE, f"dashboard_{a.mode}.html")
        open(out, "w").write(dashboard_html(status(mc, st, 40), cfg)); print(out)
    elif a.cmd == "office":
        from views import office_html
        st = State(mc) if a.mode == "meme" else __import__("markets").BarState(mc)
        write_status(mc, st)
        out = os.path.join(HERE, "office.html" if a.mode == "meme" else f"office_{a.mode}.html")
        open(out, "w").write(office_html(status(mc, st, 40), cfg)); print(out)
    elif a.cmd == "bridge":
        from views import bridge_html
        st = State(mc) if a.mode == "meme" else __import__("markets").BarState(mc)
        write_status(mc, st)
        out = os.path.join(HERE, "bridge.html" if a.mode == "meme" else f"bridge_{a.mode}.html")
        open(out, "w").write(bridge_html(status(mc, st, 40), cfg)); print(out)
    elif a.cmd == "reset":
        for fn in (p(mc, "db_path"), p(mc, "log_path")):
            if os.path.exists(fn): os.rename(fn, fn + f".bak{int(now())}")
        print("state archived; next run starts fresh at $%.2f" % cfg["starting_equity_usd"])


if __name__ == "__main__":
    main()
