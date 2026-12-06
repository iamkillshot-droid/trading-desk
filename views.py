from pathlib import Path
"""HTML views: reel-style dashboard and pixel-art office. Self-contained, no external assets."""
import html, json

ROLE_INFO = {
    "Scout":    ("TRADING FLOOR - SCAN DESK", "new pairs"),
    "Filter":   ("FILTER ROOM", "kills ~98%"),
    "Analyst":  ("RESEARCH / ANALYST", "scores 0-1"),
    "Executor": ("EXECUTION DESK", "max 8% size"),
    "Risk":     ("RISK OFFICE", "-6% stop / trail"),
    "Logger":   ("LOG ARCHIVE", "every decision"),
}
KILL_LABEL = {
    "liquidity": "Liquidity < $40k", "volume_1h": "Last-hour volume too low", "top10_holders": "Top-10 holders > 20%",
    "mint_authority": "Mint authority not revoked", "freeze_authority": "Freeze authority present",
    "lp_unlocked": "LP not locked/burned", "dev_rugs": "Dev wallet linked to past rugs", "rugged": "Already rugged",
    "rugcheck_danger": "RugCheck danger flag", "no_pair": "No tradable pair yet", "unverified": "Couldn't verify (API down)",
}

MARKETS = {"meme": "Meme coins", "futures": "Futures", "forex": "Forex"}
SUBTITLE = {
    "meme": {"Scout": "new pairs", "Filter": "kills ~98%", "Analyst": "scores 0-1", "Executor": "max 8% size", "Risk": "-6% stop / trail", "Logger": "every decision"},
    "futures": {"Scout": "Hyperliquid perps", "Filter": "spread/ATR/ADX/funding", "Analyst": "MTF trend 0-1", "Executor": "1% risk, <=3x, L/S", "Risk": "ATR stop / trail", "Logger": "every decision"},
    "forex": {"Scout": "FX majors + gold", "Filter": "session/spread/ATR/ADX", "Analyst": "MTF trend 0-1", "Executor": "1% risk, <=3x, L/S", "Risk": "ATR stop / trail", "Logger": "every decision"},
}
SCAN_LBL = {"meme": "Pairs scanned", "futures": "Instrument checks", "forex": "Instrument checks"}
KILL_LABEL.update({"stale": "Stale data / market closed", "spread": "Spread too wide", "low_vol": "Low volatility (ATR)",
                   "chop": "Chop (ADX too low)", "funding": "Funding extreme", "news_window": "News blackout window", "no_data": "No data"})

def nav(page, market):
    tabs = "".join(
        f"<a class=\"{'on' if page == p else ''}\" href=\"/{p}?m={market}\">{lbl}</a>"
        for p, lbl in (("overview", "OVERVIEW"), ("dashboard", "DASHBOARD"), ("office", "PIXEL OFFICE"), ("office3d", "3D OFFICE"), ("bridge", "BRIDGE")))
    mk = "".join(
        f"<a class=\"mk{' on' if market == m else ''}\" href=\"/{page}?m={m}\">{lbl}</a>"
        for m, lbl in MARKETS.items())
    return f"<div class=\"nav\">{tabs}<span class=\"sep\">|</span>{mk}<span>read-only live view - paper trading</span></div>"

def kfmt(n):
    n = n or 0
    return f"{n/1000:.1f}k" if n >= 1000 else str(n)

def e(s):
    return html.escape(str(s if s is not None else ""))

def agent_line(a):
    if not a: return "idle"
    sym = (a.get("symbol") or "") + " " if a.get("symbol") else ""
    return f"{a.get('action')}: {sym}{a.get('reason') or ''}"


def dashboard_html(s, cfg, live=False, fragment=False):
    mk = s.get("market", "meme")
    eq, mult, pnl = s["equity_usd"], s["multiplier"], s["pnl_pct"]
    col = "#39ff14" if pnl >= 0 else "#ff3b5c"
    agents = "".join(
        f"<div class='ag'><div class='an'><span class='dot'></span>{e(r)}<small>{e(SUBTITLE.get(mk, SUBTITLE['meme'])[r])}</small></div>"
        f"<div class='aa'>{e(agent_line(s['agents'].get(r)))}</div></div>" for r in ROLE_INFO)
    total_k = sum(c for _, c in s["top_kill_reasons"]) or 1
    kills = "".join(f"<tr><td>{e(KILL_LABEL.get(k, k))}</td><td class='r'>{c}</td>"
                    f"<td><div class='bar'><i style='width:{100*c/total_k:.0f}%'></i></div></td></tr>"
                    for k, c in s["top_kill_reasons"]) or "<tr><td colspan=3>nothing killed yet</td></tr>"
    opens = "".join(f"<tr><td>{e(o['symbol'])}</td><td class='r'>{(o.get('side','long')+' ') if mk!='meme' else ''}${o.get('notional_usd', o['cost_usd'])}</td>"
                    f"<td class='r {'g' if o['chg_pct']>=0 else 'rd'}'>{o['chg_pct']:+.1f}%</td><td class='r'>{o['peak_pct']:+.1f}%</td></tr>"
                    for o in s["open_positions"]) or "<tr><td colspan=4>flat - no open positions</td></tr>"
    closed = "".join(f"<tr><td>{e(c['symbol'])}</td><td class='r {'g' if c['pnl_usd']>=0 else 'rd'}'>{c['pnl_usd']:+.2f} ({c['pnl_pct']:+.1f}%)</td>"
                     f"<td>{e(c['exit_reason'])}</td></tr>" for c in s["recent_closed"]) or "<tr><td colspan=3>no closed trades yet</td></tr>"
    logs = "".join(f"<div>{e(l)}</div>" for l in s["last_log"])
    navh = nav("dashboard", mk) if live else ""
    body = f"""<div class=wrap>{navh}
<h1><b>{ {'meme':'MEMECOIN DESK','futures':'FUTURES DESK','forex':'FOREX DESK'}.get(mk) }</b> &nbsp;/ { {'meme':'Solana','futures':'Hyperliquid perps','forex':'FX majors'}.get(mk) } &nbsp;/ 6 agents{(' &nbsp;/ <span style=color:#ffb000>'+e(s.get('market_note'))+'</span>') if s.get('market_note') not in (None,'open','24/7') else ''} <span class=mode>{e(s['mode'])} MODE{' - KILL SWITCH' if s['killswitch'] else ''}</span></h1>
<div class=grid>
 <div class=card style="grid-column:span 5"><div class=lbl>Equity</div><div class=big>${eq:,.2f}</div>
  <div class=mult>{mult:.2f}x &nbsp;<span style="font-size:16px">({pnl:+.2f}%) from ${s['starting_equity_usd']:,.0f}</span></div></div>
 <div class=card style="grid-column:span 2"><div class=lbl>W / L</div><div class=kpi><span class=g>{s['wins']}</span> / <span class=rd>{s['losses']}</span></div></div>
 <div class=card style="grid-column:span 2"><div class=lbl>{SCAN_LBL.get(mk)}</div><div class=kpi>{kfmt(s['pairs_scanned'])}</div></div>
 <div class=card style="grid-column:span 3"><div class=lbl>Killed / scored / traded</div><div class=kpi><span class=rd>{s['kill_rate_pct']}%</span></div>
  <div>{s['killed']} killed - {s['scored']} scored - {s['trades_opened']} traded</div></div>
 <div class=card style="grid-column:span 7"><div class=lbl>Desk - 6 agents</div>{agents}</div>
 <div class=card style="grid-column:span 5"><div class=lbl>Why they died</div><table>{kills}</table></div>
 <div class=card style="grid-column:span 5"><div class=lbl>Open positions</div><table><tr><td>{'token' if mk=='meme' else 'instrument'}</td><td class=r>{'size' if mk=='meme' else 'side / notional'}</td><td class=r>now</td><td class=r>peak</td></tr>{opens}</table></div>
 <div class=card style="grid-column:span 7"><div class=lbl>Closed trades</div><table>{closed}</table></div>
 <div class=card style="grid-column:span 12"><div class=lbl>Rolling log</div><div class=log>{logs}</div></div>
</div><div class=foot>As of {e(s['as_of'])} (UTC). Paper trading on live { {'meme':'DexScreener / GeckoTerminal / RugCheck / Solana RPC','futures':'Hyperliquid public info API','forex':'Yahoo Finance chart (near-real-time)'}.get(mk) } data. Simulated fills include slippage + fees. Not financial advice.{' Live view: updates every 3s.' if live else ''}</div>
</div>"""
    if fragment:
        return body
    js = LIVE_JS if live else ""
    refresh = "" if live else "<meta http-equiv=refresh content=15>"
    return HEAD.replace("__MODE__", e(s["mode"])).replace("__COL__", col).replace("__REFRESH__", refresh) + body + js + "</body></html>"


LIVE_JS = """<script>const MK=new URLSearchParams(location.search).get('m')||'meme';setInterval(()=>fetch('/dashboard.frag?m='+MK+'&t='+Date.now()).then(r=>r.ok?r.text():null).then(h=>{if(h){const l=document.querySelector('.log');document.querySelector('.wrap').outerHTML=h;}}).catch(()=>{}),3000);</script>"""
HEAD = """<!doctype html><html><head><meta charset=utf-8>__REFRESH__<meta name=viewport content="width=device-width,initial-scale=1">
<title>Memecoin Desk - __MODE__</title><style>
body{margin:0;background:#07090c;color:#cfd8dc;font:14px/1.4 ui-monospace,Menlo,Consolas,monospace}
.wrap{max-width:1180px;margin:0 auto;padding:22px}
h1{font-size:15px;letter-spacing:3px;color:#7f8c8d;margin:0 0 14px} h1 b{color:#39ff14}
.mode{float:right;border:1px solid #39ff14;color:#39ff14;padding:2px 10px;border-radius:12px;font-size:12px}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:14px}
.card{background:#0d1117;border:1px solid #1c2530;border-radius:12px;padding:16px;box-shadow:0 0 24px rgba(57,255,20,.04)}
.big{font-size:56px;font-weight:800;color:__COL__;text-shadow:0 0 18px __COL__66;line-height:1}
.lbl{font-size:11px;letter-spacing:2px;color:#607d8b;text-transform:uppercase;margin-bottom:8px}
.mult{font-size:26px;color:__COL__;margin-top:6px} .kpi{font-size:30px;font-weight:700}
.g{color:#39ff14} .rd{color:#ff3b5c} .r{text-align:right}
.ag{display:flex;gap:10px;border-bottom:1px solid #151d26;padding:7px 0} .an{width:150px;color:#e0f7fa;font-weight:700}
.an small{display:block;font-weight:400;color:#546e7a;font-size:11px} .aa{flex:1;color:#9ccc65;font-size:12.5px}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#39ff14;box-shadow:0 0 8px #39ff14;margin-right:7px}
table{width:100%;border-collapse:collapse;font-size:13px} td{padding:5px 4px;border-bottom:1px solid #151d26}
.bar{background:#1a1f26;height:8px;border-radius:4px;width:120px} .bar i{display:block;height:8px;border-radius:4px;background:#ff3b5c;box-shadow:0 0 8px #ff3b5c}
.log{height:260px;overflow:auto;font-size:12px;color:#8fa3ad} .log div{border-bottom:1px dashed #131a22;padding:2px 0}
.foot{color:#455a64;font-size:11px;margin-top:14px}
.nav .sep{color:#333;margin:0 6px}.nav a.mk{border-color:#3a2a4a;color:#c39cff}.nav a.mk.on{background:#b07cff;color:#000}
.nav{margin-bottom:14px;font-size:12px}.nav a{color:#9ccc65;text-decoration:none;border:1px solid #2a3a2a;padding:4px 12px;border-radius:8px;margin-right:8px}.nav a.on{background:#39ff14;color:#000}.nav span{color:#455a64;margin-left:8px}
</style></head><body>"""


def office_html(s, cfg, live=False):
    mk = s.get("market", "meme")
    data = json.dumps(s, default=str).replace("</", "<\\/")
    navh = nav("office", mk).replace('class="nav"', 'class="nav" style="width:min(1280px,100%);margin:8px auto 0"') if live else ""
    tmpl = Path(__file__).with_name("office_page.html").read_text()
    return (tmpl.replace("__DATA__", data).replace("__NAV__", navh)
            .replace("__POLL__", "3000" if live else "10000"))


def bridge_html(s, cfg, live=False):
    mk = s.get("market", "meme")
    data = json.dumps(s, default=str).replace("</", "<\\/")
    navh = nav("bridge", mk).replace('class="nav"', 'class="nav" style="width:min(1280px,100%);margin:8px auto 0"') if live else ""
    tmpl = Path(__file__).with_name("bridge_page.html").read_text()
    return (tmpl.replace("__DATA__", data).replace("__NAV__", navh)
            .replace("__POLL__", "3000" if live else "10000"))


def office3d_html(s, cfg, live=False):
    mk = s.get("market", "meme")
    data = json.dumps(s, default=str).replace("</", "<\\/")
    navh = nav("office3d", mk).replace('class="nav"', 'class="nav" style="width:min(1280px,100%);margin:8px auto 0"') if live else ""
    tmpl = Path(__file__).with_name("office3d_page.html").read_text()
    return (tmpl.replace("__DATA__", data).replace("__NAV__", navh)
            .replace("__POLL__", "3000" if live else "10000"))


def overview_html(snaps, live=True, fragment=False):
    cards = ""
    for mk, lbl in MARKETS.items():
        s = snaps.get(mk)
        if not s:
            cards += f"<div class=card style='grid-column:span 4'><div class=lbl>{lbl}</div>not running</div>"; continue
        col = "#39ff14" if s["pnl_pct"] >= 0 else "#ff3b5c"
        la = s["last_log"][0] if s["last_log"] else ""
        note = s.get("market_note") or ""
        cards += f"""<div class=card style='grid-column:span 4'><div class=lbl>{lbl}{(' - ' + e(note)) if note not in ('', 'open', '24/7') else ''}</div>
<div class=big style='font-size:40px;color:{col};text-shadow:0 0 14px {col}66'>${s['equity_usd']:,.2f}</div>
<div class=mult style='color:{col};font-size:20px'>{s['multiplier']:.2f}x ({s['pnl_pct']:+.2f}%)</div>
<div style='margin:10px 0'>W/L <span class=g>{s['wins']}</span>/<span class=rd>{s['losses']}</span> - {len(s['open_positions'])} open - {kfmt(s['pairs_scanned'])} scanned - {s['kill_rate_pct']}% killed - {s['trades_opened']} traded</div>
<div class=aa style='font-size:12px;min-height:34px'>{e(la)}</div>
<div class=nav style='margin:10px 0 0'><a href='/dashboard?m={mk}'>dashboard</a><a href='/office?m={mk}'>office</a><a href='/bridge?m={mk}'>bridge</a><a href='/office3d?m={mk}'>3d</a></div></div>"""
    body = f"""<div class=wrap>{nav('overview', 'meme')}<h1><b>TRADING DESKS</b> &nbsp;/ 3 markets &nbsp;/ 6 agents each &nbsp;/ PAPER</h1>
<div class=grid>{cards}</div><div class=foot>Each desk is a separate paper account that started at $280. Live market data, simulated fills. Updates every 3s. Not financial advice.</div></div>"""
    if fragment: return body
    js = "<script>setInterval(()=>fetch('/overview.frag?t='+Date.now()).then(r=>r.ok?r.text():null).then(h=>{if(h)document.querySelector('.wrap').outerHTML=h}).catch(()=>{}),3000);</script>"
    return HEAD.replace("__MODE__", "PAPER").replace("__COL__", "#39ff14").replace("__REFRESH__", "") + body + js + "</body></html>"
