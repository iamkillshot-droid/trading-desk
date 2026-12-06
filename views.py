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
        for p, lbl in (("overview", "OVERVIEW"), ("dashboard", "DASHBOARD"), ("office", "PIXEL OFFICE")))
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
    labels = json.dumps(KILL_LABEL)
    navh = nav("office", mk).replace('class="nav"', 'class="nav" style="width:960px;margin:12px auto 0"') if live else ""
    return (OFFICE_TEMPLATE.replace("__DATA__", data).replace("__KILL__", labels).replace("__NAV__", navh)
            .replace("__POLL__", "3000" if live else "10000"))


OFFICE_TEMPLATE = r"""<!doctype html><html><head><meta charset=utf-8><title>Memecoin Desk - Office</title>
<style>
html,body{margin:0;background:#0b0e14;color:#e6e6e6;font-family:"Courier New",ui-monospace,monospace}
#wrap{position:relative;width:960px;height:640px;margin:16px auto;image-rendering:pixelated}
canvas{position:absolute;left:0;top:0;width:960px;height:640px;image-rendering:pixelated;image-rendering:crisp-edges}
.tag,.bub,.cnt,.zone,.screen{position:absolute;font-weight:bold;pointer-events:none}
.zone{font-size:11px;letter-spacing:1px;color:#fff;background:#1d2433;border:2px solid #000;padding:2px 6px;box-shadow:2px 2px 0 #000}
.tag{font-size:11px;background:#000;color:#fff;padding:1px 5px;border:1px solid #fff;transform:translateX(-50%)}
.cnt{font-size:11px;color:#39ff14;text-shadow:1px 1px 0 #000;transform:translateX(-50%)}
.bub{font-size:10.5px;line-height:1.25;width:178px;background:#fff;color:#111;border:2px solid #000;padding:4px 6px;
  box-shadow:3px 3px 0 rgba(0,0,0,.6);transform:translateX(-50%)}
.bub:after{content:"";position:absolute;left:50%;bottom:-8px;margin-left:-6px;border:6px solid transparent;border-top-color:#000}
.screen{left:330px;top:6px;width:300px;height:64px;background:#020;border:3px solid #333;box-shadow:0 0 0 3px #000,0 0 18px #39ff1455;
  color:#39ff14;font-size:12px;padding:4px 8px;box-sizing:border-box;text-align:center}
.screen .eq{font-size:20px;text-shadow:0 0 8px #39ff14}
.neg{color:#ff3b5c!important;text-shadow:0 0 8px #ff3b5c!important}
#foot{width:960px;margin:0 auto;color:#7a8599;font-size:12px}
.nav .sep{color:#333;margin:0 6px}.nav a.mk{border-color:#3a2a4a;color:#c39cff}.nav a.mk.on{background:#b07cff;color:#000}
.nav{font-size:12px;font-family:ui-monospace,monospace}.nav a{color:#9ccc65;text-decoration:none;border:1px solid #2a3a2a;padding:4px 12px;border-radius:8px;margin-right:8px}.nav a.on{background:#39ff14;color:#000}.nav span{color:#455a64;margin-left:8px}
</style></head><body>__NAV__
<div id=wrap><canvas id=c width=480 height=320></canvas><div id=ov></div></div>
<div id=foot></div>
<script>
let S = __DATA__; const KL = __KILL__;
const cv = document.getElementById('c'), g = cv.getContext('2d'), ov = document.getElementById('ov');
// 3x2 room grid in 480x320 logical pixels (scaled 2x)
const ROOMS = [
 {role:'Scout',   zone:'TRADING FLOOR - SCAN DESK', x:0,   y:40,  floor:['#2b3a55','#304263'], shirt:'#3fa7ff', hair:'#3b2416'},
 {role:'Filter',  zone:'FILTER ROOM',               x:160, y:40,  floor:['#4a2b35','#55313d'], shirt:'#ff3b5c', hair:'#111'},
 {role:'Analyst', zone:'RESEARCH / ANALYST',        x:320, y:40,  floor:['#2f4a35','#35533c'], shirt:'#b07cff', hair:'#d9a441'},
 {role:'Executor',zone:'EXECUTION DESK',            x:0,   y:180, floor:['#4a4329','#544c2f'], shirt:'#39ff14', hair:'#5a3a1a'},
 {role:'Risk',    zone:'RISK OFFICE',               x:160, y:180, floor:['#3d2f4f','#45355a'], shirt:'#ffb000', hair:'#ccc'},
 {role:'Logger',  zone:'LOG ARCHIVE',               x:320, y:180, floor:['#33383f','#3a4048'], shirt:'#00e5ff', hair:'#222'},
];
const R = Object.fromEntries(ROOMS.map(r=>[r.role,r]));
function px(x,y,w,h,c){g.fillStyle=c;g.fillRect(x|0,y|0,w,h);}
function room(r){
  for(let ty=0;ty<140;ty+=10)for(let tx=0;tx<160;tx+=10)px(r.x+tx,r.y+ty,10,10,((tx+ty)/10)%2?r.floor[0]:r.floor[1]);
  px(r.x,r.y,160,3,'#000');px(r.x,r.y,3,140,'#000');px(r.x+157,r.y,3,140,'#000');px(r.x,r.y+137,160,3,'#000');
  px(r.x+66,r.y+137,28,3,r.floor[1]); // doorway
  // plant + shelf props
  px(r.x+8,r.y+112,10,12,'#7a4a2a');px(r.x+6,r.y+100,14,12,'#2e8b3a');px(r.x+9,r.y+96,8,6,'#3fbf4f');
  px(r.x+132,r.y+10,20,26,'#6b4a2f');for(let i=0;i<3;i++)px(r.x+134,r.y+13+i*8,16,5,['#c0392b','#2980b9','#f1c40f'][i]);
}
function desk(cx,cy,glow){
  px(cx-26,cy+8,52,16,'#8b5a2b');px(cx-26,cy+8,52,3,'#a8723d');px(cx-24,cy+24,4,8,'#5c3a1b');px(cx+20,cy+24,4,8,'#5c3a1b');
  px(cx-12,cy-6,24,15,'#111');px(cx-10,cy-4,20,11,glow);px(cx-2,cy+9,4,3,'#333'); // monitor
  for(let i=0;i<4;i++)px(cx-9,cy-3+i*2.5,8+((t/8+i*3)%10),1,'#0008'); // scrolling text lines
}
function person(cx,cy,r,typing,bob){
  const y=cy+bob;
  px(cx-8,y+14,16,4,'#2a2a2a'); // chair seat
  px(cx-6,y,12,14,r.shirt);     // body
  px(cx-5,y-10,10,10,'#f1c27d'); px(cx-5,y-11,10,4,r.hair); px(cx-6,y-9,2,5,r.hair); px(cx+4,y-9,2,5,r.hair);
  px(cx-3,y-6,2,2,'#000');px(cx+1,y-6,2,2,'#000');
  const a=typing?((t>>3)%2):0; px(cx-9,y+3+a,4,8,r.shirt);px(cx+5,y+3+(1-a),4,8,r.shirt);
  px(cx-9,y+10+a,4,3,'#f1c27d');px(cx+5,y+10+(1-a),4,3,'#f1c27d');
}
function walker(x,y,step){
  const b=Math.abs(Math.sin(step/4))*2;
  px(x-5,y-b,10,12,'#39ff14');px(x-4,y-10-b,8,9,'#f1c27d');px(x-4,y-11-b,8,3,'#5a3a1a');
  px(x-4,y+12-b,3,5+((step>>2)%2),'#223');px(x+1,y+12-b,3,5+(1-((step>>2)%2)),'#223');
  px(x+5,y+2-b,7,9,'#fff');px(x+6,y+4-b,5,1,'#999');px(x+6,y+6-b,5,1,'#999'); // carrying an order ticket
}
function seat(r){return {x:r.x+80,y:r.y+78};}
let t=0, walk=null, lastTrades=null, lastEvents='';
function fmtK(n){n=n||0;return n>=1000?(n/1000).toFixed(1)+'k':String(n);}
function esc(s){return String(s==null?'':s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
function say(role){
  const a=(S.agents||{})[role]; if(!a)return 'waiting for first cycle...';
  const sym=a.symbol?a.symbol+' ':'';
  const m={kill:'killed '+sym+'- ',pass:'passed '+sym+'- ',buy:'bought '+sym+'- ',sell:'sold '+sym+'- ',hold:'holding '+sym+'- ',
    reject:'passed on '+sym+'- ',approve:'like '+sym+'- ',block:'blocked '+sym+'- ',scan:'',session_end:'session done: ',session_start:'',new_day:'',skip:'skip '+sym+'- ',killswitch:'KILL SWITCH: '}[a.action];
  let txt=(m!==undefined?m:a.action+' ')+(a.reason||''); return txt.length>120?txt.slice(0,117)+'...':txt;
}
function counter(role){
  const W=S.wins||0,L=S.losses||0;
  return {Scout:fmtK(S.pairs_scanned)+(S.market==='meme'||!S.market?' pairs':' checks'),Filter:fmtK(S.killed)+' killed ('+S.kill_rate_pct+'%)',Analyst:fmtK(S.scored)+' scored',
    Executor:fmtK(S.trades_opened)+' trades',Risk:(S.open_positions||[]).length+' open | '+W+'W/'+L+'L',Logger:(S.last_log||[]).length?'logging':'idle'}[role];
}
function overlay(){
  const pos=(S.open_positions||[]).map(o=>o.symbol+' '+(o.chg_pct>=0?'+':'')+o.chg_pct+'%').join('  ');
  const neg=S.pnl_pct<0?' neg':'';
  let h=`<div class="screen${neg}"><div>EQUITY · ${S.mode}</div><div class="eq${neg}">$${S.equity_usd.toFixed(2)} · ${S.multiplier.toFixed(2)}x</div><div style="font-size:10px">${S.pnl_pct>=0?'+':''}${S.pnl_pct}% · ${S.wins}W/${S.losses}L</div></div>`;
  h+=`<div class="zone" style="left:8px;top:8px">${({meme:'MEMECOIN',futures:'FUTURES',forex:'FOREX'})[S.market||'meme']} DESK HQ${S.market_note&&S.market_note!=='open'&&S.market_note!=='24/7'?' · CLOSED':''}</div><div class="zone" style="left:690px;top:8px;max-width:250px;font-size:10px">${esc(pos||'flat - no open positions')}</div>`;
  for(const r of ROOMS){
    const s=seat(r), X=s.x*2, Y=s.y*2;
    h+=`<div class="zone" style="left:${r.x*2+8}px;top:${r.y*2+8}px">${r.zone}</div>`;
    h+=`<div class="bub" style="left:${X}px;top:${Y-118}px">${esc(say(r.role))}</div>`;
    h+=`<div class="cnt" style="left:${X+92}px;top:${Y-14}px;background:#000a;padding:1px 4px;border:1px solid #39ff14">${esc(counter(r.role))}</div>`;
    h+=`<div class="tag" style="left:${X}px;top:${Y+42}px">${r.role.toUpperCase()}</div>`;
  }
  ov.innerHTML=h;
  document.getElementById('foot').textContent='As of '+S.as_of+' UTC · '+(location.protocol.startsWith('http')?'live: refreshing every '+(__POLL__/1000)+'s (paper trading, read-only)':'static snapshot (serve this folder over http for live refresh)');
}
function frame(){
  t++; g.fillStyle='#0b0e14';g.fillRect(0,0,480,320);
  px(0,0,480,40,'#151a24');for(let i=0;i<480;i+=16)px(i,36,8,4,'#202838'); // top wall
  ROOMS.forEach(room);
  // hallway arrows: Scout->Filter->Analyst->Executor->Risk->Logger
  for(const r of ROOMS){const s=seat(r);const busy=(S.agents||{})[r.role];
    desk(s.x,s.y-30,r.role==='Filter'?'#ff3b5c':r.role==='Executor'?'#39ff14':'#1e90ff');
    person(s.x,s.y-8,r,!!busy,Math.round(Math.sin((t+r.x+r.y)/14)));
  }
  // archive cabinets in Logger room
  const L=R.Logger;for(let i=0;i<3;i++){px(L.x+100+i*14,L.y+100,12,30,'#556');px(L.x+102+i*14,L.y+106,8,2,'#aab');px(L.x+102+i*14,L.y+116,8,2,'#aab');}
  if(walk){ // walk from Analyst/Executor to Risk then back
    walk.k++; const p=walk.path, seg=Math.min(p.length-2,Math.floor(walk.k/60)), f=(walk.k%60)/60;
    const a=p[seg], b=p[seg+1]; walker(a.x+(b.x-a.x)*f, a.y+(b.y-a.y)*f, walk.k);
    if(walk.k>=(p.length-1)*60) walk=null;
  }
  requestAnimationFrame(frame);
}
function startWalk(){const a=R.Analyst,e=R.Executor,k=R.Risk;
  walk={k:0,path:[{x:a.x+80,y:a.y+120},{x:a.x+80,y:a.y+150},{x:e.x+80,y:e.y-10},{x:e.x+60,y:e.y+110},{x:k.x+40,y:k.y+110},{x:k.x+60,y:k.y+100}]};}
function update(n){
  const ev=(S.last_log||[]).filter(l=>/Executor: (buy|sell)/.test(l)).join('|');
  if((lastTrades!==null && n.trades_opened!==lastTrades) || (ev && ev!==lastEvents)) startWalk();
  lastTrades=n.trades_opened; lastEvents=ev; overlay();
}
update(S); if(S.trades_opened>0) startWalk(); setInterval(()=>{ if(!walk && S.trades_opened>0 && Math.random()<0.3) startWalk(); },15000);
if(location.protocol.startsWith('http')) setInterval(()=>fetch('status.json?m='+(S.market||'meme')+'&t='+Date.now()).then(r=>r.json()).then(n=>{S=n;update(n);}).catch(()=>{}),__POLL__);
frame();
</script></body></html>"""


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
<div class=nav style='margin:10px 0 0'><a href='/dashboard?m={mk}'>dashboard</a><a href='/office?m={mk}'>office</a></div></div>"""
    body = f"""<div class=wrap>{nav('overview', 'meme')}<h1><b>TRADING DESKS</b> &nbsp;/ 3 markets &nbsp;/ 6 agents each &nbsp;/ PAPER</h1>
<div class=grid>{cards}</div><div class=foot>Each desk is a separate paper account that started at $280. Live market data, simulated fills. Updates every 3s. Not financial advice.</div></div>"""
    if fragment: return body
    js = "<script>setInterval(()=>fetch('/overview.frag?t='+Date.now()).then(r=>r.ok?r.text():null).then(h=>{if(h)document.querySelector('.wrap').outerHTML=h}).catch(()=>{}),3000);</script>"
    return HEAD.replace("__MODE__", "PAPER").replace("__COL__", "#39ff14").replace("__REFRESH__", "") + body + js + "</body></html>"
