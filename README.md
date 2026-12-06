# Trading Desk (paper only)

Three read-only PAPER trading desks (meme coins on Solana, Hyperliquid perps, forex) built on one 6-role core
(Scout, Filter, Analyst, Executor, Risk, Logger), with a dashboard and a pixel-art office view. Live market data,
simulated fills. No wallet, no secrets, live trading is stubbed and unreachable. Not financial advice.

- `python desk.py serve` serves on `$PORT` (default 10000 in Docker). Routes: `/`, `/dashboard?m=meme|futures|forex`, `/office?m=...`, `/status.json?m=...`, `/healthz`.
- State is ephemeral: a restart resets each paper account to $280.

## 3D office
`/office3d?m=meme|futures|forex` is a read-only Three.js (r160, MIT, vendored in `static/`, served from this app; no CDN) low-poly office driven by the same status.json events as the pixel office.
